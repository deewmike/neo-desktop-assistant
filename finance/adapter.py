"""Private, read-only HTTP transport to the pinned Trade Republic sidecar."""
import asyncio
import json
import os
import re
import stat
from hashlib import sha256
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlsplit

import httpx

READS = frozenset({
    ('GET', '/neo-finance/status'), ('GET', '/api/portfolio'),
    ('GET', '/api/accounts'), ('GET', '/api/transactions'),
    ('GET', '/api/interests'), ('GET', '/api/orders'), ('GET', '/api/price-alarms'),
    ('POST', '/api/accounts-history'), ('POST', '/api/search-instruments'),
    ('POST', '/api/instrument-history'), ('POST', '/api/instrument'),
})
MARKER = 'read-only-v1'
RANGES = ('1d', '5d', '1m', '1y', 'max')
KINDS = ('stock', 'fund', 'bond', 'crypto', 'derivative', 'privateFund', 'mutualFund')
ISIN = re.compile(r'[A-Z0-9]{12}')

MESSAGES = {
    'disabled': 'Finance non è abilitato.',
    'disconnected': 'La consultazione locale di Finance è sospesa.',
    'key_missing': 'Chiave locale Finance mancante o con permessi non validi. Avvia il servizio e completa il login manuale.',
    'unauthorized': 'La chiave locale Finance non è riconosciuta.',
    'expired': 'La sessione Trade Republic è scaduta. Ricollega il servizio dal terminale.',
    'offline': 'Il servizio Trade Republic locale non è raggiungibile.',
    'timeout': 'Trade Republic non ha risposto entro il tempo previsto.',
    'rate_limited': 'Trade Republic ha limitato le richieste. Riprova più tardi.',
    'incompatible': 'Il servizio locale non è la versione read-only prevista da NEO.',
    'invalid': 'Trade Republic ha restituito dati assenti o di formato non supportato.',
    'parameters': 'I parametri della consultazione Finance non sono validi.',
    'forbidden': 'Finance consente soltanto operazioni di consultazione.',
}


class FinanceError(Exception):
    def __init__(self, code):
        self.code = code
        super().__init__(MESSAGES[code])


def enabled(name):
    return os.getenv(name, '').strip().lower() in {'true', '1', 'yes', 'on'}


def private_key(path):
    if path is None:
        raise FinanceError('key_missing')
    try:
        # Open first so the same descriptor is used for permission and content checks.
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'r',
                       encoding='ascii') as handle:
            info = os.fstat(handle.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
                raise FinanceError('key_missing')
            key = handle.read(100).strip()
    except (OSError, ValueError):
        raise FinanceError('key_missing') from None
    if not re.fullmatch(r'[A-Za-z0-9_-]{32,80}', key):
        raise FinanceError('key_missing')
    return key


def check_body(path, body):
    if path == '/api/accounts-history':
        valid = body.keys() == {'range'} and body['range'] in RANGES
    elif path == '/api/search-instruments':
        valid = (body.keys() == {'query', 'value'} and body['value'] in KINDS
                 and isinstance(body['query'], str) and 1 <= len(body['query'].strip()) <= 100
                 and body['query'].isprintable())
    elif path in {'/api/instrument', '/api/instrument-history'}:
        valid = (body.keys() == ({'id', 'range'} if path.endswith('-history') else {'id'})
                 and isinstance(body['id'], str) and ISIN.fullmatch(body['id'])
                 and ('range' not in body or body['range'] in RANGES))
    else:
        valid = not body
    if not valid:
        raise FinanceError('parameters')


class TradeRepublicAdapter:
    def __init__(self, base_url, key_file, *, timeout=10, transport=None):
        url = urlsplit(base_url)
        if (url.scheme != 'http' or url.hostname not in {'127.0.0.1', '::1'}
                or url.username is not None or url.password is not None or url.path not in {'', '/'}
                or url.query or url.fragment or not url.port):
            raise ValueError('Finance richiede un indirizzo HTTP loopback con porta esplicita')
        if not 0 < timeout <= 120:
            raise ValueError('Timeout Finance non valido')
        self.key_file = Path(key_file).expanduser() if key_file else None
        self.timeout = timeout
        self.client = httpx.AsyncClient(base_url=base_url, timeout=timeout, trust_env=False,
                                        follow_redirects=False, transport=transport,
                                        limits=httpx.Limits(max_connections=8, max_keepalive_connections=4))

    def credential_id(self):
        return sha256(private_key(self.key_file).encode('ascii')).digest()

    async def read(self, method, path, body=None):
        if (method, path) not in READS:
            raise FinanceError('forbidden')
        if body is not None and not isinstance(body, dict):
            raise FinanceError('parameters')
        check_body(path, body or {})
        key = private_key(self.key_file)
        try:
            async with asyncio.timeout(self.timeout):
                for attempt in range(2 if method == 'GET' else 1):
                    try:
                        return await self._request(method, path, body, key)
                    except (httpx.ConnectError, httpx.RemoteProtocolError):
                        if attempt or method != 'GET':
                            raise FinanceError('offline') from None
                        await asyncio.sleep(.1)
        except (TimeoutError, httpx.TimeoutException):
            raise FinanceError('timeout') from None
        except httpx.RequestError:
            raise FinanceError('offline') from None

    async def _request(self, method, path, body, key):
        # A misconfigured service should never receive our credential.
        async with self.client.stream('GET', '/neo-finance/status') as probe:
            if probe.headers.get('X-NEO-Finance') != MARKER or probe.status_code != 401:
                raise FinanceError('incompatible')
        async with self.client.stream(method, path, json=body, headers={'X-API-Key': key}) as response:
            if response.headers.get('X-NEO-Finance') != MARKER:
                raise FinanceError('incompatible')
            errors = {401: 'unauthorized', 403: 'unauthorized', 410: 'expired', 429: 'rate_limited',
                      503: 'offline', 504: 'timeout'}
            if response.status_code != 200:
                raise FinanceError(errors.get(response.status_code, 'invalid'))
            raw = bytearray()
            async for chunk in response.aiter_bytes(chunk_size=65536):
                raw.extend(chunk)
                if len(raw) > 4 * 1024 * 1024:
                    raise FinanceError('invalid')
            try:
                return json.loads(raw, parse_float=Decimal)
            except (ValueError, RecursionError):
                raise FinanceError('invalid') from None

    async def close(self):
        await self.client.aclose()
