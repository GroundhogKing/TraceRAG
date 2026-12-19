"""Read a Bench Lite archive as data only. Never unpack paths or run supplied code."""
from dataclasses import dataclass
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from zipfile import BadZipFile, ZipFile
from zlib import error as CompressionError

from ..engine import ROOT, Workspace, CHUNK_SIZE, CHUNK_OVERLAP
from ..llm import WorkspaceError
from ..models import EMBEDDING_MODEL, RERANKER_MODEL
from .storage import CATEGORIES, annotation, field, validate

BUNDLED = ROOT / "benchmarks" / "TraceRAG-Bench-Lite-v2.1.zip"
LEGACY = BUNDLED.with_name("TraceRAG-Bench-Lite-v1.0.zip")
DOCUMENT_COUNTS = {"1.0": 20, "1.0-semantic": 20, "2.0": 40, "2.1": 40}
SETTINGS = dict(chunk_size=CHUNK_SIZE, overlap=CHUNK_OVERLAP, embedding=EMBEDDING_MODEL,
                reranker=RERANKER_MODEL, parser="markdown-v1")
LEGACY_SETTINGS = dict(SETTINGS, embedding="bge-small-zh-v1.5")


def digest(data):
    return sha256(json.dumps(data, ensure_ascii=False, sort_keys=True).encode()).hexdigest()


def check(ok, message):
    if not ok:
        raise ValueError(message)


@dataclass
class Package:
    raw: bytes
    docs: dict
    texts: dict
    questions: dict
    subsets: dict
    labels: dict | None
    version: str = "1.0"

    @property
    def sizes(self):
        n = len(self.docs)
        return {f"quick_{n}": f"快速 {n}", f"standard_{5*n}": f"标准 {5*n}", f"full_{10*n}": f"完整 {10*n}"}

    def select(self, size, domain="", category=""):
        return [uid for uid in self.subsets[size]
                if (not domain or self.docs[uid[:3]]["domain"] == domain
                    or self.docs[uid[:3]]["domain"].startswith(domain + " / "))
                and (not category or self.questions[uid]["category"] == category)]

    @property
    def corpus(self):
        return self.corpus_id(SETTINGS)

    def corpus_id(self, settings):
        return digest([settings, [(k, d["sha256"], d["file"]) for k, d in sorted(self.docs.items())]])

    def align(self, chunks):
        rows = {}
        for uid, q in self.questions.items():
            refs = []
            for i, anchor in enumerate(q["evidence"]):
                doc = anchor["document"]
                matches = [c for c in chunks[doc] if anchor["quote"] in c.text]
                if self.labels is not None:
                    n = self.labels[uid][i][1]
                    matches = [c for c in matches if c.chunk == n]
                check(len(matches) == 1, f"{uid} 第 {i+1} 条证据与本地片段不符或匹配多处，请核对 labels.json。")
                refs.append(annotation(matches[0], anchor["relevance"]))
            rows[uid] = validate(dict(id=uid, question=q["question"], category=q["category"], evidence=refs))
        return rows


