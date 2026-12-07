import asyncio
import logging
import os
import webbrowser
from pathlib import Path
from contextlib import contextmanager
from secrets import token_urlsafe
from clipboard.web import register_clipboard_routes
from finance.api import register_finance_routes
from urllib.parse import urlencode
from fastapi import FastAPI, Request, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
import uvicorn
from .store import Store
from .gmail import Gmail
from .home_state import MAX_HOME_CLIENTS

LOG=logging.getLogger('Productivity')
ROOT=Path(__file__).resolve().parent


def make_app(store, gmail, routines=None, timers=None, clipboard=None, clipboard_token=None, *,
             finance=None, finance_token=None, home_state=None):
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=['localhost','127.0.0.1'])
    @app.middleware('http')
    async def guard(req: Request, call_next):
        from starlette.responses import JSONResponse
        if req.method not in ('GET','HEAD') and (req.headers.get('origin')!='http://'+req.headers.get('host','') or req.headers.get('content-type','').split(';')[0]!='application/json'):
            return JSONResponse({'detail':'Origine o contenuto non consentiti'},status_code=403)
        response=await call_next(req)
        response.headers['Cache-Control']='no-store'; response.headers['X-Content-Type-Options']='nosniff'
        response.headers['X-Frame-Options']='DENY'; response.headers['Referrer-Policy']='no-referrer'
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self'; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        return response
    async def run(fn,*args):
        try: return await asyncio.to_thread(fn,*args)
        except (ValueError,TypeError,KeyError) as e: raise HTTPException(400,str(e)[:200]) from None
        except Exception as e:
            LOG.warning('Operazione fallita: %s',type(e).__name__); raise HTTPException(502,'Operazione non riuscita; controlla configurazione o connessione') from None
    @app.get('/api/config')
    async def config(): return {'timezone':store.zone,'gmail_configured':gmail.token.exists(),'render_port':int(os.getenv('NEO_RENDER_PORT','8765')), 'finance_enabled':finance is not None}
    @app.get('/api/items')
    async def items(start:str,end:str): return await run(store.list,start,end)
    @app.get('/api/items/{ident}')
    async def get_item(ident:str): return await run(store.get,ident)
    @app.get('/api/items/{ident}/exceptions')
    async def exceptions(ident:str): return await run(store.exceptions,ident)
    @app.post('/api/items')
    async def add(data:dict):
        return await run(lambda: store.item(data, key=data.pop('operation_key', None)))
    @app.put('/api/items/{ident}')
    async def edit(ident:str,data:dict):
        def update():
            scope = data.pop('scope', None)
            confirm = data.pop('confirm', False) is True
            key = data.pop('operation_key', None)
            return store.change(ident, data, scope, key=key, confirm=confirm, replace=scope is None)
        return await run(update)
    @app.delete('/api/items/{ident}')
    async def delete(ident:str,data:dict|None=None):
        data = data or {}
        if set(data) - {'scope','confirm','operation_key'}:
            raise HTTPException(400,'Parametri di cancellazione non validi')
        return await run(lambda: store.delete(ident, data.get('scope'), confirm=data.get('confirm') is True,
                                              key=data.get('operation_key')))
    @app.get('/api/notifications')
    async def notifications(): return await run(store.notifications)
    @app.post('/api/notifications/{ident}/dismiss')
    async def dismiss(ident:str): await run(store.mark,ident,True); return {'ok':True}
    @app.get('/api/mail')
    async def mail(q:str='is:unread'): return await run(gmail.search,q,15)
    @app.get('/api/mail/{ident}')
    async def read(ident:str): return await run(gmail.read,ident)
    @app.get('/api/drafts')
    async def drafts(): return await run(store.drafts)
    @app.post('/api/drafts')
    async def draft(data:dict): return {'id':await run(store.draft,data.get('recipient',''),data.get('subject',''),data.get('body',''))}
    @app.post('/api/drafts/{ident}/send')
    async def send(ident:str,data:dict):
        if data.get('confirm') is not True: raise HTTPException(400,'Conferma esplicita obbligatoria')
        if not gmail.token.exists(): raise HTTPException(400,'Gmail non autorizzato')
        d=await run(store.claim,ident)
        try:
            mid=await asyncio.to_thread(gmail.send,d)
        except Exception:
            # Never auto-retry a potentially delivered request.
            await asyncio.to_thread(store.finish,ident,'unknown')
            raise HTTPException(502,'Esito incerto: verifica Posta inviata su Gmail prima di ricreare la bozza') from None
        await run(store.finish,ident,'sent',mid)
        return {'ok':True,'message_id':mid}
    if routines is not None:
        async def routine_call(fn, *args):
            try:
                return await asyncio.to_thread(fn, *args)
            except (ValueError, TypeError, KeyError) as exc:
                raise HTTPException(400, str(exc)[:300]) from None

        @app.get('/api/routine-actions')
        async def routine_actions(): return routines.catalog()

        @app.get('/api/routines')
        async def routine_list(): return await routine_call(routines.list)

        @app.post('/api/routines')
        async def routine_create(data: dict): return await routine_call(routines.save, data)

        @app.put('/api/routines/{ident}')
        async def routine_update(ident: str, data: dict): return await routine_call(routines.save, data, ident)

        @app.delete('/api/routines/{ident}')
        async def routine_delete(ident: str):
            await routine_call(routines.delete, ident)
            return {'ok': True}

        @app.post('/api/routines/{ident}/duplicate')
        async def routine_duplicate(ident: str): return await routine_call(routines.duplicate, ident)

        @app.post('/api/routines/{ident}/run')
        async def routine_run(ident: str, data: dict):
            if data.get('confirm') is not True: raise HTTPException(400, 'Conferma necessaria')
            try: return {'id': await routines.start(ident, confirmed=True)}
            except ValueError as exc: raise HTTPException(400, str(exc)) from None

        @app.get('/api/routine-runs')
        async def routine_runs(routine_id: str = ''):
            items = await routine_call(routines.executions)
            return [item for item in items if not routine_id or item['routine_id'] == routine_id]

        @app.post('/api/routine-runs/{ident}/cancel')
        async def routine_cancel(ident: str): return {'ok': routines.cancel(ident)}

    if timers is not None:
        @app.get('/api/timers')
        async def list_timers(): return timers.list()

        @app.post('/api/timers')
        async def create_timer(data: dict):
            try: return timers.create(data.get('seconds'), data.get('name',''), data.get('message',''))
            except (TypeError, ValueError) as exc: raise HTTPException(400,str(exc)) from None

        @app.post('/api/timers/{ident}/association')
        async def associate_timer(ident: str, data: dict):
            if data.get('confirm') is not True: raise HTTPException(400,'Conferma esplicita necessaria')
            try:
                timers.associate(ident, data.get('binding'), confirmed=True)
                return {'ok': True}
            except (TypeError, ValueError, KeyError) as exc: raise HTTPException(400,str(exc)) from None

        @app.post('/api/timers/{ident}/{operation}')
        async def change_timer(ident: str, operation: str, data: dict):
            try: return timers.change(ident,operation,data.get('seconds',0))
            except (TypeError, ValueError) as exc: raise HTTPException(400,str(exc)) from None

    if clipboard is not None:
        if not clipboard_token:
            raise ValueError('Serve un token per la UI clipboard.')
        register_clipboard_routes(app, clipboard, clipboard_token)

    if finance is not None:
        if not finance_token:
            raise ValueError('Serve un token per la UI Finance.')
        register_finance_routes(app, finance, finance_token)

    if home_state is not None:
        @app.get('/api/home/events')
        async def home_events(request: Request):
            origin = request.headers.get('origin')
            if ((origin and origin != str(request.base_url).rstrip('/'))
                    or request.headers.get('sec-fetch-site') not in {None, 'none', 'same-origin'}):
                raise HTTPException(403, 'Origine non consentita')
            if home_state.client_count >= MAX_HOME_CLIENTS:
                raise HTTPException(503, 'Troppe connessioni alla Home')
            return StreamingResponse(home_state.stream(), media_type='text/event-stream',
                                     headers={'X-Accel-Buffering': 'no'})

    app.mount('/',StaticFiles(directory=ROOT/'web',html=True),name='productivity')
    return app


