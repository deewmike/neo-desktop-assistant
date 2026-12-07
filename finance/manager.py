import asyncio
import os
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import analytics, models
from .adapter import FinanceError, TradeRepublicAdapter, enabled
from .cache import SnapshotCache


class FinanceManager:
    """Coordinates normalized broker reads without a persistent account store."""

    def __init__(self, adapter, *, ttl=60, market_ttl=300, zone='Europe/Rome',
                 cloud_available=False, voice=False):
        if not (0 <= ttl <= 3600 and 0 <= market_ttl <= 3600):
            raise ValueError('TTL Finance non valido')
        ZoneInfo(zone)
        self.adapter = adapter
        self.ttl, self.market_ttl, self.zone = ttl, market_ttl, zone
        self.cloud_available, self.voice = cloud_available, voice
        self.local = self.cloud = False
        self.consent_epoch = 0
        self.credential_id = None
        self.cache = SnapshotCache()

    @classmethod
    def from_env(cls):
        if not enabled('NEO_FINANCE_ENABLED'):
            return None
        state = os.getenv('NEO_FINANCE_HOME') or Path(
            os.getenv('XDG_STATE_HOME') or Path.home() / '.local/state') / 'neo-finance'
        ttl = float(os.getenv('NEO_FINANCE_CACHE_TTL', '60'))
        market_ttl = float(os.getenv('NEO_FINANCE_MARKET_TTL', '300'))
        zone = os.getenv('NEO_TIMEZONE', 'Europe/Rome')
        if not (0 <= ttl <= 3600 and 0 <= market_ttl <= 3600):
            raise ValueError('TTL Finance non valido')
        ZoneInfo(zone)
        adapter = TradeRepublicAdapter(
            os.getenv('NEO_FINANCE_BASE_URL', 'http://127.0.0.1:8000'),
            os.getenv('NEO_FINANCE_API_KEY_FILE') or Path(state) / 'data/api.key',
            timeout=float(os.getenv('NEO_FINANCE_TIMEOUT', '10')))
        return cls(adapter, ttl=ttl, market_ttl=market_ttl, zone=zone,
                   cloud_available=enabled('NEO_FINANCE_LLM_ACCESS'), voice=enabled('NEO_FINANCE_VOICE_ENABLED'))

    def privacy(self, *, local, cloud):
        if type(local) is not bool or type(cloud) is not bool or (cloud and not (local and self.cloud_available)):
            raise FinanceError('parameters')
        if self.local != local or self.cloud != cloud:
            self.consent_epoch += 1
        self.local, self.cloud = local, cloud
        if not local:
            self.credential_id = None
            self.cache.clear()
        return self.settings()

    def settings(self):
        return {'local': self.local, 'cloud': self.cloud, 'cloud_available': self.cloud_available,
                'voice': self.voice}

    def check_local(self):
        if not self.local:
            raise FinanceError('disconnected')
        try:
            current_id = self.adapter.credential_id()
        except FinanceError:
            self.credential_id = None
            self.cache.clear()
            raise
        if current_id != self.credential_id:
            self.credential_id = current_id
            self.cache.clear()
        return current_id

    async def status(self):
        if not self.local:
            return {**self.settings(), 'state': 'disconnected'}
        generation = self.consent_epoch
        try:
            self.check_local()
            result = await self.adapter.read('GET', '/neo-finance/status')
            state = result.get('state') if isinstance(result, dict) else None
            if state not in {'connected', 'expired'}:
                state = 'invalid'
        except FinanceError as exc:
            state = exc.code
        if generation != self.consent_epoch:
            state = 'disconnected' if not self.local else 'unknown'
        elif state in {'expired', 'unauthorized', 'key_missing', 'incompatible'}:
            self.cache.clear()
        return {**self.settings(), 'state': state}

    async def _read(self, path, normalize, *, body=None, refresh=False, market=False):
        credential = self.check_local()
        key = (path, tuple(sorted((body or {}).items())))

        async def fetch():
            try:
                raw = await self.adapter.read('POST' if body is not None else 'GET', path, body)
                return normalize(raw)
            except FinanceError as exc:
                if exc.code in {'expired', 'unauthorized', 'key_missing', 'incompatible'}:
                    # Clear previous snapshots without cancelling the task reporting this error.
                    self.cache.entries.clear()
                raise
        result = await self.cache.get(key, self.market_ttl if market else self.ttl, fetch, refresh=refresh)
        if self.check_local() != credential:
            raise FinanceError('disconnected')
        return result

    async def accounts(self, refresh=False):
        return await self._read('/api/accounts', models.account_data, refresh=refresh)

    async def holdings(self, refresh=False):
        credential = self.check_local()
        async def fetch():
            # The broker's portfolio can omit accounts whose data did not load.
            accounts = await self.accounts()
            raw = await self.adapter.read('GET', '/api/portfolio')
            positions, missing = models.portfolio(raw, accounts['data'][1])
            positions = await self._value_open_positions(positions, refresh)
            return positions, missing, accounts['data'][0]
        result = await self.cache.get(('/api/portfolio', ()), self.ttl, fetch, refresh=refresh)
        if self.check_local() != credential:
            raise FinanceError('disconnected')
        return result

    async def summary(self, refresh=False):
        snap = await self.holdings(refresh)
        positions, missing, cash = snap['data']
        data = analytics.snapshot(cash, positions, missing)
        data['positions'] = positions[:100]
        return {**snap, 'data': data}

    async def transactions(self, period='recent', refresh=False):
        snap = await self._read('/api/transactions', models.transactions, refresh=refresh)
        return {**snap, 'data': analytics.flows(*snap['data'], period, self.zone)}

    async def rate(self, refresh=False):
        return await self._read('/api/interests', models.interest_rate, refresh=refresh)

    async def watchlist(self, kind, refresh=False):
        if kind == 'alerts':
            return await self._read('/api/price-alarms', lambda raw: models.observations(raw, 'alerts'),
                                    refresh=refresh)
        return await self._read('/api/orders', lambda raw: [
            item for value in models.require(raw, dict).values()
            for item in models.observations(value, 'orders')][:30], refresh=refresh)

    async def search(self, query, kind):
        return await self._read('/api/search-instruments', models.instruments,
                                body={'query': query, 'value': kind}, market=True)

    async def _instrument_details(self, isin):
        return await self._read('/api/instrument', models.instrument_details, body={'id': isin}, market=True)

    async def instrument(self, isin):
        snap = await self._instrument_details(isin)
        return {**snap, 'data': snap['data']['instruments']}

    async def _value_open_positions(self, positions, refresh):
        # Broker reads scale per instrument, so bound concurrent and total lookups.
        targets = list(dict.fromkeys(p['isin'] for p in positions
                                    if p['value'] is None and p['quantity'] and p['isin']))[:12]
        slots = asyncio.Semaphore(4)

        async def quote(isin):
            async with slots:
                details, history = await asyncio.gather(
                    self._instrument_details(isin), self.chart('5d', isin, refresh=refresh),
                    return_exceptions=True)
            for result in (details, history):
                if isinstance(result, FinanceError) and result.code in {'timeout', 'offline', 'rate_limited', 'invalid'}:
                    continue
                if isinstance(result, BaseException):
                    raise result
            if isinstance(details, FinanceError) or isinstance(history, FinanceError):
                return None
            unit = details['data']['quote_currency']
            series = history['data'][0]
            if not unit or (series['currency'] and series['currency'] != unit):
                return None
            now = datetime.now(timezone.utc).isoformat()
            for instant, price in reversed(series['points']):
                if instant <= now and price > 0:
                    return unit, price, instant
            return None

        results = await asyncio.gather(*(quote(isin) for isin in targets))
        quotes = dict(zip(targets, results))
        return [models.value_at_quote(p, quotes[p['isin']])
                if p['value'] is None and p['quantity'] and quotes.get(p['isin']) else p for p in positions]

    async def chart(self, range_, isin=None, refresh=False):
        if isin:
            return await self._read('/api/instrument-history', models.history, market=True,
                                    body={'id': isin, 'range': range_}, refresh=refresh)
        accounts = await self.accounts()
        return await self._read('/api/accounts-history',
                                lambda raw: analytics.history_change(models.history(raw, accounts['data'][1])),
                                body={'range': range_}, refresh=refresh)

    async def close(self):
        self.privacy(local=False, cloud=False)
        await self.adapter.close()
