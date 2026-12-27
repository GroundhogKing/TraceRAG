"""Exercise the actual foreground process, CLI and HTTP transport without Qt."""
import asyncio
import json
import os
from pathlib import Path
import socket
import sqlite3
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import httpx
from mcp import ClientSession, McpError
from mcp.client.streamable_http import streamable_http_client

from rag_studio.llm import WorkspaceError
from rag_studio.mcp_storage import McpStorage
from rag_studio.server import Settings, parser, public_origin

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = Path(os.environ.get("TRACERAG_MODEL_DIR", ROOT / "data/models"))
COMMAND = [sys.executable, "-m", "rag_studio.server"]


class ServerTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.data = Path(temp.name)
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("TRACERAG_")}
        self.env.update(TRACERAG_DATA_DIR=str(self.data), TRACERAG_MODEL_DIR=str(MODEL_DIR),
                        TRACERAG_HOST="127.0.0.1", TRACERAG_PUBLIC_URL="https://rag.example.com",
                        TRACERAG_TOOLS="list_knowledge_bases", PYTHONUTF8="1", PYTHON_DOTENV_DISABLED="1")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}"
        self.key = self.data / "mcp.key"

    def cli(self, *args, success=True):
        result = subprocess.run([*COMMAND, *args], env=self.env, cwd=ROOT, timeout=90,
                                capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result.stdout if success else result.stderr

    def start(self):
        proc = subprocess.Popen([*COMMAND, "--port", str(self.port)], env=self.env, cwd=ROOT)
        self.addCleanup(self.stop, proc)
        with httpx.Client(trust_env=False, timeout=1) as client:
            for _ in range(600):
                self.assertIsNone(proc.poll(), "server exited during startup")
                try:
                    if client.get(self.url + "/healthz").text == "ok":
                        return proc
                except httpx.TransportError:
                    pass
                time.sleep(0.1)
        self.fail("Server startup timed out")

    @staticmethod
    def stop(proc):
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=45)

    async def use(self, token, search=False):
        headers = {"Authorization": "Bearer " + token, "Host": "rag.example.com", "Origin": "https://rag.example.com"}
        async with httpx.AsyncClient(headers=headers, trust_env=False, timeout=30) as client:
            async with streamable_http_client(self.url + "/mcp", http_client=client) as (r, w, _):
                async with ClientSession(r, w) as session:
                    await session.initialize()
                    self.assertEqual({t.name for t in (await session.list_tools()).tools},
                                     set(filter(None, self.env["TRACERAG_TOOLS"].split(","))))
                    resources = (await session.list_resources()).resources
                    if self.env.get("TRACERAG_RESOURCES"):
                        catalog = (await session.read_resource("tracerag://knowledge-bases")).contents[0]
                        entry = json.loads(catalog.text)["knowledge_bases"][0]
                        self.assertEqual(entry["name"], "演示")
                        detail = json.loads((await session.read_resource(entry["uri"])).contents[0].text)
                        self.assertEqual(len(resources), 2)
                        for doc in detail["documents"]:
                            self.assertNotIn("uri", doc)
                            with self.assertRaises(McpError):
                                await session.read_resource("tracerag://documents/" + doc["document_id"])
                        if not self.env["TRACERAG_TOOLS"]:
                            return
                    else:
                        self.assertEqual(resources, [])
                    result = await session.call_tool("list_knowledge_bases", {})
                    base = result.structuredContent["knowledge_bases"][0]
                    self.assertEqual(base["name"], "演示")
                    if search:
                        result = await session.call_tool("search", {"knowledge_base_id": base["knowledge_base_id"],
                                                                   "query": "P0 反馈响应时间", "top_k": 1})
                        self.assertIn("2 小时", result.structuredContent["results"][0]["text"])

    def test_config(self):
        self.assertEqual(public_origin("https://rag.example.com:8443/"), "https://rag.example.com:8443")
        for value in ("http://rag.example.com", "https://*.x", "https://rag.example.com/mcp",
                      "https://user:pw@rag.example.com", "https://a:99999"):
            with self.assertRaises(WorkspaceError):
                public_origin(value)
        with patch.dict(os.environ, self.env, clear=True):
            settings = Settings.load(parser().parse_args([]))
            self.assertFalse(settings.rest)
            for key, value in (("TRACERAG_REST_ENABLED", "yes"), ("TRACERAG_REST_ENDPOINTS", "bad"),
                               ("TRACERAG_REST_DOCS", "1")):
                with patch.dict(os.environ, {key: value}), self.assertRaises(WorkspaceError):
                    Settings.load(parser().parse_args([]))
            for args in (["--port", "8767"], ["serve", "--port", "8767"], ["--port", "8767", "serve"]):
                self.assertEqual(Settings.load(parser().parse_args(args)).port, 8767)
            with self.assertRaises(WorkspaceError):
                settings.credential()
            os.environ["TRACERAG_MCP_TOKEN"] = "a" * 43
            self.assertEqual(settings.credential(), "a" * 43)
            os.environ["TRACERAG_TOOLS"] = "not_a_tool"
            with self.assertRaises(WorkspaceError):
                Settings.load(parser().parse_args([]))

    def test_protocol_migration(self):
        storage = McpStorage(self.data)
        db = sqlite3.connect(storage.path)
        db.executescript("""
            CREATE TABLE calls(id INTEGER PRIMARY KEY, created TEXT, client TEXT, tool TEXT,
                               base TEXT, status TEXT, elapsed INTEGER, total INTEGER, refs TEXT);
            INSERT INTO calls(tool) VALUES('search');
        """)
        db.close()
        storage.record("test", "documents", "", "成功", 1, 1, [], protocol="REST")
        self.assertEqual([row["protocol"] for row in storage.recent()], ["REST", "MCP"])

    def test_rest_only(self):
        self.env.update(TRACERAG_TOOLS="", TRACERAG_RESOURCES="", TRACERAG_REST_ENABLED="true",
                        TRACERAG_REST_ENDPOINTS="list_knowledge_bases,knowledge_bases", TRACERAG_REST_DOCS="true")
        self.cli("init-token")
        self.cli("create-base", "演示")
        self.start()
        with httpx.Client(base_url=self.url, trust_env=False) as client:
            schema = client.get("/openapi.json").json()
            self.assertEqual(set(schema["paths"]), {"/api/v1/bases", "/api/v1/bases/{base_id}"})
            client.headers["Authorization"] = "Bearer " + self.key.read_text().strip()
            self.assertEqual(client.post("/mcp", json={}).status_code, 404)
            self.assertEqual(client.get("/api/v1/documents/test/content").status_code, 404)
            self.assertEqual(client.get("/api/v1/bases").json()["knowledge_bases"][0]["name"], "演示")

    def test_standalone(self):
        self.cli("init-token")
        token = self.key.read_text().strip()
        if os.name == "posix":
            self.assertEqual(self.key.stat().st_mode & 0o077, 0)
        self.cli("init-token", success=False)
        self.cli("create-base", "演示")
        proc = self.start()
        headers = {"Authorization": f"Bearer {token}"}
        with httpx.Client(trust_env=False) as client:
            for path in ("/api/v1/bases", "/docs", "/openapi.json"):
                self.assertEqual(client.get(self.url + path, headers=headers).status_code, 404)
            self.assertEqual(client.get(self.url + "/mcp").status_code, 401)
            for header, code in [({"Host": "invalid.example"}, 421), ({"Origin": "https://invalid.example"}, 403)]:
                self.assertEqual(client.get(self.url + "/mcp", headers=headers | header).status_code, code)
        asyncio.run(self.use(token))
        self.assertIn("索引正在使用中", self.cli("create-base", "冲突", success=False))
        self.assertEqual(json.loads(self.cli("calls"))[0]["tool"], "list_knowledge_bases")
        self.stop(proc)
        self.cli("init-token", "--rotate")
        new = self.key.read_text().strip()
        self.assertNotEqual(new, token)
        self.env.update(TRACERAG_TOOLS="", TRACERAG_RESOURCES="knowledge_bases",
                        TRACERAG_REST_ENABLED="true", TRACERAG_REST_ENDPOINTS="list_knowledge_bases,knowledge_bases")
        self.start()
        with httpx.Client(trust_env=False) as client:
            self.assertEqual(client.get(self.url + "/mcp", headers=headers).status_code, 401)
        asyncio.run(self.use(new))
        with httpx.Client(base_url=self.url, trust_env=False) as client:
            self.assertEqual(client.get("/api/v1/bases").status_code, 401)
            self.assertEqual(client.get("/api/v1/bases", headers=headers).status_code, 401)
            client.headers["Authorization"] = "Bearer " + new
            for header, code in [({"Host": "invalid.example"}, 421), ({"Origin": "https://invalid.example"}, 403)]:
                self.assertEqual(client.get("/api/v1/bases", headers=header).status_code, code)
            base = client.get("/api/v1/bases").json()["knowledge_bases"][0]["knowledge_base_id"]
            self.assertEqual(client.get("/api/v1/bases/" + base).json()["name"], "演示")
            self.assertEqual(client.get("/api/v1/bases/missing").status_code, 404)
            for path in ("/api/v1/bases/" + base + "/documents", "/docs", "/openapi.json"):
                self.assertEqual(client.get(path).status_code, 404)
            self.assertEqual(client.post("/api/v1/search", json={}).status_code, 404)
            self.assertEqual(client.delete("/api/v1/bases/" + base).status_code, 405)

    @unittest.skipUnless((MODEL_DIR / "bge-m3/model_quantized.onnx").exists(), "requires local models")
    def test_import_and_search(self):
        self.env["TRACERAG_TOOLS"] = "list_knowledge_bases,list_documents,search,get_chunk"
        self.env["TRACERAG_RESOURCES"] = "knowledge_bases"
        self.env.update(TRACERAG_REST_ENABLED="true", TRACERAG_REST_DOCS="true")
        self.cli("init-token")
        self.cli("create-base", "演示")
        self.assertEqual(json.loads(self.cli("list-bases"))[0]["document_count"], 0)
        args = ("import", "--base", "演示", "tests/fixtures/retrieval.md")
        self.assertEqual(json.loads(self.cli(*args))["joined"], 1)
        self.assertEqual(json.loads(self.cli(*args))["duplicates"], 1)
        docs = json.loads(self.cli("list-documents", "--base", "演示"))
        self.assertEqual(len(docs), 1)
        proc = self.start()
        asyncio.run(self.use(self.key.read_text().strip(), search=True))
        with httpx.Client(base_url=self.url, trust_env=False, timeout=30) as client:
            self.assertIn("/docs/swagger-ui-bundle.js", client.get("/docs").text)
            self.assertEqual(client.get("/docs/swagger-ui.css").status_code, 200)
            schema = client.get("/openapi.json").json()
            self.assertEqual(len(schema["paths"]), 6)
            self.assertTrue(schema["paths"]["/api/v1/search"]["post"]["security"])
            self.assertEqual(client.post("/api/v1/search", json={}).status_code, 401)
            client.headers["Authorization"] = "Bearer " + self.key.read_text().strip()
            root = "/api/v1/bases"
            base = client.get(root).json()["knowledge_bases"][0]["knowledge_base_id"]
            path = root + "/" + base
            doc = client.get(path + "/documents").json()["documents"][0]
            self.assertEqual(doc["document_id"], docs[0]["document_id"])
            url = client.get(path).json()["documents"][0]["content_url"]
            self.assertIn("2 小时", client.get(url).json()["content"])
            self.assertEqual(client.get("/api/v1/documents/missing/content").status_code, 404)
            body = dict(knowledge_base_id=base, query="P0 反馈响应时间", top_k=1)
            for invalid in (dict(query=" "), dict(top_k=21), dict(method="invalid"), dict(extra=True)):
                self.assertEqual(client.post("/api/v1/search", json=body | invalid).status_code, 422)
            result = client.post("/api/v1/search", json=body).json()["results"]
            self.assertEqual(len(result), 1)
            self.assertIn("2 小时", result[0]["text"])
            chunk = path + "/documents/" + doc["document_id"] + "/chunks/" + str(result[0]["chunk_id"])
            self.assertEqual(client.get(chunk + "?context=6").status_code, 422)
            ctx = client.get(chunk + "?context=0").json()
            self.assertEqual(ctx["chunk"]["text"], result[0]["text"])
            self.assertEqual(ctx["before"] + ctx["after"], [])
        calls = self.cli("calls", "--limit", "50")
        self.assertEqual({row["protocol"] for row in json.loads(calls)}, {"MCP", "REST"})
        self.assertNotIn("P0", calls)
        self.assertNotIn(self.key.read_text().strip(), calls)
        self.stop(proc)
        self.env.update(TRACERAG_REST_ENDPOINTS="knowledge_bases", TRACERAG_TOOLS="")
        proc = self.start()
        with httpx.Client(base_url=self.url, trust_env=False,
                          headers={"Authorization": "Bearer " + self.key.read_text().strip()}) as client:
            self.assertNotIn("content_url", client.get(path).json()["documents"][0])
            self.assertEqual(client.get(url).status_code, 404)
        self.stop(proc)
        self.cli("remove-member", "--base", "演示", docs[0]["document_id"])
        self.assertEqual(json.loads(self.cli("list-documents", "--base", "演示")), [])
