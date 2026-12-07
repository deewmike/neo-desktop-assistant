"""Installed only into the isolated, pinned upstream checkout."""
import asyncio
import time

from fastapi import Request
from fastapi.responses import JSONResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .fetch import decode_cookie, get_cookies

READ_ONLY = {
    ('GET', '/neo-finance/status'), ('GET', '/api/portfolio'),
    ('GET', '/api/accounts'), ('GET', '/api/transactions'),
    ('GET', '/api/interests'), ('GET', '/api/orders'), ('GET', '/api/price-alarms'),
    ('POST', '/api/accounts-history'), ('POST', '/api/search-instruments'),
    ('POST', '/api/instrument-history'), ('POST', '/api/instrument'),
}


def attach(app, verify_api_key):
    def session_state():
        try:
            expiry = decode_cookie(get_cookies().get('tr_claims', '')).get('exp', 0)
            return 'connected' if float(expiry) > time.time() else 'expired'
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            return 'expired'

    @app.get('/neo-finance/status')
    async def status():
        return {'state': session_state()}

    # Remove routes themselves, including OpenAPI and Swagger.
    app.router.routes[:] = [
        route for route in app.router.routes
        if getattr(route, 'methods', None)
        and all((method, route.path) in READ_ONLY for method in route.methods)
    ]
    app.router.redirect_slashes = False

    @app.middleware('http')
    async def read_only(request: Request, call_next):
        pair = (request.method, request.url.path)
        if pair not in READ_ONLY or request.url.query:
            response = JSONResponse({'detail': 'Unavailable'}, 404)
        else:
            try:
                # Check the API key before exposing anything about the session.
                verify_api_key(request.headers.get('x-api-key'))
                if request.url.path != '/neo-finance/status' and session_state() == 'expired':
                    response = JSONResponse({'detail': 'Session expired'}, 410)
                else:
                    async with asyncio.timeout(30):
                        response = await call_next(request)
                    if response.status_code >= 400:
                        response = JSONResponse({'detail': 'Request failed'}, response.status_code)
            except TimeoutError:
                response = JSONResponse({'detail': 'Timed out'}, 504)
            except Exception as exc:
                response = JSONResponse({'detail': 'Request failed'}, getattr(exc, 'status_code', 502))
        response.headers['X-NEO-Finance'] = 'read-only-v1'
        response.headers['Cache-Control'] = 'no-store'
        return response

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=['127.0.0.1', 'localhost', '[::1]'])
