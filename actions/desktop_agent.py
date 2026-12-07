"""Run with python -m actions.desktop_agent from the interactive Linux session."""
import asyncio
import json
import os
from pathlib import Path
import re
from secrets import compare_digest, token_urlsafe
import subprocess
import tempfile

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from actions.desktop_documents import write_docx
from actions.desktop_protocol import PORT, ROOT_NAMES, read_token, token_file
from actions.local_executor import LocalExecutor
from clipboard.content import HARD_LIMIT
from clipboard.desktop import DesktopClipboard
from tools.desktop_tools import desktop_tools

FOLDERS = {
    'documents': ('DOCUMENTS', 'Documenti', 'Documents'),
    'desktop': ('DESKTOP', 'Scrivania', 'Desktop'),
    'downloads': ('DOWNLOAD', 'Scaricati', 'Downloads'),
}


def desktop_roots():
    home = Path.home()
    roots = {}
    for alias in ROOT_NAMES:
        key, *defaults = FOLDERS[alias]
        try:
            value = subprocess.run(['xdg-user-dir', key], check=True, capture_output=True,
                                   text=True, timeout=2).stdout.strip()
            candidate = Path(value)
            if candidate.is_absolute() and candidate.is_dir() and candidate.resolve() not in {home.resolve(), Path("/")}:
                roots[alias] = candidate.resolve()
                continue
        except (OSError, subprocess.SubprocessError):
            pass
        for name in defaults:
            if (home / name).is_dir():
                roots[alias] = (home / name).resolve()
                break
    return roots


def ensure_token(path):
    try:
        return read_token(path)
    except FileNotFoundError:
        path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w') as temp:
        temp.write(token_urlsafe(32))
        temp.flush()
        try:
            os.link(temp.name, path)
        except FileExistsError:
            pass
    return read_token(path)


class DesktopActions:
    def __init__(self, roots, launcher=None):
        self.roots = roots
        self.launcher = launcher or LocalExecutor()

    def _path(self, root, path):
        base = self.roots.get(root)
        if base is None:
            raise ValueError('Cartella principale non disponibile.')
        relative = Path(path)
        if relative.is_absolute() or any(part.startswith('.') for part in relative.parts):
            raise ValueError('Usa un percorso relativo, senza cartelle nascoste o risalite.')
        target = base
        for part in relative.parts:
            target /= part
            if target.is_symlink():
                raise ValueError('I collegamenti simbolici non sono supportati.')
        return target

    async def open_app(self, application):
        return await self.launcher.execute('open_application', {'application': application})

    async def open_folder(self, root, path='.'):
        target = await asyncio.to_thread(self._folder, root, path)
        proc = await asyncio.create_subprocess_exec('xdg-open', str(target),
                                                   stdout=asyncio.subprocess.DEVNULL,
                                                   stderr=asyncio.subprocess.DEVNULL)
        asyncio.create_task(proc.wait())
        return {'folder': str(target), 'status': 'launch_requested'}

    def _folder(self, root, path):
        target = self._path(root, path)
        if not target.is_dir():
            raise ValueError('Cartella non trovata.')
        return target

    def list_folder(self, root, path='.'):
        folder = self._folder(root, path)
        entries = []
        with os.scandir(folder) as candidates:
            for entry in candidates:
                if entry.name.startswith('.') or entry.is_symlink():
                    continue
                entries.append({'name': entry.name,
                                'kind': 'folder' if entry.is_dir(follow_symlinks=False) else 'file'})
                if len(entries) > 100:
                    break
        return {'folder': str(folder), 'entries': sorted(entries[:100], key=lambda item: item['name'].casefold()),
                'truncated': len(entries) > 100}

    def write_document(self, root, path, content):
        target = self._path(root, path)
        extension = target.suffix.lower()
        if extension not in {'.docx', '.txt', '.md'}:
            raise ValueError('Sono supportati documenti .docx, .txt e .md.')
        if not target.parent.is_dir():
            raise ValueError('La cartella del documento non esiste.')
        if re.search(r'[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]', content):
            raise ValueError('Il testo contiene caratteri non validi.')
        with tempfile.NamedTemporaryFile(dir=target.parent) as temp:
            if extension == '.docx':
                write_docx(temp, content)
            else:
                temp.write(content.encode('utf-8'))
            temp.flush()
            os.fsync(temp.fileno())
            try:
                os.link(temp.name, target)
            except FileExistsError:
                raise ValueError('Esiste già un file con questo nome.') from None
        return {'path': str(target), 'format': extension[1:]}


