"""Per-workspace MCP credential and bounded, content-free tool history."""
from contextlib import closing, contextmanager
import json
import secrets
import sqlite3

from .llm import WorkspaceError

MAX_CALLS = 500


class McpStorage:
    def __init__(self, folder):
        self.path = folder / "mcp.sqlite3"

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=1)) as db, db:
            db.row_factory = sqlite3.Row
            db.executescript("""
                CREATE TABLE IF NOT EXISTS credential(id INTEGER PRIMARY KEY, protected BLOB NOT NULL);
                CREATE TABLE IF NOT EXISTS calls(
                    id INTEGER PRIMARY KEY, created TEXT DEFAULT CURRENT_TIMESTAMP,
                    client TEXT, tool TEXT, base TEXT, status TEXT, elapsed INTEGER,
                    total INTEGER, refs TEXT, protocol TEXT NOT NULL DEFAULT 'MCP');
            """)
            if not any(row["name"] == "protocol" for row in db.execute("PRAGMA table_info(calls)")):
                db.execute("BEGIN IMMEDIATE")
                if not any(row["name"] == "protocol" for row in db.execute("PRAGMA table_info(calls)")):
                    db.execute("ALTER TABLE calls ADD COLUMN protocol TEXT NOT NULL DEFAULT 'MCP'")
                db.commit()
            yield db

    def token(self, *, rotate=False):
        # Commit before handing the new credential to the HTTP listener.
        try:
            import pywintypes
            import win32crypt
            with self.connect() as db:
                db.execute("BEGIN IMMEDIATE")
                row = db.execute("SELECT protected FROM credential WHERE id=1").fetchone()
                if row and not rotate:
                    raw = win32crypt.CryptUnprotectData(row[0], None, None, None, 1)[1]
                    return raw.decode("ascii")
                token = secrets.token_urlsafe(32)
                protected = win32crypt.CryptProtectData(token.encode(), "TraceRAG MCP", None, None, None, 1)
                db.execute("INSERT OR REPLACE INTO credential VALUES(1,?)", (protected,))
                return token
        except ImportError:
            raise WorkspaceError("请在 Windows 项目环境安装 pywin32。") from None
        except (OSError, sqlite3.Error, pywintypes.error):
            raise WorkspaceError("无法读写访问令牌。请检查当前 Windows 账户和数据目录，或重新生成令牌。") from None

    def record(self, client, tool, base, status, elapsed, total, refs, protocol="MCP"):
        with self.connect() as db:
            db.execute("""INSERT INTO calls(client, tool, base, status, elapsed, total, refs, protocol)
                          VALUES(?,?,?,?,?,?,?,?)""", (client, tool, base, status, elapsed, total, json.dumps(refs), protocol))
            db.execute("DELETE FROM calls WHERE id <= last_insert_rowid() - ?", (MAX_CALLS,))

    def recent(self):
        with self.connect() as db:
            return db.execute("""SELECT *, datetime(created, 'localtime') AS local_time
                                 FROM calls ORDER BY id DESC""").fetchall()

    def clear(self):
        with self.connect() as db:
            db.execute("DELETE FROM calls")
