"""One SQLite file per workspace. Dataset imports commit all rows together."""
import json
import re
import sqlite3
from contextlib import closing
from uuid import uuid4

QUESTION = ("id", "question", "category")
LEGACY_QUESTION = ("id", "question", "reference_answer", "category", "difficulty", "tags")
EVIDENCE = ("document_id", "document", "page", "position", "chunk", "text", "relevance")
CATEGORIES = ("语义理解", "关键词匹配")


def legacy_category(value):
    return "关键词匹配" if value in ("关键词匹配", "精确匹配", "关键词", "精确关键词") else "语义理解"


SCHEMA = """
CREATE TABLE IF NOT EXISTS tuning_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT, dataset TEXT NOT NULL, objective TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, result TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS experiments (
    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, dataset_name TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, status TEXT NOT NULL, config TEXT NOT NULL,
    total INTEGER NOT NULL, details TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS experiment_results (
    experiment INTEGER REFERENCES experiments ON DELETE CASCADE,
    qid TEXT NOT NULL, strategy TEXT NOT NULL, result TEXT NOT NULL,
    PRIMARY KEY(experiment, qid, strategy));
CREATE TABLE IF NOT EXISTS datasets (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE);
CREATE TABLE IF NOT EXISTS benchmark_sets (
    dataset INTEGER PRIMARY KEY REFERENCES datasets ON DELETE CASCADE,
    signature TEXT NOT NULL UNIQUE, metadata TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS proposals (
    dataset INTEGER REFERENCES datasets ON DELETE CASCADE,
    qid TEXT NOT NULL, generated INTEGER NOT NULL, model TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY(dataset,qid));
CREATE TABLE IF NOT EXISTS questions (
    dataset INTEGER REFERENCES datasets ON DELETE CASCADE,
    id TEXT NOT NULL, question TEXT NOT NULL, category TEXT NOT NULL, PRIMARY KEY(dataset,id));
CREATE TABLE IF NOT EXISTS evidence (
    dataset INTEGER, qid TEXT, document_id TEXT, document TEXT, page INTEGER,
    position TEXT, chunk INTEGER, text TEXT, relevance INTEGER CHECK(relevance BETWEEN 1 AND 3),
    FOREIGN KEY(dataset,qid) REFERENCES questions ON DELETE CASCADE,
    PRIMARY KEY(dataset,qid,document_id,chunk));
"""


def field(value, label, required=False, limit=32767):
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValueError(f"{label}应为{'非空' if required else ''}文本")
    if len(value) > limit or re.search(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ud800-\udfff\ufffe\uffff]", value):
        raise ValueError(f"{label}超过 {limit} 字或含无效字符")
    return value


def validate(q):
    if not isinstance(q, dict) or set(q) - set(QUESTION) - {"evidence"}:
        raise ValueError("问题格式或字段无效")
    row = {key: field(q.get(key, ""), key, key in ("id", "question")) for key in QUESTION}
    row["category"] = row["category"] or CATEGORIES[0]
    field(row["question"], "问题", True, 1500)
    if row["category"] not in CATEGORIES:
        raise ValueError("类型应为语义理解或关键词匹配")
    row["evidence"] = []
    seen = set()
    if not isinstance(q.get("evidence", []), list):
        raise ValueError("证据应为列表")
    for e in q.get("evidence", []):
        if not isinstance(e, dict) or set(e) - set(EVIDENCE):
            raise ValueError("证据字段无效")
        item = {"page": 0, "position": "", "relevance": 3, **e}
        for key in ("document_id", "document", "position", "text"):
            field(item.get(key), key, key != "position")
        if not re.fullmatch("[0-9a-f]{64}", item["document_id"]):
            raise ValueError("文档指纹应为 SHA-256")
        for key, low, high in (("page", 0, 10**9), ("chunk", 1, 10**9), ("relevance", 1, 3)):
            if type(item.get(key)) is not int or not low <= item[key] <= high:
                raise ValueError(f"{key} 应为 {low} 至 {high} 的整数")
        identity = item["document_id"], item["chunk"]
        if identity in seen:
            raise ValueError("同一问题不能重复标注同一片段")
        seen.add(identity)
        row["evidence"].append(item)
    return row


