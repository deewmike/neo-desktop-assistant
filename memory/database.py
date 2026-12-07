import os, sqlite3, time, unicodedata, re, hashlib
from pathlib import Path
import numpy as np


def normalized(text):
    return ' '.join(unicodedata.normalize('NFKC',text).casefold().split())

def digest(key):
    return hashlib.sha256(key.encode()).hexdigest()

class Database:
    def __init__(self, path):
        p = Path(path); p.parent.mkdir(parents=True, exist_ok=True)
        if not p.exists():
            fd = os.open(p, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600); os.close(fd)
        self.db = sqlite3.connect(p)
        self.db.row_factory = sqlite3.Row
        self.db.execute('PRAGMA secure_delete=ON')
        self.db.executescript('''
        CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY AUTOINCREMENT, content TEXT NOT NULL, norm TEXT UNIQUE NOT NULL, category TEXT NOT NULL, source TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL, model TEXT, vector BLOB);
        CREATE TABLE IF NOT EXISTS conversations(id INTEGER PRIMARY KEY, session TEXT, question TEXT, answer TEXT, created REAL);
        CREATE TABLE IF NOT EXISTS episodes(memory_id INTEGER PRIMARY KEY REFERENCES memories(id) ON DELETE CASCADE, created REAL NOT NULL);
        CREATE TABLE IF NOT EXISTS forgotten(norm TEXT PRIMARY KEY);
        CREATE VIRTUAL TABLE IF NOT EXISTS memory_fts USING fts5(content, tokenize='unicode61 remove_diacritics 2');
        PRAGMA foreign_keys=ON;
        ''')
    def save(self, text, category, source, model=None, vector=None, explicit=False):
        key=normalized(text); now=time.time()
        with self.db:
            if explicit: self.db.execute('DELETE FROM forgotten WHERE norm=?',(digest(key),))
            elif self.db.execute('SELECT 1 FROM forgotten WHERE norm=?',(digest(key),)).fetchone(): return None
            existing=self.db.execute('SELECT id FROM memories WHERE norm=?',(key,)).fetchone()
            if existing: return existing['id']
            cur=self.db.execute('INSERT INTO memories(content,norm,category,source,created,updated,model,vector) VALUES(?,?,?,?,?,?,?,?)',(text,key,category,source,now,now,model,None if vector is None else np.asarray(vector,dtype='<f4').tobytes()))
            mid=cur.lastrowid
            self.db.execute('INSERT INTO memory_fts(rowid,content) VALUES(?,?)',(mid,text))
            if category=='episode': self.db.execute('INSERT INTO episodes VALUES(?,?)',(mid,now))
            return mid
    def rows(self): return self.db.execute('SELECT * FROM memories ORDER BY id DESC').fetchall()
    def lexical(self, query, limit=30):
        words=re.findall(r'[^\W_]+',query.casefold(),re.UNICODE)
        stop={'il','lo','la','le','gli','un','una','di','da','a','e','in','che','come','cosa','mi','mio','mia','miei','mie','si','è','per','con','del','della','sono','ho','ti','neo'}
        words=list(dict.fromkeys(w for w in words if len(w)>2 and w not in stop))[:24]
        if not words: return []
        expr=' OR '.join('"'+w+'"' for w in words)
        return [r[0] for r in self.db.execute('SELECT rowid FROM memory_fts WHERE memory_fts MATCH ? ORDER BY bm25(memory_fts) LIMIT ?', (expr,limit))]
    def update(self, mid, content, model, vector):
        with self.db:
            old=self.db.execute('SELECT norm FROM memories WHERE id=?',(mid,)).fetchone()
            if not old: return False
            key=normalized(content)
            if old['norm']!=key: self.db.execute('INSERT OR IGNORE INTO forgotten VALUES(?)',(digest(old['norm']),))
            self.db.execute('DELETE FROM forgotten WHERE norm=?',(digest(key),))
            self.db.execute('UPDATE memories SET content=?,norm=?,updated=?,model=?,vector=?,source=? WHERE id=?',(content,key,time.time(),model,None if vector is None else np.asarray(vector,dtype='<f4').tobytes(),'manual',mid))
            self.db.execute('DELETE FROM memory_fts WHERE rowid=?',(mid,))
            self.db.execute('INSERT INTO memory_fts(rowid,content) VALUES(?,?)',(mid,content))
            return True
    def delete(self, mid):
        with self.db:
            old=self.db.execute('SELECT norm FROM memories WHERE id=?',(mid,)).fetchone()
            if not old: return False
            self.db.execute('INSERT OR IGNORE INTO forgotten VALUES(?)',(digest(old['norm']),))
            self.db.execute('DELETE FROM memory_fts WHERE rowid=?',(mid,))
            self.db.execute('DELETE FROM memories WHERE id=?',(mid,))
            return True
    def archive(self, session, question, answer):
        with self.db: self.db.execute('INSERT INTO conversations(session,question,answer,created) VALUES(?,?,?,?)',(session,question,answer,time.time()))
    def clear_archive(self):
        with self.db: self.db.execute('DELETE FROM conversations')
    def close(self): self.db.close()
