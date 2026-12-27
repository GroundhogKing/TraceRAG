"""Route metadata for the desktop and the standalone HTTP adapter."""

PREFIX = "/api/v1"
ROUTES = {
    "list_knowledge_bases": ("GET", "/bases"),
    "list_documents": ("GET", "/bases/{base_id}/documents"),
    "search": ("POST", "/search"),
    "get_chunk": ("GET", "/bases/{base_id}/documents/{doc_id}/chunks/{chunk_id}"),
    "knowledge_bases": ("GET", "/bases/{base_id}"),
    "documents": ("GET", "/documents/{doc_id}/content"),
}