def annotation(source, relevance):
    return dict(document_id=source.document_id, document=source.name, page=source.page,
                position=source.position, chunk=source.chunk, text=source.text, relevance=relevance)


class DatasetStore:
    def __init__(self, path):
        self.path = path
        with closing(self.connect()) as db:
            db.executescript(SCHEMA)
            if "reference_answer" in {r["name"] for r in db.execute("PRAGMA table_info(questions)")}:
                if db.execute("SELECT 1 FROM questions LIMIT 1").fetchone():
                    with closing(sqlite3.connect(f"{self.path}.v1-{uuid4().hex}.bak")) as backup:
                        db.backup(backup)
                with db:
                    db.create_function("legacy_category", 1, legacy_category)
                    db.execute("UPDATE questions SET category=legacy_category(category)")
                    for column in ("reference_answer", "difficulty", "tags"):
                        db.execute(f"ALTER TABLE questions DROP COLUMN {column}")

    def connect(self):
        db = sqlite3.connect(self.path)
        db.execute("PRAGMA foreign_keys=ON")
        db.row_factory = sqlite3.Row
        return db

    def datasets(self):
        with closing(self.connect()) as db:
            return db.execute("""SELECT d.id,d.name,count(q.id) AS total,
                (SELECT count(*) FROM proposals p WHERE p.dataset=d.id) AS pending FROM datasets d
                LEFT JOIN questions q ON d.id=q.dataset GROUP BY d.id ORDER BY d.id DESC""").fetchall()

    def benchmark(self, key):
        with closing(self.connect()) as db:
            row = db.execute("SELECT metadata FROM benchmark_sets WHERE dataset=?", (key,)).fetchone()
            return json.loads(row[0]) if row else None

    @staticmethod
    def _editable(db, key):
        if db.execute("SELECT 1 FROM benchmark_sets WHERE dataset=?", (key,)).fetchone():
            raise ValueError("内置数据集只读")

    def create(self, name, questions=(), *, imported=False, benchmark=None, previous=None):
        name = field(name, "数据集名称", True, 100).strip()
        with closing(self.connect()) as db, db:
            if benchmark:
                db.execute("BEGIN IMMEDIATE")
                signature = benchmark["signature"]
                existing = db.execute("SELECT dataset FROM benchmark_sets WHERE signature=?", (signature,)).fetchone()
                if existing:
                    return existing[0]
                if previous:
                    old = db.execute("SELECT dataset FROM benchmark_sets WHERE signature=?", (previous,)).fetchone()
                    if old:
                        db.execute("UPDATE benchmark_sets SET signature=?,metadata=? WHERE dataset=?",
                                   (signature, json.dumps(benchmark), old[0]))
                        return old[0]
            if imported or benchmark:
                base, i = name[:88], 2
                while db.execute("SELECT 1 FROM datasets WHERE name=?", (name,)).fetchone():
                    name = f"{base} ({i})"
                    i += 1
            key = db.execute("INSERT INTO datasets(name) VALUES(?)", (name,)).lastrowid
            if benchmark:
                db.execute("INSERT INTO benchmark_sets VALUES(?,?,?)", (key, signature, json.dumps(benchmark)))
            seen = set()
            for n, q in enumerate(questions, 1):
                try:
                    row = validate(q)
                    if row["id"] in seen:
                        raise ValueError("问题 ID 重复")
                    seen.add(row["id"])
                    self._insert(db, key, row)
                except ValueError as exc:
                    raise ValueError(f"第 {n} 题 · {exc}") from exc
            return key

    def rename(self, key, name):
        with closing(self.connect()) as db, db:
            self._editable(db, key)
            db.execute("UPDATE datasets SET name=? WHERE id=?", (field(name, "数据集名称", True, 100).strip(), key))

    def delete(self, key, qid=None):
        with closing(self.connect()) as db, db:
            if qid is None:
                db.execute("DELETE FROM datasets WHERE id=?", (key,))
            else:
                self._editable(db, key)
                self._discard(db, key, qid)
                db.execute("DELETE FROM questions WHERE dataset=? AND id=?", (key, qid))

    @staticmethod
    def _insert(db, key, q):
        db.execute("INSERT INTO questions(dataset,id,question,category) VALUES(?,?,?,?)", (key, *(q[k] for k in QUESTION)))
        db.executemany("INSERT INTO evidence VALUES(?,?,?,?,?,?,?,?,?)",
                       ((key, q["id"], *(e[k] for k in EVIDENCE)) for e in q["evidence"]))

    def pending(self, key):
        with closing(self.connect()) as db:
            return [dict(record=json.loads(p), generated=bool(g), model=m)
                    for p, g, m in db.execute("SELECT payload,generated,model FROM proposals "
                                              "WHERE dataset=? ORDER BY rowid", (key,))]

    def propose(self, key, rows, model, generated, name=""):
        rows = [validate(q) for q in rows]
        if not rows:
            return key
        with closing(self.connect()) as db, db:
            self._editable(db, key)
            if key is None:
                key = db.execute("INSERT INTO datasets(name) VALUES(?)",
                                 (field(name, "数据集名称", True, 100).strip(),)).lastrowid
            db.executemany("INSERT INTO proposals VALUES(?,?,?,?,?)",
                           ((key, q["id"], generated, model, json.dumps(q, ensure_ascii=False)) for q in rows))
            return key

    @staticmethod
    def _discard(db, key, qid):
        db.execute("DELETE FROM proposals WHERE dataset=? AND qid=?", (key, qid))

    def discard(self, key, qid):
        with closing(self.connect()) as db, db:
            self._discard(db, key, qid)

    def save(self, key, q, *, review=False):
        row = validate({"id": uuid4().hex, **q})
        with closing(self.connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            self._editable(db, key)
            if review:
                pending = db.execute("SELECT generated,payload FROM proposals WHERE dataset=? AND qid=?",
                                     (key, row["id"])).fetchone()
                current = db.execute("SELECT question,category FROM questions WHERE dataset=? AND id=?",
                                     (key, row["id"])).fetchone()
                if not pending or bool(current) == bool(pending["generated"]):
                    raise ValueError("待审核记录已变更，请刷新后重试。")
                old = json.loads(pending["payload"])
                if current and (tuple(current) != (old["question"], old["category"]) or
                                db.execute("SELECT 1 FROM evidence WHERE dataset=? AND qid=?",
                                           (key, row["id"])).fetchone()):
                    raise ValueError("原题或证据已变更，请重新标注。")
                if not row["evidence"]:
                    raise ValueError("请至少保留一条证据，或退回本条建议。")
            self._discard(db, key, row["id"])
            db.execute("DELETE FROM questions WHERE dataset=? AND id=?", (key, row["id"]))
            self._insert(db, key, row)
        return row["id"]

    def snapshot(self, key):
        with closing(self.connect()) as db, db:
            db.execute("BEGIN")
            name = db.execute("SELECT name FROM datasets WHERE id=?", (key,)).fetchone()
            if not name:
                raise ValueError("数据集不存在")
            questions = {}
            for row in db.execute("SELECT * FROM questions WHERE dataset=? ORDER BY rowid", (key,)):
                questions[row["id"]] = {**{k: row[k] for k in QUESTION}, "evidence": []}
            for row in db.execute("SELECT * FROM evidence WHERE dataset=? ORDER BY rowid", (key,)):
                questions[row["qid"]]["evidence"].append({k: row[k] for k in EVIDENCE})
            return {"version": 2, "name": name[0], "questions": list(questions.values())}
