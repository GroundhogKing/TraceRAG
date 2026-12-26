from __future__ import annotations

import re
import unicodedata
from collections import Counter
from itertools import groupby
from dataclasses import dataclass
from functools import cached_property, wraps
from threading import Lock
from hashlib import sha256
from .parsing import SUPPORTED_TYPES, parse
from .archive import Archive
from .prompts import MODES, Template, system_prompt
from pathlib import Path

from .llm import AppConfig, WorkspaceError
from .models import EMBEDDING_MODEL, SemanticEmbeddings
from .retrieval import Options, retrieve
from time import perf_counter

ROOT = Path(__file__).resolve().parents[1]
CHUNK_SIZE, CHUNK_OVERLAP = 420, 60
SAMPLE = ROOT / "README.md"
MAX_FILE_BYTES = 20 * 1024 * 1024
TOKENS = re.compile(r"[\u3400-\u9fff]+|[a-z0-9]+")


@dataclass(frozen=True)
class LibraryEntry:
    document_id: str
    name: str
    chunks: int


@dataclass(frozen=True)
class ImportReport:
    entries: list[LibraryEntry]
    added: int
    duplicates: int
    errors: list[str]
    joined: int = 0


def collect_files(paths: list[Path]) -> tuple[list[Path], list[str]]:
    """Expand dropped directories before asking for vision consent."""
    files = {}
    errors = []

    def unreadable(error):
        errors.append(f"{error.filename} · 无法读取目录。")

    for path in paths:
        if not path.is_dir():
            files[path] = None
            continue
        for root, dirs, names in path.walk(on_error=unreadable):
            dirs[:] = sorted(d for d in dirs if d not in {".git", ".venv", "__pycache__"}
                             and not (root / d).is_junction())
            for name in sorted(names):
                file = root / name
                if (file.suffix.lower() in SUPPORTED_TYPES and not name.startswith("~$")
                        and not file.is_symlink() and file.is_file()):
                    files[file] = None
    return list(files), errors


@dataclass(frozen=True)
class Source:
    name: str
    page: int
    chunk: int
    text: str

    document_id: str = ""
    kind: str = ""
    method: str = ""
    position: str = ""
    asset: int = 0
    block: int = 0
    format: str = ""
    characters: int = 0

    @classmethod
    def from_record(cls, meta, text):
        return cls(text=text, **{key: meta[key] for key in cls.__dataclass_fields__ if key in meta and key != "text"})

    @property
    def location(self) -> str:
        page = f"第 {self.page} 页" if self.page and not self.position.startswith(("幻灯片", "第 ")) else ""
        method = self.method if self.method != "文本提取" else ""
        return " · ".join(x for x in (page, self.position, method, f"片段 {self.chunk}") if x)


@dataclass(frozen=True)
class Answer:
    text: str
    sources: list[Source]
    generated: bool = False
    trace: dict | None = None


def terms(text: str) -> list[str]:
    words = TOKENS.findall(unicodedata.normalize("NFKC", text).casefold())
    result = []
    for word in words:
        if word.isascii():
            result.append(word)
        else:
            result.extend(word)
            result.extend(word[index:index + 2] for index in range(len(word) - 1))
    return result


def index_write(operation):
    """Keep MCP reads outside partially written imports and rollback."""
    @wraps(operation)
    def locked(self, *args, **kwargs):
        with self.index_lock:
            return operation(self, *args, **kwargs)
    return locked


