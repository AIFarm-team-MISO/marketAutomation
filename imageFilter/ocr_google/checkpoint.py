"""Per-image SQLite transactions survive interruption; failures are never OCR success."""
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

DEFAULT_PATH = Path(__file__).resolve().parents[2] / "logs_reports" / "image_filter_progress.sqlite3"
VERSION = "google-top-bottom15-contrast2-v2"

class Checkpoints:
    def __init__(self, path=DEFAULT_PATH, *, version=VERSION):
        self.path = Path(path)
        self.version = version
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self.connect()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS progress (url TEXT, version TEXT, state TEXT, data TEXT, updated TEXT, PRIMARY KEY(url,version))")
            db.execute("CREATE TABLE IF NOT EXISTS products (url TEXT, seller TEXT, PRIMARY KEY(url,seller))")
    def connect(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.execute("PRAGMA synchronous=FULL")
        return db
    def load(self, url, seller=""):
        with closing(self.connect()) as db, db:
            if seller:
                db.execute("INSERT OR IGNORE INTO products VALUES (?,?)", (url, str(seller)))
            row = db.execute("SELECT data FROM progress WHERE url=? AND version=?", (url, self.version)).fetchone()
        return json.loads(row[0]) if row else {}
    def completed_for_product(self, url, seller):
        with closing(self.connect()) as db:
            row = db.execute(
                "SELECT p.data FROM progress p JOIN products s ON s.url=p.url "
                "WHERE p.url=? AND p.version=? AND p.state='complete' AND s.seller=?",
                (url, self.version, seller),
            ).fetchone()
        return json.loads(row[0]).get("result") if row else None
    def save(self, url, data):
        with closing(self.connect()) as db, db:
            db.execute("INSERT OR REPLACE INTO progress VALUES (?,?,?,?,?)", (url, self.version, data["state"], json.dumps(data, ensure_ascii=False), datetime.now(timezone.utc).isoformat()))
