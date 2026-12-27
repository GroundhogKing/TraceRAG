"""Shared read-only Streamable HTTP tools and desktop server lifecycle."""
import asyncio
from contextlib import asynccontextmanager
from contextvars import ContextVar
from functools import wraps
import secrets
import sqlite3
from threading import Thread
from time import perf_counter
from urllib.parse import urlsplit

from .engine import WorkspaceError
from .knowledge_service import KnowledgeService
from .mcp_storage import McpStorage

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


def client_label(request):
    # Stateless HTTP has no durable client identity. Never store arbitrary header text.
    agent = request.headers.get("user-agent", "").lower() if request else ""
    for marker, label in (("codex", "Codex"), ("claude", "Claude"), ("cursor", "Cursor"),
                          ("python-httpx", "Python HTTPX"), ("mcp-inspector", "MCP Inspector")):
        if marker in agent:
            return label
    return "未知客户端"


def build_app(service, enabled, port, *, resources=(), public_url="", health=False, rest=(), rest_docs=False):
    from mcp import McpError
    from mcp.server.fastmcp import FastMCP
    from mcp.server.transport_security import TransportSecuritySettings
    from mcp.types import ToolAnnotations
    from starlette.responses import Response
    from .mcp_resources import Catalog

    knowledge = service.knowledge
    catalog = Catalog(knowledge, resources)

    def run(operation, *args, **kwargs):
        try:
            return knowledge.run(operation, *args, **kwargs)
        except (WorkspaceError, McpError):
            raise
        except Exception:
            raise WorkspaceError("读取失败，请在 TraceRAG 中检查索引和本地模型。") from None

    # asyncio.to_thread copies the context. Each request owns its own summary.
    summary = ContextVar("mcp_call_summary")

    class LoggedMCP(FastMCP):
        @asynccontextmanager
        async def logged(self, name, *, available=True):
            request = self.get_context().request_context.request
            async with service.logged(request, "MCP", name, available=available) as info:
                handle = summary.set(info)
                try:
                    yield info
                finally:
                    summary.reset(handle)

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

    def register_tool(fn):
        @wraps(fn)
        async def invoke(**kwargs):
            try:
                return await asyncio.to_thread(knowledge.invoke, summary.get(), fn, **kwargs)
            except WorkspaceError:
                raise
            except Exception:
                raise WorkspaceError("读取失败，请在 TraceRAG 中检查索引和本地模型。") from None

        server.add_tool(invoke, annotations=ToolAnnotations(
            title=TOOLS[fn.__name__], readOnlyHint=True, openWorldHint=False))

    for name in TOOLS:
        if name in enabled:
            register_tool(getattr(knowledge, name))

    app = server.streamable_http_app()

    if rest:
        from .rest_api import DOC_PATHS, build_rest
        api = build_rest(service, rest, rest_docs)

    async def authorize(scope, receive, send):
        if scope["type"] == "http":
            if health and scope["method"] == "GET" and scope["path"] == "/healthz":
                return await Response("ok", media_type="text/plain")(scope, receive, send)
            headers = dict(scope["headers"])
            use_rest = rest and (scope["path"] not in ("/mcp", "/mcp/") or not (enabled or resources))
            if use_rest:
                if headers.get(b"host", b"").decode("latin1").lower() not in hosts:
                    return await Response(status_code=421)(scope, receive, send)
                if b"origin" in headers and headers[b"origin"].decode("latin1") not in origins:
                    return await Response(status_code=403)(scope, receive, send)
                if rest_docs and scope["path"] in DOC_PATHS:
                    return await api(scope, receive, send)
            auth = headers.get(b"authorization", b"")
            if not service.token or not secrets.compare_digest(auth, f"Bearer {service.token}".encode()):
                response = Response(status_code=401, headers={"WWW-Authenticate": "Bearer"})
                return await response(scope, receive, send)
            if use_rest:
                return await api(scope, receive, send)
        return await app(scope, receive, send)

    return authorize


class McpService:
    def __init__(self, workspace, token):
        self.workspace = workspace
        self.knowledge = KnowledgeService(workspace)
        self.storage = McpStorage(workspace.index_dir)
        self.token = token
        self.log_error = ""

    @asynccontextmanager
    async def logged(self, request, protocol, name, *, available=True):
        start = perf_counter()
        client = client_label(request)
        info = dict(base="", total=None, refs=[])
        status = "失败" if available else "未开放"
        try:
            yield info
            status = "成功"
        finally:
            elapsed = round((perf_counter() - start) * 1000)
            try:
                await asyncio.to_thread(self.storage.record, client, name,
                                        status=status, elapsed=elapsed, protocol=protocol, **info)
            except (sqlite3.Error, OSError):
                self.log_error = "部分调用记录保存失败，请检查数据目录。"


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

    def start(self, port, enabled, resources=(), *, rest=(), rest_docs=False):
        if (self.active or not (enabled or resources or rest) or not set(enabled) <= TOOLS.keys()
                or not set(resources) <= RESOURCES.keys() or not set(rest) <= (TOOLS | RESOURCES).keys()):
            raise ValueError("请先停止服务并选择有效工具、资源或 REST 接口。")
        self.access_token()
        self.log_error = ""
        self.error = ""
        self.server = None
        self.stopping = False
        self.thread = Thread(target=self._serve, name="TraceRAG HTTP",
                             args=(port, frozenset(enabled), frozenset(resources), frozenset(rest), rest_docs))
        self.thread.start()

    def _serve(self, port, enabled, resources, rest, rest_docs):
        try:
            import uvicorn
            app = build_app(self, enabled, port, resources=resources, rest=rest, rest_docs=rest_docs)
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
