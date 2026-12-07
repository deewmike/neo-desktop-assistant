"""Local routine storage, matching and deterministic execution."""
import asyncio
import json
import logging
import re
import sqlite3
import time
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from uuid import uuid4

from providers.base_provider import ToolCall

LOG = logging.getLogger('RoutineExecutor')


class _Connection(sqlite3.Connection):
    def __exit__(self, exc_type, exc, tb):
        try:
            return super().__exit__(exc_type, exc, tb)
        finally:
            self.close()


def normalize(text):
    text = unicodedata.normalize('NFKC', text).casefold()
    return ' '.join(re.findall(r'[^\W_]+', text, flags=re.UNICODE))


class RoutineManager:
    def __init__(self, path, tools):
        self.path = str(path)
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.tools = tools
        self.actions = {}
        self.tasks = {}
        self.pending = {}
        self.lock = asyncio.Lock()
        with self._connect() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS routines (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, description TEXT NOT NULL,
                aliases TEXT NOT NULL, enabled INTEGER NOT NULL, actions TEXT NOT NULL,
                error_policy TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL);
                CREATE TABLE IF NOT EXISTS executions (
                id TEXT PRIMARY KEY, routine_id TEXT NOT NULL, status TEXT NOT NULL,
                progress INTEGER NOT NULL, total INTEGER NOT NULL, details TEXT NOT NULL,
                started REAL NOT NULL, updated REAL NOT NULL);
                UPDATE executions SET status='interrupted' WHERE status IN ('pending','running');''')
        for name in ('desktop_open_app', 'desktop_list_folder', 'desktop_open_folder', 'desktop_write_document'):
            if name in tools.tools:
                self.register_tool(name, timeout=15)

    def _connect(self):
        db = sqlite3.connect(self.path, timeout=5, factory=_Connection)
        db.row_factory = sqlite3.Row
        return db

    def register_tool(self, name, *, timeout=15, confirmation=False):
        if name not in self.tools.tools or timeout <= 0 or timeout > 300:
            raise ValueError('Azione non disponibile')
        self.actions[name] = {'tool': self.tools.tools[name], 'timeout': timeout, 'confirmation': confirmation}

    def catalog(self):
        return [{'id': name, 'name': entry['tool'].description.split('.')[0],
                 'description': entry['tool'].description,
                 'parameters': entry['tool'].schema()['function']['parameters'],
                 'timeout': entry['timeout'], 'confirmation': entry['confirmation']}
                for name, entry in self.actions.items()]

    def _validate(self, data, existing_id=None):
        if not isinstance(data, dict): raise ValueError('Routine non valida')
        name = data.get('name', '')
        description = data.get('description', '')
        aliases = data.get('triggers', [])
        actions = data.get('actions', [])
        policy = data.get('error_policy', 'stop')
        enabled = data.get('enabled', True)
        if not isinstance(name, str) or not name.strip() or len(name)>120: raise ValueError('Nome non valido')
        if not isinstance(description,str) or len(description)>1000: raise ValueError('Descrizione non valida')
        if not isinstance(enabled,bool): raise ValueError('Stato non valido')
        if not isinstance(aliases,list) or not 1<=len(aliases)<=20 or any(not isinstance(a,str) or not normalize(a) or len(a)>160 for a in aliases): raise ValueError('Frasi non valide')
        norm = [normalize(a) for a in aliases]
        if len(set(norm)) != len(norm): raise ValueError('Frasi duplicate')
        if not isinstance(actions,list) or not 1<=len(actions)<=30: raise ValueError('Indica da 1 a 30 azioni')
        if policy not in ('stop','continue'): raise ValueError('Politica errori non valida')
        for step in actions:
            if not isinstance(step,dict) or set(step)-{'action','params','delay'}: raise ValueError('Passaggio non valido')
            entry=self.actions.get(step.get('action'))
            if not entry: raise ValueError('Azione non registrata')
            entry['tool'].validate(step.get('params',{}))
            delay=step.get('delay',0)
            if isinstance(delay,bool) or not isinstance(delay,(int,float)) or not 0<=delay<=300: raise ValueError('Attesa non valida')
        with self._connect() as db:
            for row in db.execute('SELECT id,aliases FROM routines'):
                if row['id'] != existing_id and set(norm)&{normalize(a) for a in json.loads(row['aliases'])}:
                    raise ValueError('Frase di attivazione già associata a un’altra routine')
        return {'name':name.strip(),'description':description,'triggers':[a.strip() for a in aliases],
                'actions':actions,'error_policy':policy,'enabled':enabled}

    def save(self, data, routine_id=None):
        data=self._validate(data,routine_id)
        now=time.time()
        with self._connect() as db:
            db.execute('BEGIN IMMEDIATE')
            existing=db.execute('SELECT created FROM routines WHERE id=?',(routine_id,)).fetchone() if routine_id else None
            if routine_id and not existing: raise ValueError('Routine non trovata')
            ident=routine_id or uuid4().hex
            # Recheck conflicts under the write lock.
            norm={normalize(a) for a in data['triggers']}
            for row in db.execute('SELECT id,aliases FROM routines'):
                if row['id'] != ident and norm & {normalize(a) for a in json.loads(row['aliases'])}:
                    raise ValueError('Frase di attivazione già associata a un’altra routine')
            db.execute('INSERT OR REPLACE INTO routines VALUES (?,?,?,?,?,?,?,?,?)',
                (ident,data['name'],data['description'],json.dumps(data['triggers'],ensure_ascii=False),int(data['enabled']),json.dumps(data['actions'],ensure_ascii=False),data['error_policy'],existing['created'] if existing else now,now))
        return self.get(ident)

    def _row(self,row):
        if row is None: return None
        item=dict(row); item['triggers']=json.loads(item.pop('aliases')); item['actions']=json.loads(item['actions']); item['enabled']=bool(item['enabled']); return item

    def get(self, routine_id):
        with self._connect() as db: return self._row(db.execute('SELECT * FROM routines WHERE id=?',(routine_id,)).fetchone())

    def list(self):
        with self._connect() as db: return [self._row(row) for row in db.execute('SELECT * FROM routines ORDER BY name COLLATE NOCASE')]

    def delete(self,routine_id):
        with self._connect() as db:
            if not db.execute('DELETE FROM routines WHERE id=?',(routine_id,)).rowcount: raise ValueError('Routine non trovata')

    def duplicate(self,routine_id):
        item=self.get(routine_id)
        if not item: raise ValueError('Routine non trovata')
        item['name'] += ' (copia)'
        item['triggers'] = [item['name']]
        return self.save(item)

    def match(self, text):
        normalized=normalize(text)
        # Only a whole utterance can activate a routine. Avoid negations,
        # questions and quotation, even when they resemble an activation.
        if not normalized or '?' in text or any(c in text for c in ('"','«','»','“','”')) or re.search(r'\b(non|senza|evita|annulla|cosa|quale|come|cos[èe]|what|don.t|do not)\b',normalized):
            return {'kind':'none'}
        candidates=[]
        for item in self.list():
            if not item['enabled']: continue
            for alias in item['triggers']:
                a=normalize(alias)
                score=SequenceMatcher(None,normalized,a).ratio()
                if normalized==a: candidates.append((1.0,item))
                elif len(normalized)>=8 and len(a)>=8 and score>=0.88: candidates.append((score,item))
        best={}
        for score,item in candidates:
            if item['id'] not in best or score>best[item['id']][0]: best[item['id']]=(score,item)
        ranked=sorted(best.values(),key=lambda x:x[0],reverse=True)
        if not ranked: return {'kind':'none'}
        if len(ranked)>1 and ranked[0][0]-ranked[1][0]<0.04:
            return {'kind':'ambiguous','routines':[x[1] for x in ranked if ranked[0][0]-x[0]<0.04]}
        return {'kind':'exact' if ranked[0][0]==1 else 'approximate','routine':ranked[0][1]}

    def executions(self, limit=50):
        with self._connect() as db:
            rows=db.execute('SELECT * FROM executions ORDER BY started DESC LIMIT ?', (min(max(int(limit),1),200),)).fetchall()
        return [{**dict(row),'details':json.loads(row['details'])} for row in rows]

    def _update(self, run_id, status, progress, details):
        with self._connect() as db:
            db.execute('UPDATE executions SET status=?,progress=?,details=?,updated=? WHERE id=?', (status,progress,json.dumps(details,ensure_ascii=False),time.time(),run_id))
        LOG.info('routine_run id=%s status=%s progress=%d',run_id,status,progress)

    async def start(self,routine_id, *, confirmed=False):
        async with self.lock:
            item=self.get(routine_id)
            if not item or not item['enabled']: raise ValueError('Routine non disponibile')
            self._validate(item,routine_id)
            if any(self.actions[s['action']]['confirmation'] for s in item['actions']) and not confirmed:
                raise ValueError('Conferma necessaria')
            if routine_id in self.tasks and not self.tasks[routine_id][1].done(): raise ValueError('Routine già in esecuzione')
            ident=uuid4().hex; now=time.time()
            with self._connect() as db:
                db.execute('INSERT INTO executions VALUES (?,?,?,?,?,?,?,?)',(ident,routine_id,'pending',0,len(item['actions']),'[]',now,now))
            task=asyncio.create_task(self._run(item,ident))
            self.tasks[routine_id]=(ident,task)
            def done(task):
                if task.cancelled():
                    # Cancellation before the coroutine starts still needs a terminal state.
                    with self._connect() as db:
                        db.execute("UPDATE executions SET status='cancelled',updated=? WHERE id=? AND status='pending'", (time.time(),ident))
                if self.tasks.get(routine_id, (None, None))[1] is task:
                    self.tasks.pop(routine_id,None)
            task.add_done_callback(done)
            return ident

    async def _run(self,item,ident):
        progress=0; details=[]; status='completed'
        self._update(ident,'running',progress,details)
        try:
            for step in item['actions']:
                entry=self.actions[step['action']]
                try:
                    if step.get('delay',0): await asyncio.sleep(step['delay'])
                    call=ToolCall(uuid4().hex,step['action'],json.dumps(step.get('params',{})))
                    result=await asyncio.wait_for(self.tools.execute(call,ident,session_id='routine',user_text=''),entry['timeout'])
                    ok=isinstance(result,dict) and result.get('ok') is True
                    details.append({'action':step['action'],'ok':ok,'error':str(result.get('error','Operazione non riuscita'))[:200] if not ok and isinstance(result,dict) else None})
                except asyncio.CancelledError: raise
                except Exception as exc:
                    ok=False; details.append({'action':step['action'],'ok':False,'error':type(exc).__name__})
                progress+=1
                self._update(ident,'running',progress,details)
                if not ok:
                    status='failed'
                    if item['error_policy']=='stop': break
        except asyncio.CancelledError:
            status='cancelled'
        except Exception as exc:
            status='failed'; details.append({'error':type(exc).__name__})
        finally:
            self._update(ident,status,progress,details)

    def cancel(self,run_id):
        task=next((task for ident, task in self.tasks.values() if ident==run_id),None)
        if not task or task.done(): return False
        task.cancel(); return True

    async def close(self):
        tasks=[task for _,task in self.tasks.values()]
        for task in tasks: task.cancel()
        if tasks: await asyncio.gather(*tasks,return_exceptions=True)
