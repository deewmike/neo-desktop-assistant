import asyncio
import secrets

from fastapi import HTTPException, Request

from .adapter import ISIN, RANGES, FinanceError


def register_finance_routes(app, manager, token):
    def authorize(req):
        value = req.headers.get('x-neo-finance-token', '')
        origin = req.headers.get('origin')
        if (len(value) != len(token) or not secrets.compare_digest(value, token)
                or (origin is not None and origin != 'http://' + req.headers.get('host', ''))
                or req.headers.get('sec-fetch-site') == 'cross-site'):
            raise HTTPException(403, 'Finance access denied')

    async def perform(coro):
        try:
            return await coro
        except FinanceError as exc:
            status = {'disconnected': 403, 'parameters': 400, 'expired': 410,
                      'rate_limited': 429, 'timeout': 504, 'offline': 503,
                      'key_missing': 503}.get(exc.code, 502)
            raise HTTPException(status, exc.code) from None

    @app.get('/api/finance/status')
    async def status(req: Request):
        authorize(req)
        return await manager.status()

    @app.post('/api/finance/privacy')
    async def privacy(req: Request):
        authorize(req)
        try:
            data = await req.json()
            if not isinstance(data, dict) or set(data) != {'local', 'cloud'}:
                raise FinanceError('parameters')
            return manager.privacy(**data)
        except (ValueError, FinanceError):
            raise HTTPException(400, 'Invalid consent') from None

    @app.get('/api/finance/snapshot')
    async def snapshot(req: Request, range: str = '1m', refresh: bool = False):
        authorize(req)
        if range not in RANGES:
            raise HTTPException(400, 'Invalid range')
        connection = await manager.status()
        if connection['state'] != 'connected':
            raise HTTPException(503, connection['state'])
        epoch = manager.consent_epoch
        if refresh:
            await perform(manager.accounts(True))
        names = ('portfolio', 'transactions', 'rate', 'orders', 'alerts', 'history')
        results = await asyncio.gather(manager.summary(refresh),
                                       manager.transactions(refresh=refresh),
                                       manager.rate(refresh),
                                       manager.watchlist('orders', refresh),
                                       manager.watchlist('alerts', refresh),
                                       manager.chart(range, refresh=refresh), return_exceptions=True)
        if not manager.local or epoch != manager.consent_epoch:
            raise HTTPException(403, 'disconnected')
        response = {}
        for name, result in zip(names, results):
            if isinstance(result, FinanceError):
                if result.code in {'expired', 'unauthorized', 'key_missing', 'incompatible'}:
                    manager.cache.clear()
                    raise HTTPException(503, result.code)
                response[name] = {'error': result.code}
            elif isinstance(result, BaseException):
                response[name] = {'error': 'invalid'}
            else:
                response[name] = result
        return response

    @app.get('/api/finance/instrument-history')
    async def instrument(req: Request, isin: str, range: str = '1y'):
        authorize(req)
        if not ISIN.fullmatch(isin) or range not in RANGES:
            raise HTTPException(400, 'Invalid instrument or range')
        return await perform(manager.chart(range, isin))
