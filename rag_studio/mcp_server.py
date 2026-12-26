"""Shared read-only Streamable HTTP tools and desktop server lifecycle."""
import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
from functools import wraps
import secrets
import sqlite3
from threading import Thread
from time import perf_counter
from typing import Annotated, Literal
from urllib.parse import urlsplit

from pydantic import Field

from .engine import Source, WorkspaceError
from .mcp_storage import McpStorage
from .retrieval import Options, retrieve

HOST = "127.0.0.1"
DEFAULT_PORT = 8765
TOOLS = {
    "list_knowledge_bases": "列出知识库",
    "list_documents": "列出指定知识库的文档",
    "search": "检索相关文档片段",
    "get_chunk": "读取片段原文及上下文",
}
RESOURCES = {
    "knowledge_bases": "知识库目录与文档清单",
    "documents": "文档全文",
}


def fragment(source):
    return dict(document_id=source.document_id, document_name=source.name, page=source.page,
                chunk_id=source.chunk, location=source.location, text=source.text)


def client_label(request):
    # Stateless HTTP has no durable client identity. Never store arbitrary header text.
    agent = request.headers.get("user-agent", "").lower() if request else ""
    for marker, label in (("codex", "Codex"), ("claude", "Claude"), ("cursor", "Cursor"),
                          ("python-httpx", "Python HTTPX"), ("mcp-inspector", "MCP Inspector")):
        if marker in agent:
            return label
    return "未知客户端"


def build_app(service, enabled, port, *, resources=(), public_url="", health=False):
    from mcp import McpError
    from mcp.server.fastmcp import FastMCP
    from mcp.server.transport_security import TransportSecuritySettings
    from mcp.types import ToolAnnotations
    from starlette.responses import Response
    from .mcp_resources import Catalog

    workspace = service.workspace
    catalog = Catalog(workspace, resources)

    def run(operation, *args, **kwargs):
        if not workspace.index_lock.acquire(timeout=3):
            raise WorkspaceError("索引正在使用中，请稍后重试。")
        try:
            return operation(*args, **kwargs)
        except (WorkspaceError, McpError):
            raise
        except Exception:
            raise WorkspaceError("读取失败，请在 TraceRAG 中检查索引和本地模型。") from None
        finally:
            workspace.index_lock.release()

    # asyncio.to_thread copies the context. Each request owns its own summary.
    summary = ContextVar("mcp_call_summary")

    class LoggedMCP(FastMCP):
        @asynccontextmanager
        async def logged(self, name, *, available=True):
            start = perf_counter()
            client = client_label(self.get_context().request_context.request)
            info = dict(base="", total=None, refs=[])
            handle = summary.set(info)
            status = "失败" if available else "未开放"
            try:
                yield info
                status = "成功"
            finally:
                summary.reset(handle)
                elapsed = round((perf_counter() - start) * 1000)
                try:
                    await asyncio.to_thread(service.storage.record, client, name,
                                            status=status, elapsed=elapsed, **info)
                except (sqlite3.Error, OSError):
                    service.log_error = "部分调用记录保存失败，请检查数据目录。"

        async def call_tool(self, name, arguments):
            async with self.logged(name if name in TOOLS else "未知工具", available=name in enabled):
                return await super().call_tool(name, arguments)

        async def list_resources(self):
            return await asyncio.to_thread(run, catalog.listing)

        async def list_resource_templates(self):
            return catalog.templates()

        async def read_resource(self, uri):
            async with self.logged("resources/read", available=bool(resources)) as info:
                return await asyncio.to_thread(run, catalog.read, str(uri), info)

    host = f"{HOST}:{port}"
    hosts, origins = [host], [f"http://{host}"]
    if public_url:
        hosts.append(urlsplit(public_url).netloc)
        origins.append(public_url)
    server = LoggedMCP("TraceRAG", host=HOST, port=port, stateless_http=True, json_response=True,
                       log_level="WARNING",
                       transport_security=TransportSecuritySettings(
                           allowed_hosts=hosts, allowed_origins=origins))

    def tool(fn):
        if fn.__name__ not in enabled:
            return fn

        @wraps(fn)
        async def invoke(**kwargs):
            result = await asyncio.to_thread(run, fn, **kwargs)
            if "chunk" in result:
                rows = [result["chunk"], *result["before"], *result["after"]]
            else:
                rows = next(iter(result.values()))
            summary.get().update(total=len(rows), refs=[(r["document_id"], r["chunk_id"])
                                                       for r in rows if "chunk_id" in r])
            return result

        server.add_tool(invoke, annotations=ToolAnnotations(
            title=TOOLS[fn.__name__], readOnlyHint=True, openWorldHint=False))
        return fn

    def base_for(key):
        base = workspace.archive.bases().get(key)
        if not base or not key.startswith("kb:"):
            raise WorkspaceError("知识库不存在，请检查 knowledge_base_id。")
        summary.get()["base"] = base.id
        return base

    @tool
    def list_knowledge_bases() -> dict[str, object]:
        """列出所有知识库的 ID、名称和文档数。"""
        return {"knowledge_bases": [
            dict(knowledge_base_id=b.id, name=b.name, document_count=len(b.documents))
            for b in workspace.archive.bases().values()]}

    @tool
    def list_documents(knowledge_base_id: str) -> dict[str, object]:
        """列出指定知识库中的文档 ID、名称和片段数。"""
        members = base_for(knowledge_base_id).documents
        return {"documents": [dict(document_id=d.document_id, name=d.name, chunk_count=d.chunks)
                              for d in workspace.library(documents=members)]}

    @tool
    def search(knowledge_base_id: str, query: Annotated[str, Field(min_length=1, max_length=2000)],
               top_k: Annotated[int, Field(ge=1, le=20)] = 5,
               method: Literal["hybrid", "bm25", "dense"] = "hybrid", rerank: bool = True) -> dict[str, object]:
        """在指定知识库中本地检索，按相关性返回原文、位置和片段 ID。"""
        if not query.strip():
            raise WorkspaceError("检索词不能为空。")
        base = base_for(knowledge_base_id)
        if not base.documents:
            return {"results": []}
        options = Options(k=top_k, method=method, rerank=rerank)
        sources, *_ = retrieve(workspace, query.strip(), base.id, (), options, False, capture=False)
        return {"results": [dict(rank=i, **fragment(s)) for i, s in enumerate(sources, 1)]}

    @tool
    def get_chunk(knowledge_base_id: str, document_id: str, chunk_id: Annotated[int, Field(ge=1)],
                  context: Annotated[int, Field(ge=0, le=5)] = 1) -> dict[str, object]:
        """读取从 1 开始编号的片段及同一文档前后各 context 个片段，按原文顺序返回。"""
        if document_id not in base_for(knowledge_base_id).documents:
            raise WorkspaceError("该知识库中没有此文档。")
        numbers = list(range(max(1, chunk_id - context), chunk_id + context + 1))
        rows = workspace.store.get(where={"$and": [{"document_id": document_id}, {"chunk": {"$in": numbers}}]},
                                   include=["documents", "metadatas"])
        chunks = {m["chunk"]: fragment(Source.from_record(m, t))
                  for m, t in zip(rows["metadatas"], rows["documents"])}
        if chunk_id not in chunks:
            raise WorkspaceError("片段不存在，请检查 chunk_id。")
        return {"chunk": chunks[chunk_id], "before": [chunks[n] for n in numbers if n < chunk_id and n in chunks],
                "after": [chunks[n] for n in numbers if n > chunk_id and n in chunks]}

    app = server.streamable_http_app()

    async def authorize(scope, receive, send):
        if scope["type"] == "http":
            if health and scope["method"] == "GET" and scope["path"] == "/healthz":
                return await Response("ok", media_type="text/plain")(scope, receive, send)
            auth = dict(scope["headers"]).get(b"authorization", b"")
            if not service.token or not secrets.compare_digest(auth, f"Bearer {service.token}".encode()):
                response = Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
                return await response(scope, receive, send)
        return await app(scope, receive, send)

    return authorize


