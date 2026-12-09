import json
import sqlite3
from pathlib import Path


class Store:
    """Opt-in local history. A table is saved after every turn, so it can be resumed."""

    def __init__(self, path=".local/workbench.sqlite"):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connect() as db:
            db.execute("CREATE TABLE IF NOT EXISTS tables (id TEXT PRIMARY KEY, created TEXT, "
                       "updated TEXT, title TEXT, payload TEXT)")

    def connect(self):
        return sqlite3.connect(self.path)

    def save(self, state):
        title = state["task"].splitlines()[0][:60]
        with self.connect() as db:
            db.execute("INSERT INTO tables VALUES (?, ?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                       "updated = excluded.updated, title = excluded.title, payload = excluded.payload",
                       (state["id"], state["created"], state["updated"], title, json.dumps(state)))

    def list(self):
        with self.connect() as db:
            return db.execute("SELECT id, updated, title FROM tables ORDER BY updated DESC LIMIT 50").fetchall()

    def get(self, table_id):
        with self.connect() as db:
            row = db.execute("SELECT payload FROM tables WHERE id = ?", (table_id,)).fetchone()
        return json.loads(row[0]) if row else None

    def delete(self, table_id):
        with self.connect() as db:
            db.execute("DELETE FROM tables WHERE id = ?", (table_id,))
