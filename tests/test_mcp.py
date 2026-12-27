import asyncio
import json
from contextlib import asynccontextmanager
import os
from pathlib import Path
import socket
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

import httpx
from mcp import ClientSession, McpError
from mcp.client.streamable_http import streamable_http_client

os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication, QMessageBox
from PySide6.QtTest import QTest

from rag_studio.engine import AppConfig, Workspace
from rag_studio.mcp_dialog import McpDialog, CallDialog
from rag_studio.mcp_server import HOST, TOOLS, McpServer
from rag_studio.mcp_storage import McpStorage
from rag_studio.style import STYLESHEET
from rag_studio.window import StudioWindow


class McpTests(unittest.TestCase):
    def test_storage(self):
        with TemporaryDirectory() as folder:
            storage = McpStorage(Path(folder))
            first = storage.token()
            self.assertNotIn(first.encode(), storage.path.read_bytes())
            self.assertEqual(first, McpStorage(Path(folder)).token())
            with patch("rag_studio.mcp_storage.MAX_CALLS", 2):
                for i in range(3):
                    storage.record("test", "search", "", "成功", i, 0, [])
                self.assertEqual([r["elapsed"] for r in storage.recent()], [2, 1])
            with storage.connect() as db:
                db.execute("UPDATE credential SET protected=x'00'")
            from rag_studio.llm import WorkspaceError
            with self.assertRaises(WorkspaceError):
                storage.token()
            self.assertNotEqual(first, storage.token(rotate=True))

    def wait_for(self, condition):
        deadline = time.monotonic() + 20
        while not condition():
            self.assertLess(time.monotonic(), deadline, self.server.error)
            QApplication.processEvents()
            time.sleep(0.03)

    @asynccontextmanager
    async def session(self):
        headers = {"Authorization": f"Bearer {self.server.token}", "User-Agent": "python-httpx/test"}
        async with httpx.AsyncClient(headers=headers, trust_env=False, timeout=30) as client:
            async with streamable_http_client(self.url, http_client=client) as (reader, writer, _):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    yield session

    async def check_tools(self, base, other, doc):
        async with self.session() as session:
            self.assertEqual({t.name for t in (await session.list_tools()).tools}, set(TOOLS))
            async def call(name, **kwargs):
                result = await session.call_tool(name, kwargs)
                self.assertFalse(result.isError, result.content)
                return result.structuredContent

            bases = (await call("list_knowledge_bases"))["knowledge_bases"]
            self.assertEqual({b["knowledge_base_id"] for b in bases}, {base, other})
            docs = (await call("list_documents", knowledge_base_id=base))["documents"]
            self.assertEqual([d["document_id"] for d in docs], [doc])
            self.assertEqual((await call("list_documents", knowledge_base_id=other))["documents"], [])
            self.assertEqual((await call("search", knowledge_base_id=other, query="P0"))["results"], [])
            hits = (await call("search", knowledge_base_id=base, query="P0 反馈响应时间", top_k=1))["results"]
            self.assertEqual(len(hits), 1)
            self.assertEqual(hits[0]["document_id"], doc)
            self.assertIn("2 小时", hits[0]["text"])
            args = dict(knowledge_base_id=base, document_id=doc, chunk_id=hits[0]["chunk_id"])
            context = await call("get_chunk", **args)
            self.assertEqual(context["chunk"]["text"], hits[0]["text"])
            self.assertEqual(context["before"][-1]["chunk_id"], args["chunk_id"] - 1)
            self.assertEqual(context["after"][0]["chunk_id"], args["chunk_id"] + 1)
            return args

    async def check_invalid(self, base, other, doc, args):
        async with self.session() as session:
            for invalid in [dict(knowledge_base_id=other), dict(context=6), dict(chunk_id=999)]:
                self.assertTrue((await session.call_tool("get_chunk", args | invalid)).isError)
            for invalid in [dict(knowledge_base_id=doc), dict(top_k=21), dict(query=" ")]:
                params = dict(knowledge_base_id=base, query="P0") | invalid
                self.assertTrue((await session.call_tool("search", params)).isError)

    async def check_disabled(self):
        async with self.session() as session:
            self.assertFalse((await session.list_resources()).resources)
            self.assertFalse((await session.list_resource_templates()).resourceTemplates)
            with self.assertRaises(McpError):
                await session.read_resource("tracerag://knowledge-bases")
            self.assertEqual([t.name for t in (await session.list_tools()).tools], ["list_knowledge_bases"])
            self.assertTrue((await session.call_tool("list_documents", {"knowledge_base_id": self.key})).isError)

    async def check_resources(self, workspace, other, doc):
        root = "tracerag://knowledge-bases"
        uri = f"tracerag://documents/{doc}"
        async with self.session() as session:
            templates = (await session.list_resource_templates()).resourceTemplates
            self.assertEqual({r.uriTemplate for r in templates},
                             {root + "/{knowledge_base_id}", "tracerag://documents/{document_id}"})
            async def read_json(address):
                content = (await session.read_resource(address)).contents[0]
                self.assertEqual(content.mimeType, "application/json")
                return json.loads(content.text)

            items = (await session.list_resources()).resources
            self.assertEqual({str(r.uri) for r in items}, {root, f"{root}/{self.key}", f"{root}/{other}", uri})
            bases = (await read_json(root))["knowledge_bases"]
            self.assertEqual(len(bases), 2)
            self.assertEqual((await read_json(f"{root}/{other}"))["documents"], [])
            listing = await read_json(f"{root}/{self.key}")
            self.assertEqual(listing["documents"][0]["uri"], uri)
            text = (await session.read_resource(uri)).contents[0]
            self.assertEqual(text.mimeType, "text/plain")
            self.assertIn("2 小时", text.text)
            self.assertNotIn(str(workspace.index_dir.parent), text.text)
            self.assertEqual(self.server.storage.recent()[0]["tool"], "resources/read")
            workspace.archive.add_members(other, [doc])
            self.assertEqual(sum(str(r.uri) == uri for r in (await session.list_resources()).resources), 1)
            workspace.archive.remove_member(self.key, doc)
            self.assertEqual((await session.read_resource(uri)).contents[0].text, text.text)
            workspace.archive.remove_member(other, doc)
            self.assertNotIn(uri, {str(r.uri) for r in (await session.list_resources()).resources})
            for address in (uri, uri + "/chunks/1", root + "/missing", "file:///example.txt"):
                with self.assertRaises(McpError) as error:
                    await session.read_resource(address)
                self.assertEqual(error.exception.error.code, -32002)
            workspace.archive.add_members(self.key, [doc])

    def test_rest_dialog(self):
        app = QApplication.instance() or QApplication([])
        app.setStyle("Fusion")
        app.setStyleSheet(STYLESHEET)
        with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            workspace = Workspace(AppConfig(), Path(folder) / "index")
            win = StudioWindow(workspace)
            self.server = win.mcp
            try:
                win.show()
                self.wait_for(lambda: win.rest_button.isEnabled())
                dialog = McpDialog(win, rest=True)
                dialog.show()
                QTest.qWait(100)
                self.assertFalse(dialog.enable_mcp.isChecked())
                self.assertTrue(dialog.enable_rest.isChecked())
                self.assertFalse(dialog.rest_docs.isChecked())
                self.assertEqual(len(dialog.rest_checks), 6)
                if os.getenv("MCP_PREVIEW"):
                    dialog.grab().save("docs/images/rest.png")
                for check in dialog.rest_checks.values():
                    check.setChecked(False)
                self.assertFalse(dialog.toggle.isEnabled())
                dialog.rest_checks["list_knowledge_bases"].setChecked(True)
                dialog.rest_docs.setChecked(True)
                with socket.socket() as sock:
                    sock.bind((HOST, 0))
                    dialog.port.setValue(sock.getsockname()[1])
                dialog.toggle.click()
                self.wait_for(lambda: dialog.open_docs.isEnabled())
                self.assertIn("运行中", win.rest_button.text())
                self.assertNotIn("运行中", win.mcp_button.text())
                self.assertFalse(dialog.enable_mcp.isEnabled())
                url = dialog.url.text()
                with httpx.Client(trust_env=False) as client:
                    self.assertEqual(client.get(url + "/bases").status_code, 401)
                    root = url.removesuffix("/api/v1")
                    schema = client.get(root + "/openapi.json").json()
                    self.assertEqual(list(schema["paths"]), ["/api/v1/bases"])
                    client.headers["Authorization"] = f"Bearer {self.server.token}"
                    self.assertEqual(client.get(url + "/bases").status_code, 200)
                    self.assertEqual(client.post(url + "/search").status_code, 404)
                    self.assertEqual(client.get(root + "/mcp").status_code, 404)
                dialog.close()
                reopened = McpDialog(win, rest=True)
                self.assertTrue(reopened.rest_docs.isChecked())
                self.assertFalse(reopened.rest_checks["documents"].isChecked())
                self.assertFalse(reopened.enable_mcp.isChecked())
                reopened.toggle.click()
                self.wait_for(lambda: not self.server.active)
            finally:
                self.server.stop()
                self.wait_for(lambda: not self.server.active)
                win.close()
                win.history.db.close()

    def test_http_tools(self):
        app = QApplication.instance() or QApplication([])
        from PySide6.QtGui import QFontDatabase
        for font in ("msyh.ttc", "msyhbd.ttc"):
            QFontDatabase.addApplicationFont("C:/Windows/Fonts/" + font)
        app.setStyle("Fusion")
        app.setStyleSheet(STYLESHEET)
        with TemporaryDirectory(ignore_cleanup_errors=True) as folder:
            workspace = Workspace(AppConfig(), Path(folder) / "index")
            sample = Path(__file__).with_name("fixtures") / "retrieval.md"
            doc = workspace.import_files([sample]).entries[0].document_id
            self.key = workspace.archive.save_base("示例", [doc])
            other = workspace.archive.save_base("空库", [])
            win = StudioWindow(workspace)
            self.server = win.mcp
            try:
                win.show()
                self.wait_for(lambda: bool(win.entries))
                dialog = McpDialog(win)
                dialog.show()
                QTest.qWait(100)
                if os.getenv("MCP_PREVIEW"):
                    dialog.grab().save("docs/images/mcp.png")
                dialog.enable_rest.setChecked(True)
                with socket.socket() as sock:
                    sock.bind((HOST, 0))
                    sock.listen()
                    dialog.port.setValue(sock.getsockname()[1])
                    dialog.toggle.click()
                    self.wait_for(lambda: not self.server.active)
                    dialog.refresh()
                    self.assertIn("端口", dialog.message.text())
                self.url = dialog.url.text()
                dialog.toggle.click()
                dialog.close()
                self.wait_for(lambda: self.server.running)
                self.wait_for(lambda: "运行中" in win.mcp_button.text())
                dialog.show()
                token = self.server.token
                with httpx.Client(trust_env=False) as client:
                    self.assertEqual(client.get(self.url).status_code, 401)
                    self.assertEqual(client.get(self.url, headers={"Authorization": f"Bearer {token}",
                                                                  "Origin": "https://example.com"}).status_code, 403)
                args = asyncio.run(self.check_tools(self.key, other, doc))
                with httpx.Client(trust_env=False) as client:
                    url = self.url.removesuffix("/mcp") + f"/api/v1/documents/{doc}/content"
                    self.assertEqual(client.get(url, headers={"Authorization": f"Bearer {token}"}).status_code, 200)
                self.assertEqual(self.server.storage.recent()[0]["protocol"], "REST")
                calls = CallDialog(dialog)
                calls.show()
                self.assertIn("retrieval.md", calls.detail.toPlainText())
                if os.getenv("MCP_PREVIEW"):
                    QTest.qWait(100)
                    calls.grab().save("docs/images/mcp_calls.png")
                asyncio.run(self.check_invalid(self.key, other, doc, args))
                self.wait_for(lambda: calls.table.rowCount() == 13)
                rows = self.server.storage.recent()
                self.assertEqual(rows[0]["status"], "失败")
                self.assertEqual(rows[0]["client"], "Python HTTPX")
                self.assertNotIn("反馈响应时间".encode(), self.server.storage.path.read_bytes())
                self.assertNotIn(token.encode(), self.server.storage.path.read_bytes())
                calls.close()
                asyncio.run(self.check_resources(workspace, other, doc))
                dialog.refresh()
                dialog.toggle.click()
                self.wait_for(lambda: not self.server.active)
                dialog.refresh()
                for check in dialog.checks.values():
                    check.setChecked(False)
                self.assertTrue(dialog.toggle.isEnabled())
                for check in dialog.resource_checks.values():
                    check.setChecked(False)
                self.assertFalse(dialog.toggle.isEnabled())
                dialog.checks["list_knowledge_bases"].setChecked(True)
                dialog.toggle.click()
                self.wait_for(lambda: self.server.running)
                self.assertEqual(token, self.server.token)
                with patch.object(QMessageBox, "question", return_value=QMessageBox.No):
                    dialog.rotate.click()
                self.assertEqual(token, self.server.token)
                with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                    dialog.rotate.click()
                self.assertNotEqual(token, self.server.token)
                self.assertEqual(McpServer(workspace).access_token(), self.server.token)
                with httpx.Client(trust_env=False) as client:
                    self.assertEqual(client.get(self.url, headers={"Authorization": f"Bearer {token}"}).status_code, 401)
                dialog.close()
                reopened = McpDialog(win)
                self.assertEqual(reopened.url.text(), self.url)
                self.assertFalse(reopened.checks["search"].isChecked())
                self.assertFalse(reopened.resource_checks["documents"].isChecked())
                asyncio.run(self.check_disabled())
                self.assertEqual(self.server.storage.recent()[0]["status"], "未开放")
                with patch.object(QMessageBox, "question", return_value=QMessageBox.Yes):
                    calls.clear_button.click()
                self.assertEqual(self.server.storage.recent(), [])
                self.assertEqual(self.server.storage.token(), self.server.token)
                win.close()
                self.wait_for(lambda: not self.server.active)
            finally:
                self.server.stop()
                self.wait_for(lambda: not self.server.active)
                win.close()
                win.history.db.close()
