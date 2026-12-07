"""Per-request model usage accounting; never stores user text or credentials."""
import asyncio
from contextvars import ContextVar
from datetime import datetime
import logging
import sqlite3
from pathlib import Path
from core.prompt_format import compact_json

_current = ContextVar('neo_usage', default=None)
LOG = logging.getLogger('Usage')
ESTIMATED_SECTIONS = ('system', 'tools', 'memory', 'history', 'tool_results', 'request')


def note_memory(block):
    report = _current.get()
    if report is not None:
        report['memory_bytes'] = len(block.encode('utf-8'))


def prompt_estimates(messages, definitions):
    # Provider framing and tokenization can differ from this approximation.
    report = _current.get()
    if report is None:
        return {}
    system = sum(len(m['content'].encode('utf-8')) for m in messages if
                 m['role'] == 'system' and isinstance(m.get('content'), str))
    has_memory = any('\nRicordi pertinenti, forse obsoleti.' in (m.get('content') or '')
                     for m in messages if m['role'] == 'system' and isinstance(m.get('content'), str))
    memory = report.get('memory_bytes', 0) if has_memory else 0
    non_system = [m for m in messages if m['role'] != 'system']
    last_user = next((i for i in range(len(non_system) - 1, -1, -1)
                      if non_system[i]['role'] == 'user'), None)
    request = len(compact_json(non_system[last_user]).encode('utf-8')) if last_user is not None else 0
    sizes = {'system': max(0, system - memory), 'tools': len(compact_json(definitions).encode('utf-8')) if definitions else 0,
             'memory': memory, 'history': 0, 'tool_results': 0, 'request': request}
    for i, message in enumerate(non_system):
        if i != last_user:
            section = 'tool_results' if message['role'] == 'tool' else 'history'
            frame = {key: value for key, value in message.items() if key != '_gemini_parts'}
            sizes[section] += len(compact_json(frame).encode('utf-8'))
    return {'prompt_est_local': {section: (size + 3) // 4 for section, size in sizes.items()}}


def begin(request_id, session_id):
    report = {'request_id': request_id, 'session_id': session_id, 'calls': []}
    return _current.set(report)


def record(call):
    report = _current.get()
    if report is not None:
        report['calls'].append(call)


def summarize(token):
    report = _current.get()
    _current.reset(token)
    if report is None:
        return None, None
    calls = report['calls']
    summary = {'calls': len(calls)}
    for key in ('input_tokens', 'output_tokens', 'thinking_tokens', 'cached_tokens', 'total_tokens'):
        available = [c[key] for c in calls if c.get(key) is not None]
        summary[key] = sum(available) if len(available) == len(calls) and available else None
    estimates = [c['prompt_est_local'] for c in calls if 'prompt_est_local' in c]
    if estimates:
        summary['prompt_est_local'] = {section: sum(e.get(section, 0) for e in estimates)
                                       for section in ESTIMATED_SECTIONS}
        summary['prompt_est_local']['input'] = sum(summary['prompt_est_local'].values())
        LOG.info('Token stimati localmente %s | token provider in=%s out=%s (%d chiamate)',
                 summary['prompt_est_local'], summary['input_tokens'], summary['output_tokens'], len(calls))
    return summary, report if calls else None


def persist(report, route, db_path):
    try:
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(path, timeout=5) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS model_usage (
                timestamp TEXT NOT NULL, request_id TEXT NOT NULL, session_id TEXT NOT NULL,
                route TEXT NOT NULL, provider TEXT NOT NULL, model TEXT NOT NULL,
                input_tokens INTEGER, output_tokens INTEGER, thinking_tokens INTEGER,
                cached_tokens INTEGER, total_tokens INTEGER, ttft REAL, elapsed REAL, error TEXT)''')
            timestamp = datetime.now().astimezone().isoformat()
            db.executemany('INSERT INTO model_usage VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)', [
                (timestamp, report['request_id'], report['session_id'], route,
                 c.get('provider', ''), c.get('model', ''), c.get('input_tokens'), c.get('output_tokens'),
                 c.get('thinking_tokens'), c.get('cached_tokens'), c.get('total_tokens'),
                 c.get('ttft'), c.get('elapsed'), c.get('error')) for c in report['calls']])
        path.chmod(0o600)
    except (OSError, sqlite3.Error) as exc:
        LOG.warning('Monitoraggio token non disponibile (%s)', type(exc).__name__)



def finish(token, route='-', db_path='data/usage.sqlite3'):
    summary, report = summarize(token)
    if report is not None:
        persist(report, route, db_path)
    return summary


class UsageWriter:
    '''Persist counters off the response path with one bounded, ordered queue.'''

    def __init__(self):
        self.queue = asyncio.Queue(maxsize=32)
        self.task = None

    def start(self):
        if self.task is None:
            self.task = asyncio.create_task(self._run())

    def submit(self, report, route, db_path):
        try:
            self.queue.put_nowait((report, route, db_path))
        except asyncio.QueueFull:
            LOG.warning('Coda monitoraggio piena: metriche di un turno non salvate')

    async def _run(self):
        while True:
            work = await self.queue.get()
            try:
                await asyncio.to_thread(persist, *work)
            finally:
                self.queue.task_done()

    async def stop(self):
        if self.task is None:
            return
        try:
            await asyncio.wait_for(self.queue.join(), 5)
        except TimeoutError:
            LOG.warning('Coda monitoraggio non completata prima dello spegnimento')
        self.task.cancel()
        await asyncio.gather(self.task, return_exceptions=True)
        self.task = None


def aggregates(db_path='data/usage.sqlite3'):
    """Return daily aggregates grouped by session, provider and model."""
    path = Path(db_path)
    if not path.exists(): return []
    with sqlite3.connect(path, timeout=5) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute('''SELECT substr(timestamp,1,10) AS day, session_id, provider, model,
            COUNT(*) AS calls, SUM(input_tokens) AS input_tokens, SUM(output_tokens) AS output_tokens,
            SUM(thinking_tokens) AS thinking_tokens, SUM(cached_tokens) AS cached_tokens,
            SUM(total_tokens) AS total_tokens FROM model_usage
            GROUP BY day,session_id,provider,model ORDER BY day DESC''').fetchall()
    return [dict(row) for row in rows]