def make_app(token, actions, clipboard=None):
    app = FastAPI(openapi_url=None)
    handlers = {
        'desktop_open_app': actions.open_app,
        'desktop_open_folder': actions.open_folder,
        'desktop_list_folder': actions.list_folder,
        'desktop_write_document': actions.write_document,
    }
    registry = {tool.name: tool for tool in desktop_tools(handlers.__getitem__)}

    def authorized(request):
        return compare_digest(request.headers.get('authorization', '').encode(), f'Bearer {token}'.encode())

    if clipboard is not None:
        @app.post('/v1/clipboard')
        async def exchange_clipboard(request: Request):
            headers = {'Cache-Control': 'no-store'}
            if not authorized(request):
                return JSONResponse({'ok': False}, status_code=401, headers=headers)
            body = bytearray()
            async for chunk in request.stream():
                if len(body) + len(chunk) > 80000:
                    return JSONResponse({'ok': False}, status_code=413, headers=headers)
                body.extend(chunk)
            try:
                payload = json.loads(body)
                if not isinstance(payload, dict) or set(payload) - {'limit', 'text', 'expected', 'known'}:
                    raise ValueError
                limit = payload.get('limit')
                if type(limit) is not int or not 1 <= limit <= HARD_LIMIT:
                    raise ValueError
                if 'known' in payload and not isinstance(payload['known'], str):
                    raise ValueError
                if 'text' in payload and (not isinstance(payload['text'], str)
                        or not isinstance(payload.get('expected'), str)):
                    raise ValueError
            except (ValueError, RecursionError):
                return JSONResponse({'ok': False}, status_code=400, headers=headers)
            try:
                snapshot = await clipboard.exchange(**payload)
            except ValueError:
                return JSONResponse({'ok': False}, status_code=409, headers=headers)
            except (OSError, TimeoutError):
                return JSONResponse({'ok': False}, status_code=503, headers=headers)
            return JSONResponse(snapshot, headers=headers)

    @app.post('/v1/actions/{action}')
    async def run_action(action: str, request: Request):
        if not authorized(request):
            return JSONResponse({'ok': False}, status_code=401)
        tool = registry.get(action)
        if tool is None:
            return JSONResponse({'ok': False}, status_code=404)
        body = bytearray()
        async for chunk in request.stream():
            if len(body) + len(chunk) > 80000:
                return JSONResponse({'ok': False}, status_code=413)
            body.extend(chunk)
        try:
            args = tool.validate(json.loads(body))
        except (ValueError, TypeError, RecursionError):
            return JSONResponse({'ok': False}, status_code=400)
        try:
            if action in {'desktop_open_app', 'desktop_open_folder'}:
                result = await tool.handler(**args)
            else:
                result = await asyncio.to_thread(tool.handler, **args)
        except ValueError as exc:
            return {'ok': False, 'error': str(exc)}
        except (OSError, UnicodeError):
            return {'ok': False, 'error': 'Impossibile completare l’operazione sul PC.'}
        return {'ok': True, **result}

    return app


def main():
    import uvicorn
    token = ensure_token(token_file())
    clipboard = DesktopClipboard() if os.getenv('NEO_CLIPBOARD_ALLOW', '').lower() in {'1', 'yes', 'true'} else None
    host = os.getenv('NEO_DESKTOP_BIND', '127.0.0.1')
    cert, key = os.getenv('NEO_DESKTOP_SSL_CERT'), os.getenv('NEO_DESKTOP_SSL_KEY')
    if bool(cert) != bool(key) or (host not in {'localhost', '127.0.0.1', '::1'} and not cert):
        raise SystemExit('Per esporre l’agente fuori da loopback servono certificato e chiave TLS.')
    app = make_app(token, DesktopActions(desktop_roots()), clipboard)
    uvicorn.run(app, host=host, port=int(os.getenv('NEO_DESKTOP_PORT', PORT)),
                ssl_certfile=cert, ssl_keyfile=key, access_log=False)


if __name__ == '__main__':
    main()
