import asyncio
import os
from contextlib import contextmanager
from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware
import uvicorn
from .catalog import ROOT

def make_app(manager, dist=None):
    dist=dist or ROOT/'frontend'/'dist'
    app=FastAPI(docs_url=None,redoc_url=None,openapi_url=None)
    app.add_middleware(TrustedHostMiddleware,allowed_hosts=['127.0.0.1','localhost'])
    @app.get('/api/config')
    async def config():
        port = int(os.getenv('NEO_PRODUCTIVITY_PORT', '8766'))
        return {'productivity_port': port if 1 <= port <= 65535 else 8766}
    @app.get('/api/state')
    async def state(): return manager.snapshot()
    @app.get('/api/catalog')
    async def catalog(q:str=''): return await asyncio.to_thread(manager.catalog.search, q, 100)
    @app.websocket('/ws')
    async def websocket(ws:WebSocket):
        host=ws.headers.get('host',''); origin=ws.headers.get('origin','')
        if origin!=f'http://{host}' or host.split(':')[0] not in ('127.0.0.1','localhost'):
            await ws.close(code=1008); return
        await ws.accept(); last=-1
        try:
            while True:
                if manager.revision!=last:
                    await ws.send_json(manager.snapshot()); last=manager.revision
                try:
                    msg=await asyncio.wait_for(ws.receive(),timeout=.15)
                    if msg['type']=='websocket.disconnect': break
                except TimeoutError: pass
        except (WebSocketDisconnect,RuntimeError): pass
    app.mount('/models',StaticFiles(directory=manager.catalog.root),name='models')
    app.mount('/',StaticFiles(directory=dist,html=True),name='frontend')
    return app

class EmbeddedUvicorn(uvicorn.Server):
    @contextmanager
    def capture_signals(self):
        # The parent NEO entrypoint owns Ctrl+C and shutdown.
        yield

class LocalServer:
    def __init__(self,manager,port=8765):
        self.port=port; self.manager=manager; self.task=None
    async def start(self):
        if not (ROOT/'frontend'/'dist'/'index.html').exists(): raise RuntimeError('Frontend mancante: cd frontend && npm install && npm run build')
        self.server=EmbeddedUvicorn(uvicorn.Config(make_app(self.manager),host='127.0.0.1',port=self.port,log_level='warning',ws='websockets',timeout_graceful_shutdown=3))
        self.task=asyncio.create_task(self.server.serve())
        for _ in range(100):
            if self.server.started: return
            if self.task.done(): await self.task; raise RuntimeError('Avvio renderer fallito')
            await asyncio.sleep(.05)
        raise RuntimeError('Timeout avvio renderer')
    async def stop(self):
        if self.task:
            self.server.should_exit=True
            await asyncio.gather(self.task,return_exceptions=True)