def read_package(path):
    try:
        with Path(path).open("rb") as stream:
            raw = stream.read(20 * 1024**2 + 1)
        check(len(raw) <= 20 * 1024**2, "数据包超过 20 MB")
        with ZipFile(BytesIO(raw)) as archive:
            files = archive.infolist()
            check(len(files) <= 500 and sum(f.file_size for f in files) <= 80 * 1024**2,
                  "解压体积超过 80 MB 或文件数量超过 500")
            names = archive.namelist()
            check(len(set(names)) == len(names) and all(not n.startswith("/") and ".." not in n.split("/")
                  and "\\" not in n and ":" not in n for n in names), "压缩包路径重复或无效")
            roots = [n.removesuffix("manifest.json") for n in names if n.split("/")[-1] == "manifest.json"]
            check(len(roots) == 1, "请提供包含唯一 manifest.json 的完整 ZIP 数据包")
            root = roots[0]

            def load(name):
                return json.loads(archive.read(root + name).decode("utf-8-sig"))

            manifest, data = load("manifest.json"), load("questions.json")
            version = manifest["version"]
            check(version == data["version"] and version in DOCUMENT_COUNTS, "数据包版本不支持或不一致")
            count = DOCUMENT_COUNTS[version]
            docs, texts, hashes = {}, {}, set()
            for d in manifest["documents"]:
                key, name = d["id"], d["file"]
                check(re.fullmatch(r"D[0-9]{2}", key) and 1 <= int(key[1:]) <= count and key not in docs,
                      "文档编号无效或重复")
                check(re.fullmatch(r'documents/' + key + r'-[^/<>:"|?*\\\x00-\x1f]{1,120}\.md', name),
                      f"{key} 正文路径无效")
                for k in ("domain", "title", "source_url", "author", "license", "license_url"):
                    field(d[k], key + " " + k, True, 64 if k == "domain" else 2048)
                for k in ("source_snapshot_url", "changes"):
                    field(d.get(k, ""), key + " " + k, limit=4096)
                content = archive.read(root + name)
                check(sha256(content).hexdigest() == d["sha256"] and d["sha256"] not in hashes,
                      f"{key} SHA-256 不符或文档重复")
                hashes.add(d["sha256"])
                text = content.decode("utf-8")
                check(text.strip() and not text.startswith("\ufeff") and "\r" not in text, f"{key} 正文或换行无效")
                docs[key], texts[key] = d, text
            check(len(docs) == count, f"需要 {count} 篇文档")
            labels = load("labels.json") if root + "labels.json" in names else None
            check(root + "labels.json" not in names or isinstance(labels, dict),
                  "labels.json 应为题号到片段标注的映射")
            package = Package(raw, docs, texts, {}, load("subsets.json"), labels, version)
            validate_questions(package, data["questions"])
            return package
    except (BadZipFile, CompressionError, RuntimeError, KeyError, TypeError, IndexError,
            RecursionError, AttributeError, EOFError) as exc:
        raise ValueError(f"数据包损坏或字段缺失，请核对任务书。{exc}") from exc


def validate_questions(pkg, questions):
    seen = set()
    for q in questions:
        uid = q["id"]
        doc = uid[:3]
        check(re.fullmatch(r"D\d\d-[SK]0[1-5]", uid) and uid not in pkg.questions
              and doc in pkg.docs and doc == q["primary_document"], f"题号或主文档无效 {uid}")
        check(q["category"] == CATEGORIES[int(uid[4] == "K")], f"{uid} 类型不符")
        text = field(q["question"], uid, True, 1500).strip().casefold()
        check(text not in seen, f"{uid} 问题重复")
        seen.add(text)
        refs = q["evidence"]
        check(isinstance(refs, list) and refs, f"{uid} 缺少证据")
        if pkg.labels is not None:
            check(isinstance(pkg.labels[uid], list) and len(pkg.labels[uid]) == len(refs), f"{uid} 标注数量不符")
        for i, e in enumerate(refs):
            key, grade, quote = e["document"], e["relevance"], e["quote"]
            check(key in pkg.docs and type(grade) is int and grade in (1, 2, 3)
                  and quote.strip() and pkg.texts[key].count(quote) == 1, f"{uid} 原文摘录不唯一或等级无效")
            if pkg.labels is not None:
                source, number, score = pkg.labels[uid][i]
                check(key == source and type(number) is int and number > 0 and type(score) is int
                      and grade == score, f"{uid} 片段标注与原文证据不一致")
        check(any(e["document"] == doc for e in refs) and max(e["relevance"] for e in refs) >= 2,
              f"{uid} 缺少主文档证据或有效等级")
        pkg.questions[uid] = q
    total = len(pkg.docs) * 10
    check(len(pkg.questions) == total and (pkg.labels is None or set(pkg.labels) == set(pkg.questions)),
          f"需要 {total} 题及对应标注")
    quick, standard, full = pkg.sizes
    expected = {quick: set(), standard: set(), full: set(pkg.questions)}
    for doc in pkg.docs:
        letter = "S" if int(doc[1:]) % 2 else "K"
        expected[quick].add(f"{doc}-{letter}01")
        expected[standard].update(f"{doc}-{code}" for code in ("S01", "S02", "K01", "K02", letter+"03"))
    for size, ids in expected.items():
        chosen = pkg.subsets[size]
        check(isinstance(chosen, list) and len(chosen) == len(ids) and set(chosen) == ids, f"{size} 子集不符")


