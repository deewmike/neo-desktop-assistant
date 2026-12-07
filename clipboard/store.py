import sqlite3
import time
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from .content import digest, kind


class ClipboardStore:
    def __init__(self, path, limit, days):
        self.path = Path(path)
        self.limit, self.days = limit, days

    @contextmanager
    def connect(self):
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.path.touch(mode=0o600, exist_ok=True)
        self.path.chmod(0o600)
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.row_factory = sqlite3.Row
            db.execute('PRAGMA secure_delete=ON')
            db.execute("""CREATE TABLE IF NOT EXISTS clips (
                id TEXT PRIMARY KEY, device TEXT NOT NULL, text TEXT NOT NULL,
                timestamp REAL NOT NULL, hash TEXT NOT NULL, kind TEXT NOT NULL, origin TEXT NOT NULL
            )""")
            db.execute('CREATE INDEX IF NOT EXISTS clips_device ON clips(device, timestamp)')
            yield db

    @staticmethod
    def entry(device, text, origin, timestamp):
        return dict(id=uuid4().hex, device=device, text=text, timestamp=timestamp,
                    hash=digest(text), kind=kind(text), origin=origin)

    def _prune(self, db):
        db.execute('DELETE FROM clips WHERE timestamp < ?', (time.time() - self.days * 86400,))

    def prune(self):
        if self.path.is_file():
            with self.connect() as db:
                self._prune(db)

    def save(self, entry):
        with self.connect() as db:
            self._prune(db)
            device = entry['device']
            latest = db.execute('SELECT hash FROM clips WHERE device=? ORDER BY timestamp DESC,rowid DESC LIMIT 1',
                                (device,)).fetchone()
            if not latest or latest['hash'] != entry['hash']:
                db.execute('INSERT INTO clips VALUES (:id,:device,:text,:timestamp,:hash,:kind,:origin)', entry)
            db.execute('DELETE FROM clips WHERE rowid IN (SELECT rowid FROM clips WHERE device=? '
                       'ORDER BY timestamp DESC,rowid DESC LIMIT -1 OFFSET ?)', (device, self.limit))

    def history(self, device):
        if not self.path.is_file():
            return []
        with self.connect() as db:
            self._prune(db)
            return [dict(row) for row in db.execute(
                'SELECT * FROM clips WHERE device=? ORDER BY timestamp DESC,rowid DESC LIMIT ?', (device, self.limit))]

    def delete(self, device, ident=None):
        if self.path.is_file():
            with self.connect() as db:
                if ident is None:
                    db.execute('DELETE FROM clips WHERE device=?', (device,))
                else:
                    db.execute('DELETE FROM clips WHERE device=? AND id=?', (device, ident))
