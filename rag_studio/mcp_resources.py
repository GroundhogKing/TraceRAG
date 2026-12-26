"""Live MCP catalog. Resolve IDs from current memberships, never from client paths."""
import json
from urllib.parse import unquote

from mcp import McpError
from mcp.server.lowlevel.helper_types import ReadResourceContents
from mcp.types import ErrorData, Resource, ResourceTemplate

BASES = "tracerag://knowledge-bases"
DOCS = "tracerag://documents"
JSON = "application/json"
TEXT = "text/plain"


def json_content(value):
    return [ReadResourceContents(content=json.dumps(value, ensure_ascii=False), mime_type=JSON)]


class Catalog:
    def __init__(self, workspace, enabled):
        self.workspace = workspace
        self.enabled = frozenset(enabled)

    def templates(self):
        items = []
        if "knowledge_bases" in self.enabled:
            items.append(ResourceTemplate(uriTemplate=BASES + "/{knowledge_base_id}", name="知识库详情",
                                          description="知识库名称与成员文档清单", mimeType=JSON))
        if "documents" in self.enabled:
            items.append(ResourceTemplate(uriTemplate=DOCS + "/{document_id}", name="文档全文",
                                          description="知识库成员文档的解析文本", mimeType=TEXT))
        return items

    def listing(self):
        if not self.enabled:
            return []
        bases = self.workspace.archive.bases().values()
        items = []
        if "knowledge_bases" in self.enabled:
            items.append(Resource(uri=BASES, name="全部知识库", mimeType=JSON))
            items.extend(Resource(uri=f"{BASES}/{b.id}", name=b.name, mimeType=JSON,
                                  description=f"知识库 · {len(b.documents)} 份文档") for b in bases)
        if "documents" in self.enabled:
            members = {doc for b in bases for doc in b.documents}
            items.extend(Resource(uri=f"{DOCS}/{d.document_id}", name=d.name, mimeType=TEXT,
                                  description="文档全文") for d in self.workspace.library(documents=members))
        return items

    def read(self, uri, info):
        bases = self.workspace.archive.bases()
        if "knowledge_bases" in self.enabled:
            if uri == BASES:
                info["total"] = len(bases)
                return json_content({"knowledge_bases": [
                    dict(knowledge_base_id=b.id, name=b.name, document_count=len(b.documents),
                         uri=f"{BASES}/{b.id}") for b in bases.values()]})
            if uri.startswith(BASES + "/"):
                base = bases.get(unquote(uri[len(BASES) + 1:]))
                if base:
                    info["base"] = base.id
                    docs = []
                    for d in self.workspace.library(documents=base.documents):
                        item = dict(document_id=d.document_id, name=d.name, chunk_count=d.chunks)
                        if "documents" in self.enabled:
                            item["uri"] = f"{DOCS}/{d.document_id}"
                        docs.append(item)
                    info["total"] = len(docs)
                    return json_content(dict(knowledge_base_id=base.id, name=base.name,
                                             document_count=len(docs), documents=docs))
        if "documents" in self.enabled and uri.startswith(DOCS + "/"):
            doc = uri[len(DOCS) + 1:]
            if any(doc in b.documents for b in bases.values()):
                report = self.workspace.archive.get(doc)
                if report and report.get("blocks"):
                    text = "\n\n".join(block["text"] for block in report["blocks"])
                else:
                    # Legacy indexes can lack a parse report. Do not reopen the original file.
                    text = "\n\n".join(c.text for c in self.workspace.chunks(doc))
                if text:
                    info.update(total=1, refs=[(doc, None)])
                    return [ReadResourceContents(content=text, mime_type=TEXT)]
        raise McpError(ErrorData(code=-32002, message="资源不存在或未开放。"))
