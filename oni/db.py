"""SQLite persistence behind small repository classes (swap for PostgreSQL later)."""
import json, sqlite3, threading, uuid
from datetime import datetime, timezone
from .persistence.migrations import LATEST_VERSION, run_migrations

def now() -> str:
    return datetime.now(timezone.utc).isoformat()

def new_id() -> str:
    return uuid.uuid4().hex

ENTITIES = ["projects", "tasks", "memories", "skills", "skill_versions",
            "executions", "approvals", "notifications", "conversations", "kv",
            "devices", "pairings", "observations", "recordings", "workflows", "feedback", "jobs", "idem", "settings", "goals", "events", "rules", "mail", "usage", "integrations", "held", "mcp_servers"]

class Database:
    def __init__(self, path: str = ":memory:"):
        self.conn = sqlite3.connect(path, check_same_thread=False, timeout=15)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA busy_timeout=15000")      # Windows + concurrent readers: wait instead of failing with "database is locked"
        self.lock = threading.RLock()
        with self.lock:
            for t in ENTITIES:
                self.conn.execute(f"CREATE TABLE IF NOT EXISTS {t} (id TEXT PRIMARY KEY, data TEXT NOT NULL)")
            self.conn.execute("""CREATE TABLE IF NOT EXISTS audit (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, id TEXT, actor TEXT, event_type TEXT,
                resource_type TEXT, resource_id TEXT, timestamp TEXT, result TEXT, correlation_id TEXT, detail TEXT)""")
            self.conn.execute("""CREATE TRIGGER IF NOT EXISTS audit_no_update BEFORE UPDATE ON audit
                BEGIN SELECT RAISE(ABORT,'audit is append-only'); END""")
            self.conn.execute("""CREATE TRIGGER IF NOT EXISTS audit_no_delete BEFORE DELETE ON audit
                BEGIN SELECT RAISE(ABORT,'audit is append-only'); END""")
            self.conn.commit()
        migrate(self)

SCHEMA_VERSION = LATEST_VERSION
def migrate(db):
    """Forward-only migrations. v1 = original document tables; v2 = goals/events/rules/mail/usage/integrations/held
    (created above with IF NOT EXISTS, so upgrading a v1 database keeps every row)."""
    with db.lock:
        run_migrations(db.conn)

class Repo:
    """Generic document repository: one table per entity, JSON payload."""
    def __init__(self, db: Database, table: str):
        assert table in ENTITIES
        self.db, self.table = db, table
    def put(self, obj: dict) -> dict:
        obj = dict(obj); obj.setdefault("id", new_id())
        with self.db.lock:
            self.db.conn.execute(f"INSERT OR REPLACE INTO {self.table}(id,data) VALUES(?,?)",
                                 (obj["id"], json.dumps(obj, default=str)))
            self.db.conn.commit()
        return obj
    def get(self, id: str):
        with self.db.lock:
            r = self.db.conn.execute(f"SELECT data FROM {self.table} WHERE id=?", (id,)).fetchone()
        return json.loads(r["data"]) if r else None
    def all(self) -> list:
        with self.db.lock:
            rows = self.db.conn.execute(f"SELECT data FROM {self.table}").fetchall()
        return [json.loads(r["data"]) for r in rows]
    def delete(self, id: str) -> bool:
        with self.db.lock:
            c = self.db.conn.execute(f"DELETE FROM {self.table} WHERE id=?", (id,))
            self.db.conn.commit()
        return c.rowcount > 0

class Audit:
    def __init__(self, db: Database): self.db = db
    def log(self, actor, event_type, resource_type="", resource_id="", result="ok", correlation_id="", detail=""):
        with self.db.lock:
            self.db.conn.execute(
                "INSERT INTO audit(id,actor,event_type,resource_type,resource_id,timestamp,result,correlation_id,detail) VALUES(?,?,?,?,?,?,?,?,?)",
                (new_id(), actor, event_type, resource_type, resource_id, now(), result, correlation_id, detail))
            self.db.conn.commit()
    def list(self, limit=100):
        with self.db.lock:
            rows = self.db.conn.execute("SELECT * FROM audit ORDER BY seq DESC LIMIT ?", (limit,)).fetchall()
        return [dict(r) for r in rows]
