"""SQLite storage: conversations, messages, memories, document chunks."""
import json
import sqlite3
import threading
import time
import uuid

from .config import DATA_DIR

DB_PATH = DATA_DIR / "companion.db"
_lock = threading.RLock()
_db = sqlite3.connect(DB_PATH, check_same_thread=False)
_db.row_factory = sqlite3.Row
_db.executescript(
    """
    PRAGMA journal_mode=WAL;
    PRAGMA foreign_keys=ON;
    PRAGMA secure_delete=ON;
    CREATE TABLE IF NOT EXISTS conversations(
        id TEXT PRIMARY KEY,
        persona_id TEXT NOT NULL,
        title TEXT NOT NULL DEFAULT 'New chat',
        created_at REAL NOT NULL,
        updated_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS messages(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        role TEXT NOT NULL,
        content TEXT NOT NULL,
        meta TEXT,
        created_at REAL NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_messages_conv ON messages(conversation_id, id);
    CREATE TABLE IF NOT EXISTS memories(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        text TEXT NOT NULL,
        created_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS documents(
        path TEXT PRIMARY KEY,
        mtime REAL NOT NULL,
        size INTEGER NOT NULL,
        chunks INTEGER NOT NULL,
        indexed_at REAL NOT NULL
    );
    CREATE TABLE IF NOT EXISTS chunks(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        doc_path TEXT NOT NULL,
        idx INTEGER NOT NULL,
        text TEXT NOT NULL,
        embedding BLOB NOT NULL
    );
    CREATE INDEX IF NOT EXISTS idx_chunks_doc ON chunks(doc_path);
    """
)


def query(sql: str, params=()) -> list[dict]:
    with _lock:
        return [dict(r) for r in _db.execute(sql, params).fetchall()]


def execute(sql: str, params=()) -> int:
    with _lock:
        cur = _db.execute(sql, params)
        _db.commit()
        return cur.lastrowid


def executemany(sql: str, rows) -> None:
    with _lock:
        _db.executemany(sql, rows)
        _db.commit()


# ---------------------------------------------------------------- privacy: deleted means gone
# secure_delete (above) overwrites deleted rows with zeros instead of only marking them free. The write-ahead
# journal (companion.db-wal) still holds older copies of changed pages until it is checkpointed and truncated, and
# databases from before secure_delete may hold old free pages: scrub() and compact() clear both.

def scrub() -> None:
    """Call after deleting user text: folds the journal into the database and empties it."""
    with _lock:
        try:
            _db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        except sqlite3.Error:
            pass   # a reader is busy; the next scrub/startup catches up


def compact() -> None:
    """Rebuild the file if it holds free pages (leftovers of old deletes), then scrub."""
    with _lock:
        try:
            if _db.execute("PRAGMA freelist_count").fetchone()[0]:
                _db.execute("VACUUM")
        except sqlite3.Error:
            pass
    scrub()


compact()


# ---------------------------------------------------------------- conversations

def create_conversation(persona_id: str) -> str:
    cid = uuid.uuid4().hex[:12]
    now = time.time()
    execute(
        "INSERT INTO conversations(id, persona_id, title, created_at, updated_at) VALUES (?,?,?,?,?)",
        (cid, persona_id, "New chat", now, now),
    )
    return cid


def get_conversation(cid: str) -> dict | None:
    rows = query("SELECT * FROM conversations WHERE id=?", (cid,))
    return rows[0] if rows else None


def list_conversations() -> list[dict]:
    return query("SELECT * FROM conversations ORDER BY updated_at DESC")


def rename_conversation(cid: str, title: str) -> None:
    execute("UPDATE conversations SET title=? WHERE id=?", (title.strip()[:80] or "Untitled", cid))


def delete_conversation(cid: str) -> None:
    execute("DELETE FROM messages WHERE conversation_id=?", (cid,))
    execute("DELETE FROM conversations WHERE id=?", (cid,))
    scrub()


def count_conversations() -> int:
    return query("SELECT COUNT(*) AS n FROM conversations")[0]["n"]


def delete_all_conversations() -> int:
    n = count_conversations()
    execute("DELETE FROM messages")
    execute("DELETE FROM conversations")
    compact()
    return n


def add_message(cid: str, role: str, content: str, meta: dict | None = None) -> int:
    now = time.time()
    mid = execute(
        "INSERT INTO messages(conversation_id, role, content, meta, created_at) VALUES (?,?,?,?,?)",
        (cid, role, content, json.dumps(meta) if meta else None, now),
    )
    execute("UPDATE conversations SET updated_at=? WHERE id=?", (now, cid))
    return mid


def get_messages(cid: str) -> list[dict]:
    rows = query(
        "SELECT id, role, content, meta, created_at FROM messages WHERE conversation_id=? ORDER BY id",
        (cid,),
    )
    for r in rows:
        r["meta"] = json.loads(r["meta"]) if r["meta"] else {}
    return rows


def rewind_to_last_user(cid: str) -> str | None:
    """Delete everything after the last user message and return its text (for 'regenerate')."""
    rows = query(
        "SELECT id, content FROM messages WHERE conversation_id=? AND role='user' ORDER BY id DESC LIMIT 1",
        (cid,),
    )
    if not rows:
        return None
    execute("DELETE FROM messages WHERE conversation_id=? AND id>?", (cid, rows[0]["id"]))
    return rows[0]["content"]


# ---------------------------------------------------------------- memories

def list_memories() -> list[dict]:
    return query("SELECT id, text, created_at FROM memories ORDER BY id")


def add_memory(text: str) -> int:
    return execute("INSERT INTO memories(text, created_at) VALUES (?,?)", (text.strip(), time.time()))


def update_memory(mid: int, text: str) -> None:
    execute("UPDATE memories SET text=? WHERE id=?", (text.strip(), mid))
    scrub()   # the old wording is gone too


def delete_memory(mid: int) -> None:
    execute("DELETE FROM memories WHERE id=?", (mid,))
    scrub()


def count_memories() -> int:
    return query("SELECT COUNT(*) AS n FROM memories")[0]["n"]


def delete_all_memories() -> int:
    n = count_memories()
    execute("DELETE FROM memories")
    compact()
    return n
