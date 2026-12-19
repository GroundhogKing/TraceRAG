from __future__ import annotations

import json
import sqlite3
from dataclasses import asdict, dataclass, replace
from hashlib import sha256
from pathlib import Path

from .engine import Answer, Source
from .retrieval import Options
from .llm import AppConfig, PROVIDERS, WorkspaceError


@dataclass(frozen=True)
class Turn:
    question: str
    answer: Answer
    mode: str
    scope: str | None
    created: str


class History:
    def __init__(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path)
        self.db.row_factory = sqlite3.Row
        self.db.executescript("""
            PRAGMA foreign_keys=ON;
            CREATE TABLE IF NOT EXISTS chats(
                id INTEGER PRIMARY KEY, title TEXT NOT NULL, pinned INTEGER DEFAULT 0);
            CREATE TABLE IF NOT EXISTS turns(
                id INTEGER PRIMARY KEY, chat INTEGER REFERENCES chats(id) ON DELETE CASCADE,
                question TEXT, reply TEXT, refs TEXT, generated INTEGER, mode TEXT, scope TEXT,
                created TEXT DEFAULT (datetime('now','localtime')));
            CREATE INDEX IF NOT EXISTS by_chat ON turns(chat,id);
        """)

        if "trace" not in {r[1] for r in self.db.execute("PRAGMA table_info(turns)")}:
            self.db.execute("ALTER TABLE turns ADD COLUMN trace TEXT")
        self.db.execute("CREATE TABLE IF NOT EXISTS preferences(id INTEGER PRIMARY KEY, config TEXT)")

    def save_mode(self, cfg, enabled):
        # Persist only a profile reference. Never store a key or a custom URL in history.
        selection = {"provider": cfg.provider, "model": cfg.model, "enabled": enabled, "streaming": cfg.streaming,
                     "endpoint": sha256(cfg.url.encode()).hexdigest()}
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO preferences VALUES(2,?)", (json.dumps(selection),))

    def restore_mode(self, default):
        row = self.db.execute("SELECT config FROM preferences WHERE id=2").fetchone()
        if not row:
            return default, False, ""
        selection = json.loads(row[0])
        provider = selection["provider"]
        if provider not in PROVIDERS:
            return default, False, "服务商不可用，请重新配置模型"
        cfg = default if provider == default.provider else AppConfig.load(provider)
        if selection["endpoint"] != sha256(cfg.url.encode()).hexdigest():
            return cfg, False, "接口地址已变化，请在模型设置中重新启用" if selection["enabled"] else ""
        cfg = replace(cfg, model=selection["model"], streaming=selection.get("streaming", True))
        if not selection["enabled"]:
            return cfg, False, ""
        try:
            cfg.validate()
        except WorkspaceError:
            return cfg, False, "模型配置不完整，请在模型设置中重新启用"
        return cfg, True, ""

    def options(self):
        row = self.db.execute("SELECT config FROM preferences WHERE id=1").fetchone()
        return Options(**json.loads(row[0])) if row else Options()

    def save_options(self, options):
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO preferences VALUES(1,?)", (json.dumps(asdict(options)),))

    def append(self, chat, question, answer, mode, scope):
        refs = json.dumps([asdict(s) for s in answer.sources], ensure_ascii=False)
        with self.db:
            if chat is None:
                title = " ".join(question.split())[:48]
                chat = self.db.execute("INSERT INTO chats(title) VALUES(?)", (title,)).lastrowid
            self.db.execute("""INSERT INTO turns(chat,question,reply,refs,generated,mode,scope,trace)
                               VALUES(?,?,?,?,?,?,?,?)""",
                            (chat, question, answer.text, refs, answer.generated, mode, scope, json.dumps(answer.trace, ensure_ascii=False)))
        return chat

    def search(self, query=""):
        return self.db.execute("""
            SELECT c.*, max(t.id) AS latest, max(t.created) AS updated, count(*) AS total
            FROM chats c JOIN turns t ON t.chat=c.id GROUP BY c.id
            HAVING instr(lower(title),lower(?)) OR max(instr(lower(question),lower(?)))
                OR max(instr(lower(reply),lower(?)))
            ORDER BY pinned DESC, latest DESC
        """, (query,) * 3).fetchall()

    def turns(self, chat):
        rows = self.db.execute("SELECT * FROM turns WHERE chat=? ORDER BY id", (chat,))
        return [Turn(r["question"], Answer(r["reply"], [Source(**s) for s in json.loads(r["refs"])],
                                            bool(r["generated"]), json.loads(r["trace"] or "null")), r["mode"], r["scope"], r["created"])
                for r in rows]

    def edit(self, chat, title, pinned):
        with self.db:
            self.db.execute("UPDATE chats SET title=?,pinned=? WHERE id=?", (title, pinned, chat))

    def delete(self, chat):
        with self.db:
            self.db.execute("DELETE FROM chats WHERE id=?", (chat,))

    def markdown(self, chat):
        title = self.db.execute("SELECT title FROM chats WHERE id=?", (chat,)).fetchone()[0]
        blocks = [f"# {title}"]
        for t in self.turns(chat):
            blocks.extend([f"## {t.question}", f"{t.created} · {t.mode}", t.answer.text])
            for i, s in enumerate(t.answer.sources, 1):
                blocks.append(f"**[{i}] {s.name} · {s.location}**\n\n> " + s.text.replace("\n", "\n> "))
        return "\n\n".join(blocks) + "\n"
