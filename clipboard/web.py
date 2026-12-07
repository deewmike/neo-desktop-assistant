"""Clipboard endpoints mounted on the existing local Productivity app."""
from secrets import compare_digest

from fastapi import HTTPException, Request


def register_clipboard_routes(app, clipboard, token):
    def authorize(request):
        if not compare_digest(request.headers.get('authorization', '').encode(), f'Bearer {token}'.encode()):
            raise HTTPException(401, 'Open Smart Clipboard from NEO with /clipboard.')

    def confirmed(data):
        if data.get('confirm') is not True:
            raise HTTPException(400, 'Confirmation required.')

    async def run(fn, device, *args, **kwargs):
        if device not in clipboard.devices:
            raise HTTPException(404, 'Unknown device.')
        try:
            return await fn(device, *args, **kwargs)
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from None

    @app.get('/api/clipboard')
    async def status(request: Request):
        authorize(request)
        return clipboard.status()

    @app.get('/api/clipboard/{device}')
    async def history(request: Request, device: str, q: str = ''):
        authorize(request)
        if len(q) > 150:
            raise HTTPException(400, 'Search is too long.')
        return await run(clipboard.history, device, q, limit=200)

    @app.post('/api/clipboard/{device}/mode')
    async def mode(request: Request, device: str, data: dict):
        authorize(request)
        await run(clipboard.configure, device, data.get('mode'), data.get('cloud', False))
        return {'ok': True}

    @app.post('/api/clipboard/{device}/{ident}/restore')
    async def restore(request: Request, device: str, ident: str, data: dict):
        authorize(request)
        confirmed(data)
        await run(clipboard.write, device, restore=ident)
        return {'ok': True}

    @app.delete('/api/clipboard/{device}')
    async def clear(request: Request, device: str, data: dict):
        authorize(request)
        confirmed(data)
        await run(clipboard.delete, device)
        return {'ok': True}

    @app.delete('/api/clipboard/{device}/{ident}')
    async def delete(request: Request, device: str, ident: str, data: dict):
        authorize(request)
        confirmed(data)
        await run(clipboard.delete, device, ident)
        return {'ok': True}
