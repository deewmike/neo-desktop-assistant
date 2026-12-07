"""Synchronize text using NEO's authenticated desktop HTTP connection."""
import asyncio
import json
import logging
import os
import re
import sqlite3
import ssl
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import httpx

from actions.desktop_protocol import PORT, read_token, token_file, validate_desktop_url
from .content import HARD_LIMIT, allowed
from .store import ClipboardStore

LOG = logging.getLogger('Clipboard')


@dataclass
class Device:
    url: str
    token: Path
    mode: str = 'off'
    cloud: bool = False
    online: bool = False
    revision: str | None = None
    current: dict | None = None
    skip_persistent_snapshot: bool = False
    private: list = field(default_factory=list)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)


def bounded_env(name, default, low, high):
    value = int(os.getenv(name, str(default)))
    if not low <= value <= high:
        raise ValueError(f'{name} fuori intervallo')
    return value


class ClipboardService:
    def __init__(self, devices, store, limit=HARD_LIMIT, interval=2.0, transport=None, zone='Europe/Rome', verify=True):
        self.devices, self.store, self.limit = devices, store, limit
        self.interval, self.zone = interval, ZoneInfo(zone)
        self.client = httpx.AsyncClient(trust_env=False, timeout=5, transport=transport, verify=verify)
        self.task = None
        self.wake = asyncio.Event()

    @classmethod
    def from_env(cls):
        default_url = os.getenv('NEO_DESKTOP_URL') or f'http://127.0.0.1:{os.getenv("NEO_DESKTOP_PORT", PORT)}'
        devices = {'local': Device(validate_desktop_url(default_url), token_file())}
        configured = json.loads(os.getenv('NEO_CLIPBOARD_DEVICES', '{}'))
        if not isinstance(configured, dict) or len(configured) > 10:
            raise ValueError('Configurazione dispositivi clipboard non valida')
        for ident, spec in configured.items():
            if not re.fullmatch(r'[A-Za-z0-9_-]{1,32}', ident):
                raise ValueError('Identificativo dispositivo non valido')
            devices[ident] = Device(validate_desktop_url(spec['url']), Path(spec['token_file']).expanduser())
        store = ClipboardStore(os.getenv('NEO_CLIPBOARD_DB', 'data/clipboard.sqlite3'),
                               bounded_env('NEO_CLIPBOARD_HISTORY', 50, 1, 200),
                               bounded_env('NEO_CLIPBOARD_RETENTION_DAYS', 7, 1, 365))
        ca = os.getenv('NEO_CLIPBOARD_CA_FILE')
        verify = ssl.create_default_context(cafile=ca) if ca else True
        return cls(devices, store, bounded_env('NEO_CLIPBOARD_MAX_BYTES', HARD_LIMIT, 128, HARD_LIMIT),
                   zone=os.getenv('NEO_TIMEZONE', 'Europe/Rome'), verify=verify)

    def status(self):
        return [{'id': ident, 'mode': d.mode, 'cloud': d.cloud, 'online': d.online}
                for ident, d in self.devices.items()]

    async def configure(self, ident, mode, cloud):
        device = self.devices[ident]
        if mode not in ('off', 'private', 'history') or type(cloud) is not bool:
            raise ValueError('Modalità clipboard non valida.')
        async with device.lock:
            if device.mode != mode:
                if device.mode == 'private' or mode == 'private':
                    device.skip_persistent_snapshot = True
                device.current = None
                device.online = False
                device.private.clear()
                # Suppress the last observed revision when resuming history.
                # A private copy is never promoted into persistent history.
            device.mode, device.cloud = mode, cloud and mode != 'off'
            if mode == 'off':
                device.online = False
        self.wake.set()

    async def start(self):
        if self.task is None:
            self.task = asyncio.create_task(self._monitor())

    async def close(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.task = None
        await self.client.aclose()

    async def _monitor(self):
        next_prune = 0
        while True:
            self.wake.clear()
            if time.monotonic() >= next_prune:
                try:
                    await asyncio.to_thread(self.store.prune)
                except (OSError, sqlite3.Error) as exc:
                    LOG.warning('Pulizia clipboard: %s', type(exc).__name__)
                next_prune = time.monotonic() + 3600
            active = [ident for ident, d in self.devices.items() if d.mode != 'off']
            await asyncio.gather(*(self._poll(ident) for ident in active))
            try:
                await asyncio.wait_for(self.wake.wait(), self.interval if active else 3600)
            except TimeoutError:
                pass

    async def _poll(self, ident):
        device = self.devices[ident]
        async with device.lock:
            if device.mode == 'off':
                return
            try:
                await self._exchange(ident)
            except Exception:
                # The next interval retries; clipboard text never enters logs.
                device.online = False

    async def _exchange(self, ident, text=None):
        device = self.devices[ident]
        payload = {'limit': self.limit}
        if text is not None:
            payload.update(text=text, expected=device.revision)
        elif device.online and device.revision:
            payload['known'] = device.revision
        try:
            token = await asyncio.to_thread(read_token, device.token)
            response = await self.client.post(f'{device.url}/v1/clipboard', json=payload,
                                              headers={'Authorization': f'Bearer {token}'})
            if response.status_code == 409:
                raise ValueError('Gli appunti sono cambiati. Riprova.')
            response.raise_for_status()
            snapshot = response.json()
            revision = snapshot['revision']
            if snapshot.get('unchanged') is True:
                if revision != payload.get('known'):
                    raise ValueError('Risposta clipboard non valida.')
                return device.current
            origin = snapshot['origin']
            value = snapshot['text']
            if not isinstance(revision, str) or not re.fullmatch(r'[a-f0-9]{32}', revision) or origin not in ('user', 'neo'):
                raise ValueError('Risposta clipboard non valida.')
            entry = None
            suppress = device.mode == 'history' and device.skip_persistent_snapshot and text is None
            if allowed(value, self.limit):
                entry = ClipboardStore.entry(ident, value, origin, time.time())
                if revision != device.revision:
                    if device.mode == 'history':
                        if not suppress:
                            await asyncio.to_thread(self.store.save, entry)
                    elif not device.private or device.private[0]['hash'] != entry['hash']:
                        device.private.insert(0, entry)
                        del device.private[self.store.limit:]
                elif device.current:
                    entry = device.current
            if suppress:
                device.skip_persistent_snapshot = False
            device.current, device.revision, device.online = entry, revision, True
            return entry
        except (httpx.HTTPError, OSError, KeyError, TypeError):
            device.online = False
            raise ValueError('Agente clipboard non raggiungibile o non autorizzato.') from None

    @staticmethod
    def _require(device, cloud):
        if device.mode == 'off':
            raise ValueError('Sincronizzazione in pausa.')
        if cloud and not device.cloud:
            raise ValueError('Consenti l’uso degli appunti da parte del modello nel pannello Smart Clipboard.')

    async def get(self, ident, *, cloud=False):
        device = self.devices[ident]
        async with device.lock:
            self._require(device, cloud)
            item = await self._exchange(ident)
            return {**item, 'revision': device.revision} if item else None

    async def _history(self, ident):
        device = self.devices[ident]
        if device.mode == 'private':
            return [x for x in device.private if x['timestamp'] >= time.time() - self.store.days * 86400]
        return await asyncio.to_thread(self.store.history, ident)

    async def history(self, ident, query='', day='', kind='', limit=50, *, cloud=False):
        device = self.devices[ident]
        async with device.lock:
            if cloud:
                self._require(device, cloud)
                if not query and not day:
                    # Include a recent copy even if it happened between polls.
                    try:
                        await self._exchange(ident)
                    except ValueError:
                        pass  # The existing history remains available offline.
            if day:
                day = datetime.fromisoformat(day).date().isoformat()
            items = await self._history(ident)
            return [x for x in items if query.casefold() in x['text'].casefold()
                    and (not day or datetime.fromtimestamp(x['timestamp'], self.zone).date().isoformat() == day)
                    and (not kind or kind == x['kind'])][:limit]

    async def write(self, ident, text=None, *, restore=None, undo=False, cloud=False, expected=None):
        device = self.devices[ident]
        async with device.lock:
            self._require(device, cloud)
            current = await self._exchange(ident)
            if expected is not None and device.revision != expected:
                raise ValueError('Gli appunti sono cambiati durante la richiesta. Riprova.')
            if restore or undo:
                items = await self._history(ident)
                if undo:
                    items = [item for item in items if current is None or item['hash'] != current['hash']]
                else:
                    items = [item for item in items if item['id'] == restore]
                if not items:
                    raise ValueError('Nessun elemento da ripristinare.')
                text = items[0]['text']
            if not allowed(text, self.limit):
                raise ValueError('Contenuto non consentito o troppo grande.')
            await self._exchange(ident, text)

    async def delete(self, ident, item=None):
        device = self.devices[ident]
        async with device.lock:
            if device.mode == 'private':
                device.private[:] = [x for x in device.private if item and x['id'] != item]
            else:
                await asyncio.to_thread(self.store.delete, ident, item)
