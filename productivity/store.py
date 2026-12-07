import sqlite3
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo
from .calendar import Calendar, now, utc


class Store(Calendar):
    def __init__(self, path, zone='Europe/Rome'):
        self.path = Path(path); self.zone = zone
        ZoneInfo(zone)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.db() as c:
            c.executescript('''
            CREATE TABLE IF NOT EXISTS items(id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL,
                start TEXT NOT NULL, end TEXT, notify TEXT, notes TEXT NOT NULL, fired INTEGER NOT NULL DEFAULT 0);
            CREATE INDEX IF NOT EXISTS due ON items(fired,notify);
            CREATE TABLE IF NOT EXISTS notifications(id TEXT PRIMARY KEY, text TEXT NOT NULL,
                created TEXT NOT NULL, spoken INTEGER NOT NULL DEFAULT 0, dismissed INTEGER NOT NULL DEFAULT 0);
            CREATE TABLE IF NOT EXISTS mail_seen(id TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS flags(key TEXT PRIMARY KEY);
            CREATE TABLE IF NOT EXISTS drafts(id TEXT PRIMARY KEY, recipient TEXT NOT NULL, subject TEXT NOT NULL,
                body TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', message_id TEXT, created TEXT NOT NULL);
            ''')
            self.migrate_calendar(c)
        self.path.chmod(0o600)

    @contextmanager
    def db(self):
        c=sqlite3.connect(self.path,timeout=5); c.row_factory=sqlite3.Row
        c.execute('PRAGMA foreign_keys=ON')
        try:
            with c: yield c
        finally: c.close()

    def notifications(self, pending_voice=False):
        with self.db() as c:
            q='SELECT * FROM notifications WHERE dismissed=0'+(' AND spoken=0' if pending_voice else '')+' ORDER BY created LIMIT 200'
            return [dict(r) for r in c.execute(q)]

    def mark(self, ident, dismiss=False):
        with self.db() as c: c.execute('UPDATE notifications SET '+('dismissed=1' if dismiss else 'spoken=1')+' WHERE id=?',(ident,))

    def record_mail(self, ids):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            initialized=c.execute("SELECT 1 FROM flags WHERE key='mail_initialized'").fetchone()
            new=0
            for ident in ids:
                if c.execute('INSERT OR IGNORE INTO mail_seen VALUES(?)',(ident,)).rowcount:
                    new+=1
            if not initialized:
                c.execute("INSERT INTO flags VALUES('mail_initialized')")
                return 0
            if new:
                c.execute('INSERT INTO notifications(id,text,created) VALUES(?,?,?)',(uuid4().hex,f'Posta: {new} nuove email non lette.',now()))
            return new

    def draft(self, recipient, subject, body):
        from email.headerregistry import Address
        if any('\n' in x or '\r' in x for x in (recipient,subject)) or len(subject)>250 or not body.strip() or len(body)>12000: raise ValueError('Bozza non valida')
        if not Address(addr_spec=recipient).domain: raise ValueError('Destinatario non valido')
        ident=uuid4().hex
        with self.db() as c: c.execute('INSERT INTO drafts VALUES(?,?,?,?,\'pending\',NULL,?)',(ident,recipient,subject,body,now()))
        return ident

    def drafts(self):
        with self.db() as c: return [dict(r) for r in c.execute('SELECT * FROM drafts ORDER BY created DESC LIMIT 100')]

    def claim(self, ident):
        with self.db() as c:
            if not c.execute("UPDATE drafts SET status='sending' WHERE id=? AND status='pending'",(ident,)).rowcount: raise ValueError('Bozza non inviabile; controlla lo stato')
            return dict(c.execute('SELECT * FROM drafts WHERE id=?',(ident,)).fetchone())

    def finish(self, ident, status, message_id=None):
        with self.db() as c: c.execute('UPDATE drafts SET status=?,message_id=? WHERE id=? AND status=\'sending\'',(status,message_id,ident))