class Workspace:
    def __init__(self, config: AppConfig, index_dir: Path = ROOT / "data" / "chroma"):
        self.config = config
        self.index_dir = index_dir
        self.archive = Archive(index_dir)
        self.index_lock = Lock()
        self.sparse = None
        self.progress = None

    @cached_property
    def store(self):
        from chromadb.config import Settings
        from langchain_chroma import Chroma

        import chromadb
        client = chromadb.PersistentClient(path=str(self.index_dir), settings=Settings(anonymized_telemetry=False))
        store = Chroma(client=client, collection_name="tracerag_bge_m3_v1",
                       embedding_function=SemanticEmbeddings(),
                       collection_configuration={"hnsw": {"space": "cosine"}})
        marker = self.index_dir / "bge-m3-v1-ready"
        if not marker.exists():
            collections = {c.name for c in client.list_collections()}
            # A completed small-model migration supersedes the original lexical index,
            # even when the user has since removed every document.
            legacy = "zhiyu_bge_zh_v1"
            if "zhiyu_lexical_v1" in collections and not (self.index_dir / "bge-migrated").exists():
                legacy = "zhiyu_lexical_v1"
            if legacy in collections:
                old = client.get_collection(legacy)
                # Dynamic quantization depends on the batch. Preserve per-document
                # chunk order and boundaries used by the normal import path.
                records = old.get(include=["metadatas"])
                rows = zip(records["ids"], records["metadatas"])
                total, done = len(records["ids"]), 0
                for _, group in groupby(rows, key=lambda row: row[1]["document_id"]):
                    ordered = sorted(group, key=lambda row: row[1]["chunk"])
                    for offset in range(0, len(ordered), 128):
                        if self.progress:
                            self.progress(f"正在用 {EMBEDDING_MODEL} 重建索引 · {done}/{total}")
                        ids, metadata = zip(*ordered[offset:offset + 128])
                        batch = old.get(ids=list(ids), include=["documents"])
                        texts = dict(zip(batch["ids"], batch["documents"]))
                        store.add_texts([texts[key] for key in ids], metadatas=list(metadata), ids=list(ids))
                        done += len(ids)
                if set(store.get(include=[])["ids"]) != set(records["ids"]):
                    raise WorkspaceError("新索引片段编号不一致，已保留旧索引，请重试。")
            marker.touch()
        return store

    def library(self, *, documents=None) -> list[LibraryEntry]:
        if documents is not None and not documents:
            return []
        where = {"document_id": {"$in": list(documents)}} if documents else None
        metadata = self.store.get(where=where, include=["metadatas"])["metadatas"] or []
        counts = Counter((item["document_id"], item["name"]) for item in metadata)
        return sorted(
            (LibraryEntry(document_id, name, count) for (document_id, name), count in counts.items()),
            key=lambda entry: entry.name.casefold(),
        )

    @index_write
    def import_files(self, files: list[Path], vision=None, *, base_id=None) -> ImportReport:
        if base_id and base_id not in self.archive.bases():
            raise WorkspaceError("知识库已删除，请重新选择。")
        self.sparse = None
        added = duplicates = 0
        documents = set()
        errors = []
        for idx, path in enumerate(files, 1):
            if self.progress:
                self.progress(f"读取文档 {idx}/{len(files)} · {path.name[:16]}")
            try:
                document_id, created = self._add_file(path, vision)
                documents.add(document_id)
                if created:
                    added += 1
                else:
                    duplicates += 1
            except (OSError, WorkspaceError) as error:
                detail = str(error) if isinstance(error, WorkspaceError) else "无法读取文件。"
                errors.append(f"{path} · {detail}")
        joined = self.archive.add_members(base_id, documents) if base_id and documents else 0
        return ImportReport(self.library(), added, duplicates, errors, joined)

    def chunks(self, doc):
        records = self.store.get(where={"document_id": doc}, include=["documents", "metadatas"])
        chunks = sorted((Source.from_record(m, t) for m, t in zip(records["metadatas"], records["documents"])),
                        key=lambda c: c.chunk)
        return chunks

    def report(self, doc):
        return self.archive.get(doc), self.chunks(doc)

    @index_write
    def reparse(self, doc, vision=None, path=None):
        self.sparse = None
        self._add_file(path or self.archive.original(doc), vision, doc)
        return self.library()

    def _add_file(self, path: Path, vision=None, replace_id=None) -> tuple[str, bool]:
        from langchain_core.documents import Document
        from langchain_text_splitters import RecursiveCharacterTextSplitter

        suffix = path.suffix.lower()
        if suffix not in SUPPORTED_TYPES:
            raise WorkspaceError("不支持该格式，请查看资料库的格式说明。")
        with path.open("rb") as stream:
            content = stream.read(MAX_FILE_BYTES + 1)
        if len(content) > MAX_FILE_BYTES:
            raise WorkspaceError("文件超过 20 MB。")
        document_id = sha256(content).hexdigest()
        if replace_id and replace_id != document_id:
            raise WorkspaceError("文件内容与原索引不一致，请作为新文件导入。")
        store = self.store
        if not replace_id and store.get(where={"document_id": document_id}, limit=1, include=[])["ids"]:
            return document_id, False

        start = perf_counter()
        parsed = parse(content, suffix, vision, self.progress)
        extracted = perf_counter()
        if self.progress:
            self.progress(f"正在切分 {len(parsed.blocks)} 个内容块…")
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=CHUNK_SIZE,
            chunk_overlap=CHUNK_OVERLAP,
            separators=["\n## ", "\n\n", "\n", "。", "！", "？", ". ", " ", ""],
        )
        chunks = []
        for number, block in enumerate(parsed.blocks, 1):
            page, text = block.page, block.text
            sections = re.split(r"(?m)(?=^#{2,6}[ \t]+)", text) if suffix == ".md" else [text]
            if len(sections) > 1 and re.fullmatch(r"\s*#[ \t]+[^\n]+\s*", sections[0]):
                sections[:2] = ["".join(sections[:2])]
            fragments = (chunk for section in sections for chunk in splitter.split_text(section))
            for chunk in fragments:
                if terms(chunk):
                    chunks.append(Document(page_content=chunk, metadata={
                        "name": path.name,
                        "document_id": document_id,
                        "page": page, "block": number, "kind": block.kind, "method": block.method,
                        "position": block.position, "asset": block.asset, "format": suffix[1:],
                        "characters": len(chunk),
                        "chunk": len(chunks) + 1,
                    }))
        if not chunks:
            detail = parsed.warnings[-1] if parsed.warnings else "没有识别到正文"
            raise WorkspaceError(f"未提取到可检索文本。{detail}。纯图形可启用视觉分析后重试。")
        split = perf_counter()
        ids = [f"{document_id}:{index}" for index in range(len(chunks))]
        backup = store.get(where={"document_id": document_id}, include=["documents", "metadatas", "embeddings"]) if replace_id else None
        try:
            for offset in range(0, len(ids), 128):
                if self.progress:
                    self.progress(f"正在写入向量索引 · {offset}/{len(ids)}")
                store.add_documents(chunks[offset:offset+128], ids=ids[offset:offset+128])
            if backup:
                obsolete = set(backup["ids"]) - set(ids)
                if obsolete:
                    store.delete(ids=list(obsolete))
            timings = {
                "提取与结构化": max(0, (extracted-start)*1000 - parsed.ocr_ms - parsed.vision_ms),
                "图片 OCR": parsed.ocr_ms, "视觉分析": parsed.vision_ms,
                "文本分块": (split-extracted)*1000, "向量编码与写入": (perf_counter()-split)*1000,
            }
            self.archive.save(document_id, path, len(content), parsed, timings)
        except Exception as exc:
            store.delete(where={"document_id": document_id})
            if backup:
                for i in range(0, len(backup["ids"]), 128):
                    store._collection.upsert(**{k: backup[k][i:i+128] for k in
                                                ("ids", "documents", "metadatas", "embeddings")})
            if isinstance(exc, WorkspaceError):
                raise
            raise WorkspaceError("索引写入失败，请检查磁盘空间和模型文件。") from exc
        return document_id, True

    @index_write
    def remove(self, document_id: str) -> list[LibraryEntry]:
        self.sparse = None
        self.store.delete(where={"document_id": document_id})
        self.archive.remove(document_id)
        return self.library()

    def ask(self, question: str, use_llm: bool, *, scope: str | None = None,
            history: tuple[tuple[str, str], ...] = (), k: int = 5,
            options: Options | None = None, template: Template | None = None,
            on_chunk=None, cancel=None) -> Answer:
        if not question.strip() or (not use_llm and not terms(question)):
            return Answer("请输入包含关键词的文本问题。", [])
        mode = template.mode if template else "augmented"
        if use_llm and mode == "free":
            start = last = perf_counter()
            sources = []
            trace = dict(options=dict(rewrite=False, multi=False, rerank=False, k=0),
                         preset="自由问答", question=question, scope="不检索资料库",
                         queries=[], dense=0, sparse=0, unique=0, ranks=[], steps=[])
        else:
            sources, trace, start, last = retrieve(self, question, scope, history, options or Options(k=k), use_llm)
        generated = use_llm
        if use_llm:
            name = template.name if template else "未使用模板"
            system = template.system(bool(sources)) if template else system_prompt(bool(sources))
            trace["prompt"] = dict(name=name, mode=mode, system=system)
            if cancel is not None and cancel.is_set():
                raise WorkspaceError("已停止生成")

            def receive(piece):
                if "ttft_ms" not in trace and piece.strip():
                    trace["ttft_ms"] = round((perf_counter() - generation_start) * 1000, 2)
                on_chunk(piece)

            generation_start = perf_counter()
            text = self._generate(question, sources, history, system,
                                  receive if on_chunk is not None else None, cancel)
            detail = f"{self.config.label} · {name} · {MODES[mode][0]}模式"
            if mode != "free":
                detail += " · 已附加资料片段" if sources else " · 无匹配片段"
        elif sources:
            text = self.excerpt(sources, set(terms(trace["queries"][0])))
            detail = "本地摘录"
        else:
            text = "资料库里没有找到足够相关的内容。可以用文档中的专有名称重问，或导入更多资料。"
            detail = "本地检索未命中"
        end = perf_counter()
        trace["steps"].append(dict(title="回答生成", detail=detail, ms=round((end-last)*1000, 2)))
        trace["ms"] = round((end-start)*1000, 2)
        return Answer(text, sources, generated, trace)

    @staticmethod
    def excerpt(sources, question_terms):
        excerpts = []
        for index, source in enumerate(sources[:2], 1):
            lines = re.split(r"\n+|(?<=[。！？])\s*|(?<=[.!?])\s+", source.text)
            lines = [line for line in lines if line.strip() and not line.startswith("#")] or lines
            relevant = max(lines, key=lambda line: sum(len(word) for word in question_terms.intersection(terms(line))))
            excerpt = relevant.strip().lstrip("# ")
            excerpts.append(f"[{index}] {excerpt[:260]}{'…' if len(excerpt) > 260 else ''}")
        return "从资料中找到以下相关片段。\n\n" + "\n\n".join(excerpts)

    def _generate(self, question: str, sources: list[Source], history, system: str, on_chunk=None, cancel=None) -> str:
        context = "\n\n".join(
            f"[{index}] {source.name} · {source.location}\n{source.text}"
            for index, source in enumerate(sources, 1)
        )
        previous = []
        for prompt, reply in history[-3:]:
            previous.extend([("human", prompt[:500]), ("ai", reply[:900])])
        prompt = question
        if sources:
            prompt += f"\n\n--- 附加参考资料 ---\n{context}"
        return self.config.invoke([("system", system), *previous, ("human", prompt)],
                                  on_chunk=on_chunk, cancel=cancel)


def read_pages(content: bytes, suffix: str) -> list[tuple[int, str]]:
    pages = {}
    for block in parse(content, suffix).blocks:
        pages.setdefault(block.page, []).append(block.text)
    return [(page, "\n".join(lines)) for page, lines in pages.items()]
