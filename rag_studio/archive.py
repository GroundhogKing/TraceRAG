"""Per-index parse reports and image previews. No credentials or model clients are serialized."""
from contextlib import contextmanager, closing
from dataclasses import asdict, dataclass
from uuid import uuid4
from datetime import datetime
from hashlib import sha256
import json
from pathlib import Path
import sqlite3

from .llm import WorkspaceError


@dataclass(frozen=True)
class KnowledgeBase:
    id: str
    name: str
    documents: tuple[str, ...]

    @property
    def title(self):
        return f"知识库 · {self.name}（{len(self.documents)} 份）"


class Archive:
    def __init__(self, folder):
        self.path = folder / "parsing.sqlite3"

    @contextmanager
    def connection(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                PRAGMA foreign_keys=ON;
                CREATE TABLE IF NOT EXISTS knowledge_bases(
                    id TEXT PRIMARY KEY, name TEXT NOT NULL UNIQUE COLLATE NOCASE);
                CREATE TABLE IF NOT EXISTS memberships(
                    base TEXT REFERENCES knowledge_bases(id) ON DELETE CASCADE,
                    doc TEXT NOT NULL, PRIMARY KEY(base, doc));
                CREATE TABLE IF NOT EXISTS reports(id TEXT PRIMARY KEY, data TEXT);
                CREATE TABLE IF NOT EXISTS assets(
                    doc TEXT REFERENCES reports(id) ON DELETE CASCADE,
                    number INTEGER, preview BLOB, PRIMARY KEY(doc,number));
            """)
            yield db

    def bases(self):
        with self.connection() as db:
            members = {}
            for key, doc in db.execute("SELECT base, doc FROM memberships ORDER BY base, doc"):
                members.setdefault(key, []).append(doc)
            return {key: KnowledgeBase(key, name, tuple(members.get(key, ())))
                    for key, name in db.execute("SELECT id, name FROM knowledge_bases ORDER BY name COLLATE NOCASE")}

    def save_base(self, name, documents, key=None):
        name = name.strip()
        if not name:
            raise WorkspaceError("请输入知识库名称。")
        with self.connection() as db:
            if db.execute("SELECT 1 FROM knowledge_bases WHERE name=? AND id<>?", (name, key or "")).fetchone():
                raise WorkspaceError("知识库名称已存在，请换一个名称。")
            if key is None:
                key = "kb:" + uuid4().hex
                db.execute("INSERT INTO knowledge_bases VALUES(?, ?)", (key, name))
            elif not db.execute("UPDATE knowledge_bases SET name=? WHERE id=?", (name, key)).rowcount:
                raise WorkspaceError("知识库已删除，请重新选择。")
            db.execute("DELETE FROM memberships WHERE base=?", (key,))
            db.executemany("INSERT INTO memberships VALUES(?, ?)", ((key, doc) for doc in set(documents)))
        return key

    def delete_base(self, key):
        with self.connection() as db:
            db.execute("DELETE FROM knowledge_bases WHERE id=?", (key,))

    def add_members(self, key, documents):
        with self.connection() as db:
            return db.executemany("INSERT OR IGNORE INTO memberships VALUES(?, ?)",
                                  ((key, doc) for doc in documents)).rowcount

    def remove_member(self, key, doc):
        with self.connection() as db:
            db.execute("DELETE FROM memberships WHERE base=? AND doc=?", (key, doc))

    def save(self, doc, path, size, parsed, timings):
        info = dict(path=str(path.resolve()), size=size, pages=parsed.pages, tables=parsed.tables,
                    chars=parsed.chars, images=len(parsed.assets), warnings=parsed.warnings,
                    blocks=[asdict(b) for b in parsed.blocks], created=datetime.now().strftime("%Y-%m-%d %H:%M"),
                    vision=parsed.vision.label if parsed.vision else "", timings=timings)
        with self.connection() as db:
            db.execute("DELETE FROM reports WHERE id=?", (doc,))
            db.execute("INSERT INTO reports VALUES(?,?)", (doc, json.dumps(info, ensure_ascii=False)))
            db.executemany("INSERT INTO assets VALUES(?,?,?)",
                           ((doc, i, asset) for i, asset in enumerate(parsed.assets, 1)))

    def get(self, doc):
        with self.connection() as db:
            row = db.execute("SELECT data FROM reports WHERE id=?", (doc,)).fetchone()
            return json.loads(row[0]) if row else None

    def asset(self, doc, index):
        with self.connection() as db:
            row = db.execute("SELECT preview FROM assets WHERE doc=? AND number=?", (doc, index)).fetchone()
            return row[0] if row else None

    def remove(self, doc):
        with self.connection() as db:
            db.execute("DELETE FROM memberships WHERE doc=?", (doc,))
            db.execute("DELETE FROM reports WHERE id=?", (doc,))

    def original(self, doc):
        info = self.get(doc)
        if not info:
            raise WorkspaceError("旧索引没有记录原文件路径，请重新选择原文件。")
        path = Path(info["path"])
        if not path.is_file() or path.stat().st_size != info["size"] or sha256(path.read_bytes()).hexdigest() != doc:
            raise WorkspaceError("原文件已移动或更改，请重新导入。原索引仍可使用。")
        return path

