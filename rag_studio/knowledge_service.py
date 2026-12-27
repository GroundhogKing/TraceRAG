"""Read-only knowledge operations shared by MCP and REST."""
from typing import Annotated, Literal

from pydantic import Field

from .engine import Source, WorkspaceError
from .retrieval import Options, retrieve


class MissingItem(WorkspaceError):
    pass


class IndexBusy(WorkspaceError):
    pass


def fragment(source):
    return dict(document_id=source.document_id, document_name=source.name, page=source.page,
                chunk_id=source.chunk, location=source.location, text=source.text)


class KnowledgeService:
    def __init__(self, workspace):
        self.workspace = workspace

    def run(self, operation, *args, **kwargs):
        if not self.workspace.index_lock.acquire(timeout=3):
            raise IndexBusy("索引正在使用中，请稍后重试。")
        try:
            return operation(*args, **kwargs)
        finally:
            self.workspace.index_lock.release()

    def invoke(self, info, operation, **kwargs):
        result = self.run(operation, **kwargs)
        info["base"] = kwargs.get("knowledge_base_id", "")
        if "content" in result:
            info.update(total=1, refs=[(result["document_id"], None)])
        elif "chunk" in result or "results" in result:
            rows = (result["results"] if "results" in result
                    else [result["chunk"], *result["before"], *result["after"]])
            info.update(total=len(rows), refs=[(r["document_id"], r["chunk_id"]) for r in rows])
        else:
            info["total"] = len(result.get("documents", result.get("knowledge_bases", [])))
        return result

    def base_for(self, key):
        base = self.workspace.archive.bases().get(key)
        if not base or not key.startswith("kb:"):
            raise MissingItem("知识库不存在，请检查 knowledge_base_id。")
        return base

    def list_knowledge_bases(self) -> dict[str, object]:
        """列出所有知识库的 ID、名称和文档数。"""
        return {"knowledge_bases": [
            dict(knowledge_base_id=b.id, name=b.name, document_count=len(b.documents))
            for b in self.workspace.archive.bases().values()]}

    def list_documents(self, knowledge_base_id: str) -> dict[str, object]:
        """列出指定知识库中的文档 ID、名称和片段数。"""
        members = self.base_for(knowledge_base_id).documents
        return {"documents": [dict(document_id=d.document_id, name=d.name, chunk_count=d.chunks)
                              for d in self.workspace.library(documents=members)]}

    def search(self, knowledge_base_id: str, query: Annotated[str, Field(min_length=1, max_length=2000)],
               top_k: Annotated[int, Field(ge=1, le=20)] = 5,
               method: Literal["hybrid", "bm25", "dense"] = "hybrid", rerank: bool = True) -> dict[str, object]:
        """在指定知识库中本地检索，按相关性返回原文、位置和片段 ID。"""
        if not query.strip():
            raise WorkspaceError("检索词不能为空。")
        base = self.base_for(knowledge_base_id)
        if not base.documents:
            return {"results": []}
        options = Options(k=top_k, method=method, rerank=rerank)
        sources, *_ = retrieve(self.workspace, query.strip(), base.id, (), options, False, capture=False)
        return {"results": [dict(rank=i, **fragment(s)) for i, s in enumerate(sources, 1)]}

    def get_chunk(self, knowledge_base_id: str, document_id: str, chunk_id: Annotated[int, Field(ge=1)],
                  context: Annotated[int, Field(ge=0, le=5)] = 1) -> dict[str, object]:
        """读取从 1 开始编号的片段及同一文档前后各 context 个片段，按原文顺序返回。"""
        if document_id not in self.base_for(knowledge_base_id).documents:
            raise MissingItem("该知识库中没有此文档。")
        numbers = list(range(max(1, chunk_id - context), chunk_id + context + 1))
        rows = self.workspace.store.get(
            where={"$and": [{"document_id": document_id}, {"chunk": {"$in": numbers}}]},
            include=["documents", "metadatas"])
        chunks = {m["chunk"]: fragment(Source.from_record(m, t))
                  for m, t in zip(rows["metadatas"], rows["documents"])}
        if chunk_id not in chunks:
            raise MissingItem("片段不存在，请检查 chunk_id。")
        return {"chunk": chunks[chunk_id], "before": [chunks[n] for n in numbers if n < chunk_id and n in chunks],
                "after": [chunks[n] for n in numbers if n > chunk_id and n in chunks]}

    def base_detail(self, knowledge_base_id):
        base = self.base_for(knowledge_base_id)
        docs = self.list_documents(base.id)["documents"]
        return dict(knowledge_base_id=base.id, name=base.name, document_count=len(docs), documents=docs)

    def document_content(self, document_id):
        if not any(document_id in b.documents for b in self.workspace.archive.bases().values()):
            raise MissingItem("文档不存在。")
        report = self.workspace.archive.get(document_id)
        if report and report.get("blocks"):
            text = "\n\n".join(block["text"] for block in report["blocks"])
        else:
            # Legacy indexes never require reopening client-supplied paths.
            text = "\n\n".join(c.text for c in self.workspace.chunks(document_id))
        if not text:
            raise MissingItem("文档不存在。")
        doc = next(iter(self.workspace.library(documents=[document_id])), None)
        if not doc:
            raise MissingItem("文档不存在。")
        return dict(document_id=document_id, name=doc.name, content=text)
