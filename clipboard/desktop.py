"""Text clipboard access inside the desktop agent's graphical session."""
import asyncio
import os
import shutil
import time
from uuid import uuid4

from .content import HARD_LIMIT, allowed, digest


class LinuxClipboard:
    def __init__(self):
        if os.getenv('WAYLAND_DISPLAY') and shutil.which('wl-paste') and shutil.which('wl-copy'):
            self.reader = ('wl-paste', '--no-newline', '--type', 'text')
            self.writer = ('wl-copy', '--type', 'text/plain;charset=utf-8')
        elif os.getenv('DISPLAY') and shutil.which('xclip'):
            self.reader = ('xclip', '-selection', 'clipboard', '-out')
            self.writer = ('xclip', '-selection', 'clipboard', '-in')
        else:
            raise OSError('Clipboard Linux non disponibile nella sessione grafica.')

    async def read(self):
        process = await asyncio.create_subprocess_exec(*self.reader, stdout=asyncio.subprocess.PIPE,
                                                       stderr=asyncio.subprocess.DEVNULL)
        try:
            async with asyncio.timeout(2):
                result = await process.stdout.readexactly(HARD_LIMIT + 1)
        except asyncio.IncompleteReadError as exc:
            result = exc.partial
        finally:
            if process.returncode is None and not process.stdout.at_eof():
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                # Drain a potentially full pipe before waiting for exit.
                await process.communicate()
            else:
                await process.wait()
        if process.returncode or len(result) > HARD_LIMIT:
            return None
        try:
            return result.decode('utf-8')
        except UnicodeError:
            return None

    async def write(self, text):
        process = await asyncio.create_subprocess_exec(*self.writer, stdin=asyncio.subprocess.PIPE,
                                                       stdout=asyncio.subprocess.DEVNULL,
                                                       stderr=asyncio.subprocess.DEVNULL)
        try:
            await asyncio.wait_for(process.communicate(text.encode('utf-8')), 2)
        finally:
            if process.returncode is None:
                try:
                    process.kill()
                except ProcessLookupError:
                    pass
                await process.wait()
        if process.returncode:
            raise OSError('Scrittura clipboard non riuscita.')


class DesktopClipboard:
    def __init__(self, backend=None):
        self.backend = backend
        self.lock = asyncio.Lock()
        self.fingerprint = None
        self.revision = uuid4().hex
        self.origin = 'user'
        self.timestamp = time.time()

    async def _read(self):
        if self.backend is None:
            self.backend = LinuxClipboard()
        text = await self.backend.read()
        # Never return the digest or the contents of rejected data.
        fingerprint = digest(text) if text is not None else None
        if fingerprint != self.fingerprint:
            self.fingerprint = fingerprint
            self.revision = uuid4().hex
            self.origin = 'user'
            self.timestamp = time.time()
        return text

    def _snapshot(self, text, limit):
        return {'revision': self.revision, 'origin': self.origin, 'text': text if allowed(text, limit) else None,
                'timestamp': self.timestamp}

    async def exchange(self, limit, text=None, expected=None, known=None):
        async with self.lock:
            current = await self._read()
            if text is None and known == self.revision:
                return {'unchanged': True, 'revision': self.revision}
            if text is not None:
                if expected != self.revision:
                    raise ValueError('Gli appunti sono cambiati. Riprova.')
                if not allowed(text, limit):
                    raise ValueError('Contenuto non consentito o troppo grande.')
                if text != current:
                    await self.backend.write(text)
                    if await self._read() != text:
                        raise ValueError('Scrittura non verificata. Riprova.')
                    self.origin = 'neo'
                current = text
            return self._snapshot(current, limit)
