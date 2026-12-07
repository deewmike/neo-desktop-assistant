"""Local E5 index for catalog passages. Queries are never written to SQLite."""
from contextlib import closing
from hashlib import sha256
import logging
import os
from pathlib import Path
import sqlite3
from threading import Lock

LOG = logging.getLogger(__name__)
THRESHOLD = 0.85


class SemanticIndex:
    def __init__(self, project_root, database):
        self.project_root = project_root
        self.database = database
        self._lock = Lock()
        self._version = None
        self._encoder = None
        self._passages = None
        self._matrix = None

    def matches(self, text, passages):
        try:
            with self._lock:
                return self._matches(text, passages)
        except Exception as exc:
            # Local files/runtime are optional. Keep lexical search available.
            LOG.debug('Indice E5 del catalogo non disponibile: %s', type(exc).__name__)
            return []

    def _matches(self, text, passages):
        model = Path(os.getenv('NEO_MEMORY_MODEL_DIR', 'models/embeddings/e5-small')).expanduser()
        if not model.is_absolute():
            model = self.project_root / model
        files = [model / name for name in ('model.onnx', 'tokenizer.json')]
        if not all(path.is_file() for path in files):
            return []

        import numpy as np
        from memory.embeddings import E5Encoder

        version = repr((E5Encoder.model_id, str(model.resolve()),
                        [(info.st_size, info.st_mtime_ns) for info in (p.stat() for p in files)]))
        if version != self._version:
            encoder = E5Encoder(model, threads=int(os.getenv('NEO_MEMORY_THREADS', '2')))
            self._version, self._encoder = version, encoder
            self._passages = None

        if passages != self._passages:
            self._matrix = self._load_matrix(np, passages, version)
            self._passages = passages

        scores = self._matrix @ self._encoder.encode(text, query=True)
        return [passages[index][0] for index in (-scores).argsort(kind='stable')
                if scores[index] >= THRESHOLD]

    def _load_matrix(self, np, passages, version):
        self.database.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.database, timeout=5)) as db:
            db.execute('CREATE TABLE IF NOT EXISTS catalog_vectors '
                       '(key TEXT PRIMARY KEY, vector BLOB NOT NULL)')
            cached = dict(db.execute('SELECT key, vector FROM catalog_vectors'))
            pending = {}
            keys = []
            vectors = []
            for _, passage in passages:
                key = sha256(f'{version}\n{passage}'.encode()).hexdigest()
                keys.append(key)
                data = cached.get(key, pending.get(key))
                if data is None or len(data) != 384 * 4:
                    data = self._encoder.encode(passage).astype('<f4').tobytes()
                    pending[key] = data
                vectors.append(np.frombuffer(data, dtype='<f4'))
            with db:
                db.executemany('INSERT OR REPLACE INTO catalog_vectors VALUES (?, ?)', pending.items())
                db.executemany('DELETE FROM catalog_vectors WHERE key = ?',
                               ((key,) for key in cached.keys() - set(keys)))
        return np.stack(vectors)
