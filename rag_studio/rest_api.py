"""Optional read-only HTTP adapter. The shared ASGI gate authenticates before body parsing."""
import asyncio
from pathlib import Path as FilePath
from typing import Annotated, Literal
from urllib.parse import quote

from fastapi import Depends, FastAPI, HTTPException, Path, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import HTTPBearer
from pydantic import BaseModel, ConfigDict, Field

from .knowledge_service import IndexBusy, MissingItem
from .rest_routes import PREFIX, ROUTES

DOC_PATHS = {"/docs", "/openapi.json", "/docs/swagger-ui-bundle.js", "/docs/swagger-ui.css"}


class SearchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    knowledge_base_id: str = Field(min_length=1)
    query: str = Field(min_length=1, max_length=2000, pattern=r"\S")
    top_k: int = Field(default=5, ge=1, le=20)
    method: Literal["hybrid", "bm25", "dense"] = "hybrid"
    rerank: bool = True


class BaseInfo(BaseModel):
    knowledge_base_id: str
    name: str
    document_count: int


class DocumentInfo(BaseModel):
    document_id: str
    name: str
    chunk_count: int


class Member(DocumentInfo):
    content_url: str | None = None


class BaseDetail(BaseInfo):
    documents: list[Member]


class DocumentText(BaseModel):
    document_id: str
    name: str
    content: str


class Fragment(BaseModel):
    document_id: str
    document_name: str
    page: int
    chunk_id: int
    location: str
    text: str


class Hit(Fragment):
    rank: int


class Bases(BaseModel):
    knowledge_bases: list[BaseInfo]


class Documents(BaseModel):
    documents: list[DocumentInfo]


class SearchResults(BaseModel):
    results: list[Hit]


class Context(BaseModel):
    chunk: Fragment
    before: list[Fragment]
    after: list[Fragment]


def build_rest(service, enabled, docs):
    api = FastAPI(title="TraceRAG", version="1.0.0", redirect_slashes=False,
                  openapi_url="/openapi.json" if docs else None, docs_url=None, redoc_url=None)
    if docs:
        from swagger_ui_bundle import swagger_ui_path

        @api.get("/docs", include_in_schema=False)
        async def swagger():
            return get_swagger_ui_html(
                openapi_url="/openapi.json", title="TraceRAG REST API",
                swagger_js_url="/docs/swagger-ui-bundle.js", swagger_css_url="/docs/swagger-ui.css",
                swagger_favicon_url="data:,", swagger_ui_parameters={"validatorUrl": None})

        @api.get("/docs/{asset}", include_in_schema=False)
        async def swagger_asset(asset: str):
            if "/docs/" + asset not in DOC_PATHS:
                raise HTTPException(404)
            return FileResponse(FilePath(swagger_ui_path) / asset)

    @api.exception_handler(RequestValidationError)
    async def invalid(request, exc):
        # Do not reflect the request body, query text or unexpected fields.
        return JSONResponse({"detail": "请求参数不符合接口定义。"}, status_code=422)

    def endpoint(name):
        method, path = ROUTES[name]

        def register(fn):
            if name in enabled:
                api.add_api_route(PREFIX + path, fn, methods=[method], operation_id=name,
                                  dependencies=[Depends(HTTPBearer())], response_model_exclude_none=True)
            return fn
        return register

    knowledge = service.knowledge

    async def invoke(request, operation, **kwargs):
        name = request.scope["route"].operation_id
        async with service.logged(request, "REST", name) as info:
            try:
                return await asyncio.to_thread(knowledge.invoke, info, operation, **kwargs)
            except MissingItem:
                raise HTTPException(404, "请求的资源不存在。") from None
            except IndexBusy:
                raise HTTPException(503, "索引忙，请稍后重试。", headers={"Retry-After": "3"}) from None
            except Exception:
                raise HTTPException(500, "读取失败，请检查索引和模型。") from None

    @endpoint("list_knowledge_bases")
    async def bases(request: Request) -> Bases:
        """列出知识库及文档数量。"""
        return await invoke(request, knowledge.list_knowledge_bases)

    @endpoint("list_documents")
    async def documents(request: Request, base_id: str) -> Documents:
        """列出知识库成员及片段数。"""
        return await invoke(request, knowledge.list_documents, knowledge_base_id=base_id)

    @endpoint("search")
    async def search(request: Request, body: SearchRequest) -> SearchResults:
        """检索相关片段，按相关性排序。"""
        return await invoke(request, knowledge.search, **body.model_dump())

    @endpoint("get_chunk")
    async def chunk(request: Request, base_id: str, doc_id: str,
                    chunk_id: Annotated[int, Path(ge=1, le=2147483647)],
                    context: Annotated[int, Query(ge=0, le=5)] = 1) -> Context:
        """读取指定片段和前后各 context 个片段。"""
        return await invoke(request, knowledge.get_chunk, knowledge_base_id=base_id,
                            document_id=doc_id, chunk_id=chunk_id, context=context)

    @endpoint("knowledge_bases")
    async def detail(request: Request, base_id: str) -> BaseDetail:
        """读取知识库详情，开放全文时附带相对链接。"""
        result = await invoke(request, knowledge.base_detail, knowledge_base_id=base_id)
        if "documents" in enabled:
            for doc in result["documents"]:
                doc["content_url"] = PREFIX + "/documents/" + quote(doc["document_id"], safe="") + "/content"
        return result

    @endpoint("documents")
    async def content(request: Request, doc_id: str) -> DocumentText:
        """读取当前知识库成员的解析全文。"""
        return await invoke(request, knowledge.document_content, document_id=doc_id)

    return api
