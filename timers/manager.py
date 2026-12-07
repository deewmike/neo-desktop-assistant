"""Persistent timers using the Productivity notification queue."""
import asyncio
import json
import logging
import time

from providers.base_provider import ToolCall
from datetime import datetime, timezone
from uuid import uuid4


class TimerManager:
    def __init__(self, store, *, wall=time.time, monotonic=time.monotonic):
        self.store, self.wall, self.monotonic = store, wall, monotonic
        self.deadlines = {}
        self.changed = asyncio.Event()
        self.task = None
        self.action_tasks = set()
        self.tools = self.routines = None
        with store.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS timers (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, message TEXT NOT NULL,
                duration REAL NOT NULL, remaining REAL NOT NULL, deadline REAL,
                status TEXT NOT NULL, created REAL NOT NULL, updated REAL NOT NULL)''')
            columns = {row['name'] for row in db.execute('PRAGMA table_info(timers)')}
            if 'expiry_action' not in columns:
                db.execute('ALTER TABLE timers ADD COLUMN expiry_action TEXT')
            if 'action_status' not in columns:
                db.execute('ALTER TABLE timers ADD COLUMN action_status TEXT')
            db.execute("UPDATE timers SET action_status='interrupted' WHERE action_status='running'")
            rows = db.execute("SELECT id,deadline FROM timers WHERE status='running'").fetchall()
        for row in rows:
            self.deadlines[row['id']] = self.monotonic() + max(0, row['deadline'] - self.wall())

    def bind_actions(self, tools, routines):
        """Use the existing allowlisted registry and executor for expiry actions."""
        self.tools, self.routines = tools, routines
        self._wake()

    def associate(self, ident, binding, *, confirmed=False):
        """Attach an already approved action to a running or paused timer."""
        if confirmed is not True: raise ValueError('Conferma esplicita necessaria')
        if not self.routines or not self.tools: raise ValueError('Registro azioni non disponibile')
        if not isinstance(binding, dict): raise ValueError('Azione non valida')
        item = self.get(ident)
        if not item or item['status'] not in ('running', 'paused'): raise ValueError('Timer non disponibile')
        if binding.get('type') == 'action' and set(binding) == {'type', 'name', 'params'}:
            entry = self.routines.actions.get(binding['name'])
            if not entry or entry['confirmation']: raise ValueError('Azione non autorizzata per esecuzione differita')
            entry['tool'].validate(binding['params'])
        elif binding.get('type') == 'routine' and set(binding) == {'type', 'id'}:
            routine = self.routines.get(binding['id'])
            if not routine or not routine['enabled']: raise ValueError('Routine non disponibile')
            self.routines._validate(routine, routine['id'])
            if any(self.routines.actions[step['action']]['confirmation'] for step in routine['actions']):
                raise ValueError('Routine richiede una conferma al momento dell’esecuzione')
        else: raise ValueError('Azione non valida')
        with self.store.db() as db:
            if not db.execute("UPDATE timers SET expiry_action=?,action_status='armed',updated=? WHERE id=? AND status IN ('running','paused')", (json.dumps(binding,ensure_ascii=False),self.wall(),ident)).rowcount:
                raise ValueError('Timer non disponibile')
        return self.get(ident)

    async def _run_expiry_action(self, ident):
        # Claim before an external effect; an abrupt stop is marked interrupted,
        # never replayed, since the effect may already have taken place.
        with self.store.db() as db:
            if not db.execute("UPDATE timers SET action_status='running' WHERE id=? AND status='expired' AND action_status='pending'", (ident,)).rowcount:
                return
        status = 'failed'
        try:
            item = self.get(ident)
            binding = item['expiry_action']
            if binding['type'] == 'routine':
                await self.routines.start(binding['id'], confirmed=False)
                status = 'started'
            else:
                entry = self.routines.actions.get(binding['name'])
                if not entry or entry['confirmation']: raise ValueError('Azione non autorizzata')
                entry['tool'].validate(binding['params'])
                call = ToolCall(uuid4().hex, binding['name'], json.dumps(binding['params'],ensure_ascii=False))
                result = await asyncio.wait_for(self.tools.execute(call, ident, session_id='timer', user_text=''), entry['timeout'])
                status = 'completed' if isinstance(result,dict) and result.get('ok') is True else 'failed'
        except asyncio.CancelledError:
            status = 'interrupted'
            raise
        except Exception as exc:
            logging.getLogger('TimerManager').warning('Azione timer non riuscita: %s',type(exc).__name__)
        finally:
            with self.store.db() as db:
                db.execute("UPDATE timers SET action_status=?,updated=? WHERE id=? AND action_status='running'",(status,self.wall(),ident))

    def _start_pending_actions(self):
        if not self.tools or not self.routines: return
        with self.store.db() as db:
            ids = [row['id'] for row in db.execute("SELECT id FROM timers WHERE status='expired' AND action_status='pending'")]
        for ident in ids:
            task = asyncio.create_task(self._run_expiry_action(ident))
            self.action_tasks.add(task)
            task.add_done_callback(self.action_tasks.discard)

    def _wake(self): self.changed.set()

    def create(self, seconds, name='', message=''):
        if isinstance(seconds, bool) or not isinstance(seconds, (float, int)) or not 1 <= seconds <= 31536000:
            raise ValueError('Durata non valida')
        if not isinstance(name,str) or len(name)>120 or not isinstance(message,str) or len(message)>500:
            raise ValueError('Nome o messaggio non valido')
        ident=uuid4().hex; now=self.wall(); name=name.strip() or 'Timer'; message=message.strip()
        with self.store.db() as db:
            db.execute('INSERT INTO timers (id,name,message,duration,remaining,deadline,status,created,updated) VALUES (?,?,?,?,?,?,?,?,?)',
                       (ident,name,message,seconds,seconds,now+seconds,'running',now,now))
        self.deadlines[ident]=self.monotonic()+seconds
        self._wake(); return self.get(ident)

    def get(self, ident):
        with self.store.db() as db: row=db.execute('SELECT * FROM timers WHERE id=?',(ident,)).fetchone()
        if not row: return None
        item=dict(row)
        item['expiry_action'] = json.loads(item['expiry_action']) if item.get('expiry_action') else None
        if item['status']=='running': item['remaining']=max(0,self.deadlines.get(ident,self.monotonic())-self.monotonic())
        return item

    def list(self):
        with self.store.db() as db: ids=[r['id'] for r in db.execute("SELECT id FROM timers WHERE status IN ('running','paused','expired') ORDER BY created DESC")]
        return [self.get(i) for i in ids]

    def change(self, ident, operation, seconds=0):
        item=self.get(ident)
        if not item: raise ValueError('Timer non trovato')
        state=item['status']; remaining=item['remaining']; now=self.wall()
        if operation=='pause' and state=='running': state='paused'; self.deadlines.pop(ident,None)
        elif operation=='resume' and state=='paused': state='running'; self.deadlines[ident]=self.monotonic()+remaining
        elif operation=='add' and state in ('running','paused'):
            if isinstance(seconds,bool) or not isinstance(seconds,(int,float)) or not 1<=seconds<=31536000: raise ValueError('Durata non valida')
            remaining+=seconds
            if state=='running': self.deadlines[ident]=self.monotonic()+remaining
        elif operation=='snooze' and state=='expired':
            if isinstance(seconds,bool) or not isinstance(seconds,(int,float)) or not 1<=seconds<=31536000: raise ValueError('Durata non valida')
            remaining=seconds; state='running'; self.deadlines[ident]=self.monotonic()+remaining
        elif operation=='delete': state='cancelled'; self.deadlines.pop(ident,None)
        else: raise ValueError('Operazione non disponibile per questo timer')
        deadline=now+remaining if state=='running' else None
        duration=max(item['duration'],remaining)
        with self.store.db() as db:
            db.execute('UPDATE timers SET status=?,remaining=?,deadline=?,duration=?,updated=? WHERE id=?', (state,remaining,deadline,duration,now,ident))
        self._wake(); return self.get(ident)

    def _expire(self, ident):
        item=self.get(ident)
        if not item or item['status']!='running': return
        text=f"Timer {item['name']} terminato." + (f" {item['message']}" if item['message'] else '')
        stamp=datetime.fromtimestamp(self.wall(),timezone.utc).isoformat()
        with self.store.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute("UPDATE timers SET status='expired',remaining=0,deadline=NULL,updated=? WHERE id=? AND status='running'",(self.wall(),ident)).rowcount:
                db.execute('INSERT INTO notifications(id,text,created) VALUES(?,?,?)',('timer-'+uuid4().hex,text,stamp))
                db.execute("UPDATE timers SET action_status='pending' WHERE id=? AND action_status='armed'",(ident,))
        self.deadlines.pop(ident,None)

    async def start(self):
        if self.task is None: self.task=asyncio.create_task(self._loop())

    async def _loop(self):
        while True:
            self.changed.clear()
            now=self.monotonic()
            for ident,deadline in list(self.deadlines.items()):
                if deadline<=now: self._expire(ident)
            self._start_pending_actions()
            delay=max(0,min(self.deadlines.values())-self.monotonic()) if self.deadlines else None
            try:
                if delay is None: await self.changed.wait()
                else: await asyncio.wait_for(self.changed.wait(),delay)
            except TimeoutError: pass

    async def close(self):
        if self.task:
            self.task.cancel(); await asyncio.gather(self.task,return_exceptions=True); self.task=None
        for task in self.action_tasks: task.cancel()
        if self.action_tasks: await asyncio.gather(*list(self.action_tasks), return_exceptions=True)
