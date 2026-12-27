"""Foreground MCP / REST server and local administration. No desktop imports."""
import argparse
from dataclasses import asdict, dataclass
import json
import os
from pathlib import Path
import re
import secrets
import sqlite3
import sys
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from dotenv import load_dotenv
from filelock import FileLock, Timeout

from .engine import AppConfig, ROOT, Workspace, WorkspaceError, collect_files
from .mcp_server import DEFAULT_PORT, HOST, RESOURCES, TOOLS, McpService, build_app
from .mcp_storage import McpStorage, MAX_CALLS
from .models import EMBEDDING_MODEL, RERANKER_MODEL, encoder


def public_origin(value):
    if not value:
        return ""
    try:
        url = urlsplit(value)
        if (url.scheme == "https" and url.hostname and url.path in ("", "/")
                and re.fullmatch(r"[a-zA-Z0-9.-]+(:[0-9]+)?", url.netloc)
                and not url.query and not url.fragment and url.port != 0):
            return "https://" + url.netloc.lower()
    except ValueError:
        pass
    raise WorkspaceError("TRACERAG_PUBLIC_URL 应为 HTTPS 来源，例如 https://rag.example.com，不含 /mcp。")


@dataclass(frozen=True)
class Settings:
    data: Path
    host: str
    port: int
    tools: frozenset[str]
    resources: frozenset[str]
    rest: frozenset[str]
    rest_docs: bool
    public_url: str
    log_level: str

    @classmethod
    def load(cls, args):
        data = Path(os.getenv("TRACERAG_DATA_DIR") or ROOT / "data/server").resolve()
        if (data / "chroma").resolve() == (ROOT / "data/chroma").resolve():
            raise WorkspaceError("Server 需使用独立数据目录，请勿与桌面端共用索引。")
        host = getattr(args, "host", os.getenv("TRACERAG_HOST", HOST))
        if host not in (HOST, "0.0.0.0"):
            raise WorkspaceError("TRACERAG_HOST 仅支持 127.0.0.1 或 0.0.0.0。")
        try:
            port = int(getattr(args, "port", os.getenv("TRACERAG_PORT", DEFAULT_PORT)))
        except ValueError:
            port = 0
        if not 1 <= port <= 65535:
            raise WorkspaceError("端口应为 1–65535。")

        def selection(key, choices, default=""):
            raw = os.getenv(key, default).strip()
            values = frozenset(t.strip() for t in raw.split(",")) if raw else frozenset()
            if not values <= choices.keys():
                raise WorkspaceError(f"{key} 可选 " + ", ".join(choices))
            return values

        def flag(key):
            value = os.getenv(key, "false").strip().lower()
            if value not in ("true", "false"):
                raise WorkspaceError(f"{key} 必须为 true 或 false。")
            return value == "true"

        tools = selection("TRACERAG_TOOLS", TOOLS, ",".join(TOOLS))
        resources = selection("TRACERAG_RESOURCES", RESOURCES)
        endpoints = TOOLS | RESOURCES
        rest = selection("TRACERAG_REST_ENDPOINTS", endpoints, ",".join(endpoints))
        if not flag("TRACERAG_REST_ENABLED"):
            rest = frozenset()
        elif not rest:
            raise WorkspaceError("启用 REST 时请至少选择一个接口。")
        rest_docs = flag("TRACERAG_REST_DOCS") and bool(rest)
        if not tools and not resources and not rest:
            raise WorkspaceError("请至少启用一项工具、资源或 REST 接口。")
        level = os.getenv("TRACERAG_LOG_LEVEL", "info").lower()
        if level not in ("info", "warning", "error"):
            raise WorkspaceError("TRACERAG_LOG_LEVEL 可选 info、warning、error。")
        return cls(data, host, port, tools, resources, rest, rest_docs,
                   public_origin(os.getenv("TRACERAG_PUBLIC_URL", "")), level)

    @property
    def token_file(self):
        return Path(os.getenv("TRACERAG_MCP_TOKEN_FILE") or self.data / "mcp.key")

    def credential(self):
        token = os.getenv("TRACERAG_MCP_TOKEN")
        if token is not None and os.getenv("TRACERAG_MCP_TOKEN_FILE"):
            raise WorkspaceError("令牌环境变量与密钥文件只能指定一项。")
        if token is None:
            try:
                token = self.token_file.read_text(encoding="ascii").strip()
            except (OSError, UnicodeError):
                raise WorkspaceError("无法读取密钥文件，请先运行 init-token 或配置 Server 令牌。") from None
        if not re.fullmatch(r"[A-Za-z0-9._~+/-]{32,256}={0,2}", token):
            raise WorkspaceError("Server 令牌格式无效，请使用 init-token 生成的高强度随机令牌。")
        return token

    def init_token(self, rotate):
        if "TRACERAG_MCP_TOKEN" in os.environ:
            raise WorkspaceError("正在使用环境变量令牌，请在部署环境中管理。")
        path = self.token_file
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and not rotate:
            raise WorkspaceError("密钥文件已存在。确认更新全部客户端时请指定 --rotate。")
        with NamedTemporaryFile(dir=path.parent, delete=False) as stream:
            stream.write(secrets.token_urlsafe(32).encode() + b"\n")
        tmp = Path(stream.name)
        try:
            if rotate:
                tmp.replace(path)
            else:
                os.link(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        print(f"已保存密钥文件 {path}，请仅通过安全渠道配置客户端。")


def serve(cfg, workspace):
    import uvicorn
    service = McpService(workspace, cfg.credential())
    # Finish any migration and load search models before reporting readiness.
    workspace.store.get(limit=1, include=[])
    if "search" in cfg.tools or "search" in cfg.rest:
        for model in (EMBEDDING_MODEL, RERANKER_MODEL):
            encoder(model)
    app = build_app(service, cfg.tools, cfg.port, resources=cfg.resources, public_url=cfg.public_url,
                    health=True, rest=cfg.rest, rest_docs=cfg.rest_docs)
    config = uvicorn.Config(app, host=cfg.host, port=cfg.port, log_level=cfg.log_level,
                            proxy_headers=False, ws="none", access_log=False, timeout_graceful_shutdown=30)
    if cfg.tools or cfg.resources:
        print("TraceRAG /mcp · " + ", ".join(sorted(cfg.tools | cfg.resources)), flush=True)
    if cfg.rest:
        print("TraceRAG /api/v1 · " + ", ".join(sorted(cfg.rest)), flush=True)
    server = uvicorn.Server(config)
    server.run()
    return 0 if server.started else 1


def output(value):
    print(json.dumps(value, ensure_ascii=False, indent=2))


def manage(args, workspace):
    archive = workspace.archive
    if args.command == "create-base":
        output({"knowledge_base_id": archive.save_base(args.name, [])})
        return 0
    bases = archive.bases()
    if args.command == "list-bases":
        output([dict(knowledge_base_id=b.id, name=b.name, document_count=len(b.documents))
                for b in bases.values()])
        return 0
    base = bases.get(args.base) or next((b for b in bases.values() if b.name == args.base), None)
    if not base:
        raise WorkspaceError("知识库不存在，请先运行 list-bases 核对名称或 ID。")
    if args.command == "list-documents":
        output([asdict(d) for d in workspace.library(documents=base.documents)])
    elif args.command == "remove-member":
        if args.document_id not in base.documents:
            raise WorkspaceError("该文档不属于指定知识库。")
        archive.remove_member(base.id, args.document_id)
        output({"removed": args.document_id})
    elif args.command == "import":
        files, errors = collect_files(args.paths)
        if not files:
            raise WorkspaceError("没有找到受支持的文档，请检查目录和读取权限。")
        report = workspace.import_files(files, base_id=base.id)
        errors.extend(report.errors)
        output(dict(added=report.added, duplicates=report.duplicates, joined=report.joined, errors=errors))
        return int(bool(errors))
    return 0


def parser():
    bind = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    bind.add_argument("--host", help="127.0.0.1 or 0.0.0.0")
    bind.add_argument("--port", type=int)
    cli = argparse.ArgumentParser(description=__doc__, parents=[bind])
    commands = cli.add_subparsers(dest="command")
    commands.add_parser("serve", parents=[bind], help="运行独立 MCP / REST 服务（默认）")
    commands.add_parser("models", help="下载并校验本地模型")
    commands.add_parser("init-token", help="生成密钥文件").add_argument("--rotate", action="store_true")
    commands.add_parser("calls", help="查看调用记录").add_argument("--limit", type=int, default=20)
    commands.add_parser("create-base", help="创建知识库").add_argument("name")
    commands.add_parser("list-bases", help="列出知识库")
    for command, help_text in (("list-documents", "列出库中文档"), ("import", "导入文件或文件夹"),
                               ("remove-member", "从知识库移出文档，保留索引")):
        sub = commands.add_parser(command, help=help_text)
        sub.add_argument("--base", required=True, help="知识库名称或 ID")
        if command == "import":
            sub.add_argument("paths", type=Path, nargs="+")
        elif command == "remove-member":
            sub.add_argument("document_id")
    return cli


def main(argv=None):
    args = parser().parse_args(argv)
    load_dotenv(ROOT / ".env.server", interpolate=False)
    try:
        cfg = Settings.load(args)
        index = cfg.data / "chroma"
        if args.command == "calls":
            if not 1 <= args.limit <= MAX_CALLS:
                raise WorkspaceError(f"--limit 的范围是 1–{MAX_CALLS}。")
            output([dict(row) for row in McpStorage(index).recent()[:args.limit]])
            return 0
        cfg.data.mkdir(parents=True, exist_ok=True)
        with FileLock(str(cfg.data / "server.lock"), timeout=0):
            if args.command == "init-token":
                cfg.init_token(args.rotate)
            elif args.command == "models":
                from setup_models import install
                install()
            else:
                workspace = Workspace(AppConfig(), index)
                if args.command in (None, "serve"):
                    return serve(cfg, workspace)
                return manage(args, workspace)
        return 0
    except Timeout:
        print("索引正在使用中。请先停止 Server 或等待其他管理命令结束。", file=sys.stderr)
    except (WorkspaceError, sqlite3.Error, OSError) as exc:
        print(f"TraceRAG: {exc}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