def cache(store):
    return store.path.parent / "benchmark_chroma"


def isolated(store, config, corpus):
    if not re.fullmatch("[0-9a-f]{64}", corpus):
        raise WorkspaceError("基准索引标识无效")
    return Workspace(config, cache(store) / corpus)


def catalog(workspace):
    return {d.document_id: d.chunks for d in workspace.library()}


def experiment_workspace(store, config, meta):
    if meta["settings"] not in (SETTINGS, LEGACY_SETTINGS):
        raise WorkspaceError("基准索引配置已变化，请重新加载内置数据集。")
    workspace = isolated(store, config, meta["corpus"])
    if catalog(workspace) != meta["catalog"]:
        raise WorkspaceError("基准索引已变化或缺失，请从内置数据集重新加载后再试。")
    if meta["settings"] == LEGACY_SETTINGS:
        # The dataset keeps its original directory. Snapshot the actual encoder only
        # after Workspace has successfully built the new collection in that directory.
        meta = dict(meta, settings=SETTINGS)
        meta.pop("signature")
        meta["signature"] = digest(meta)
    return workspace, meta


def install(store, config, pkg, size, domain, category, stop, progress):
    ids = pkg.select(size, domain, category)
    check(ids, "当前筛选没有题目")
    old_id = pkg.corpus_id(LEGACY_SETTINGS)
    corpus = old_id if (cache(store) / old_id / "chroma.sqlite3").is_file() else pkg.corpus
    workspace = isolated(store, config, corpus)
    existing = catalog(workspace)
    chunks = {}
    with TemporaryDirectory() as tmp:
        for i, (key, doc) in enumerate(sorted(pkg.docs.items())):
            if stop.is_set():
                return None
            fingerprint = doc["sha256"]
            progress(i, len(pkg.docs), ("核对" if fingerprint in existing else "索引") + " · " + key)
            if fingerprint not in existing:
                path = Path(tmp) / Path(doc["file"]).name
                path.write_bytes(pkg.texts[key].encode())
                def on_progress(text):
                    if stop.is_set():
                        raise WorkspaceError("已取消加载")
                    progress(i, len(pkg.docs), f"{key} · {text}")
                workspace.progress = on_progress
                report = workspace.import_files([path])
                if stop.is_set():
                    return None
                check(not report.errors, "、".join(report.errors))
            chunks[key] = workspace.chunks(fingerprint)
            check(chunks[key], f"{key} 未生成有效片段")
    counts = catalog(workspace)
    check(set(counts) == {d["sha256"] for d in pkg.docs.values()}, "基准索引包含额外文档，已停止加载")
    progress(len(pkg.docs), len(pkg.docs), f"核验 {len(pkg.questions)} 道题的证据")
    aligned = pkg.align(chunks)
    rows = [aligned[uid] for uid in ids]
    meta = dict(version=pkg.version, corpus=corpus, catalog=counts, settings=SETTINGS,
                size=size, domain=domain, category=category, questions_sha256=digest(rows),
                sources=pkg.docs)
    previous = digest(dict(meta, settings=LEGACY_SETTINGS)) if corpus == old_id else None
    meta["signature"] = digest(meta)
    if stop.is_set():
        return None
    base = cache(store)
    with TemporaryDirectory(dir=base) as tmp:
        archive = Path(tmp) / "latest.zip"
        archive.write_bytes(pkg.raw)
        archive.replace(base / "latest.zip")
    name = " · ".join(filter(None, (pkg.sizes[size], domain.split(" / ")[-1][:48], category, "Bench Lite v" + pkg.version)))
    return store.create(name, rows, benchmark=meta, previous=previous)