class Embedded(uvicorn.Server):
    @contextmanager
    def capture_signals(self): yield


class Productivity:
    def __init__(self, routines=None, *, home_state=None):
        self.routines = routines
        self.home_state = home_state
        self.timers = None
        self.clipboard = None
        self.finance = None
        self.finance_token = token_urlsafe(32)
        self.clipboard_token = token_urlsafe(32)
        self.store=Store(os.getenv('NEO_PRODUCTIVITY_DB','data/productivity.sqlite3'),os.getenv('NEO_TIMEZONE','Europe/Rome'))
        self.gmail=Gmail(os.getenv('NEO_GMAIL_TOKEN','data/gmail_token.json'))
        self.port=int(os.getenv('NEO_PRODUCTIVITY_PORT','8766'))
        self.cloud_mail=os.getenv('NEO_EMAIL_LLM_ACCESS','false').lower() in ('true','1','yes')
        self.voice=os.getenv('NEO_REMINDER_VOICE','true').lower() in ('true','1','yes')
        self.task=self.scheduler=self.mail_task=None
        self.mail_poll=int(os.getenv('NEO_EMAIL_POLL_SECONDS','60'))
    async def open(self, section='calendar', *, chart=None, range_=None, isin=None):
        fragment = f'clipboard/{self.clipboard_token}' if section == 'clipboard' else section
        if section == 'finance':
            fragment = f'finance/{self.finance_token}'
            options = {name: value for name, value in (('chart', chart), ('range', range_), ('isin', isin)) if value}
            if options:
                fragment += '?' + urlencode(options)
        url=f'http://127.0.0.1:{self.port}/#{fragment}'
        opened=await asyncio.to_thread(webbrowser.open,url)
        return {'ok':True,'url':url.split('/#')[0] + '/#' + section,'browser_requested':opened}
    async def start(self, voice_callback=None):
        self.server=Embedded(uvicorn.Config(make_app(self.store,self.gmail,self.routines,self.timers,self.clipboard,self.clipboard_token,
                            finance=self.finance,finance_token=self.finance_token,home_state=self.home_state),host='127.0.0.1',port=self.port,log_level='warning',access_log=False,timeout_graceful_shutdown=3))
        self.task=asyncio.create_task(self.server.serve())
        for _ in range(100):
            if self.server.started: break
            if self.task.done(): await self.task; raise RuntimeError('Avvio Productivity fallito')
            await asyncio.sleep(.05)
        else: raise RuntimeError('Timeout avvio Productivity')
        self.scheduler=asyncio.create_task(self._loop(voice_callback))
        if self.mail_poll>0: self.mail_task=asyncio.create_task(self._mail_loop())
    async def _loop(self, callback):
        while True:
            try:
                await asyncio.to_thread(self.store.tick)
                if self.voice and callback:
                    pending=await asyncio.to_thread(self.store.notifications,True)
                    if pending: await callback(pending[0])
            except Exception as e: LOG.warning('Scheduler: %s',type(e).__name__)
            await asyncio.sleep(2)
    async def _mail_loop(self):
        while True:
            try:
                if self.gmail.token.exists():
                    ids=await asyncio.to_thread(self.gmail.unread_ids)
                    await asyncio.to_thread(self.store.record_mail,ids)
            except Exception as e: LOG.warning('Monitor Gmail: %s',type(e).__name__)
            await asyncio.sleep(max(30,self.mail_poll))
    async def stop(self):
        if self.mail_task:
            self.mail_task.cancel(); await asyncio.gather(self.mail_task,return_exceptions=True)
        if self.scheduler:
            self.scheduler.cancel(); await asyncio.gather(self.scheduler,return_exceptions=True)
        if self.task:
            self.server.should_exit=True; await asyncio.gather(self.task,return_exceptions=True)