class McpService:
    def __init__(self, workspace, token):
        self.workspace = workspace
        self.storage = McpStorage(workspace.index_dir)
        self.token = token
        self.log_error = ""


class McpServer(McpService):
    def __init__(self, workspace):
        super().__init__(workspace, "")
        self.thread = None
        self.server = None
        self.error = ""
        self.stopping = False

    @property
    def active(self):
        return self.thread is not None and self.thread.is_alive()

    @property
    def running(self):
        return self.active and self.server is not None and self.server.started and not self.server.should_exit

    def access_token(self, *, rotate=False):
        if rotate or not self.token:
            self.token = self.storage.token(rotate=rotate)
        return self.token

    def start(self, port, enabled, resources=()):
        if (self.active or not (enabled or resources) or not set(enabled) <= TOOLS.keys()
                or not set(resources) <= RESOURCES.keys()):
            raise ValueError("请先停止服务并选择有效工具或资源。")
        self.access_token()
        self.log_error = ""
        self.error = ""
        self.server = None
        self.stopping = False
        self.thread = Thread(target=self._serve, args=(port, frozenset(enabled), frozenset(resources)),
                             name="TraceRAG MCP")
        self.thread.start()

    def _serve(self, port, enabled, resources):
        try:
            import uvicorn
            app = build_app(self, enabled, port, resources=resources)
            config = uvicorn.Config(app, host=HOST, port=port, log_config=None, access_log=False,
                                    proxy_headers=False, ws="none", timeout_graceful_shutdown=5)
            self.server = uvicorn.Server(config)
            if not self.stopping:
                self.server.run()
        except SystemExit:
            self.error = f"无法监听端口 {port}，请检查端口占用或更换端口。"
        except Exception as exc:
            self.error = f"服务启动或运行失败（{type(exc).__name__}），请检查项目依赖。"

    def stop(self):
        self.stopping = True
        if self.server is not None:
            self.server.should_exit = True
