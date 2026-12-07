import asyncio
import importlib.util
import json
import os
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import httpx
import numpy as np
from fastapi import Depends, FastAPI, HTTPException

from config.settings import Settings
from core.events import EventType
from core.orchestrator import Orchestrator
from core.tool_router import classify_intent, select_tool_schemas
from finance import analytics, models
from finance.adapter import FinanceError, TradeRepublicAdapter
from finance.manager import FinanceManager
from finance.routing import candidate, direct
from finance.tools import FinanceTools
from productivity.service import make_app
from providers.base_provider import ToolCall, ToolCalls
from tools.tool_manager import ToolManager

ACCOUNTS = [
    {'securitiesAccountNumber': 'PRIVATE-SEC-1', 'cashAccountNumber': 'PRIVATE-CASH-1',
     'currency': 'EUR', 'cashAmount': 50, 'availableCashAmount': '45.99', 'iban': 'PRIVATE-IBAN'},
    {'securitiesAccountNumber': 'PRIVATE-SEC-2', 'cashAccountNumber': 'PRIVATE-CASH-2',
     'currency': 'USD', 'cashAmount': 10, 'availableCashAmount': 8},
]
BOOK = {
    'PRIVATE-SEC-1': {'categories': [{'positions': [
        {'isin': 'US0378331005', 'name': 'Apple', 'quantity': '2', 'currentPrice': '100.05',
         'costBasis': '150', 'aggregatedDividends': 999, 'accountNumber': 'PRIVATE-SEC-1'},
    ]}]},
    'PRIVATE-SEC-2': {'categories': [{'positions': [
        {'isin': 'US5949181045', 'quantity': '1', 'currentValue': '300'},
    ]}]},
}
TRANSACTIONS = [
    {'timestamp': '2026-03-15T12:00:00Z', 'type': 'DIVIDEND', 'status': 'BOOKED',
     'amount': {'value': '3.10', 'currency': 'EUR'}, 'title': 'PRIVATE-MERCHANT'},
    {'timestamp': '2026-03-15T13:00:00Z', 'type': 'CARD_PAYMENT', 'status': 'COMPLETED',
     'amount': {'value': '10', 'currency': 'EUR'}},
    {'timestamp': '2026-03-14T12:00:00Z', 'type': 'SELL', 'status': 'BOOKED',
     'amount': {'value': '500', 'currency': 'EUR'}},
    {'timestamp': '2026-03-14T19:00:00Z', 'type': 'INTEREST', 'status': 'PENDING',
     'amount': {'value': '1', 'currency': 'EUR'}},
    {'timestamp': '2026-03-14T20:00:00Z', 'type': 'DIVIDEND', 'status': 'BOOKED',
     'amount': {'value': '-2', 'currency': 'EUR'}},
]


class CalculationTests(unittest.TestCase):
    def test_decimals_and_no_cross_currency_totals(self):
        cash, securities = models.account_data(ACCOUNTS + [ACCOUNTS[0]])
        data = analytics.snapshot(cash, *models.portfolio(BOOK, securities))
        self.assertEqual(data['totals']['EUR']['market_value'], Decimal('200.10'))
        self.assertEqual(data['totals']['EUR']['total_assets'], Decimal('250.10'))
        self.assertEqual(data['totals']['EUR']['unrealized'], Decimal('50.10'))
        self.assertEqual(data['totals']['EUR']['unrealized_pct'], Decimal('33.400'))
        self.assertEqual(data['totals']['USD']['total_assets'], Decimal('310'))
        self.assertIsNone(data['totals']['USD']['invested_cost'])
        self.assertIsNone(data['effective_return_pct'])
        self.assertIsNone(data['realized'])

    def test_incomplete_values_and_currency_mismatch(self):
        cash, securities = models.account_data(ACCOUNTS)
        positions, missing = models.portfolio({'PRIVATE-SEC-1': BOOK['PRIVATE-SEC-1']}, securities)
        self.assertIsNone(analytics.snapshot(cash, positions, missing)['totals']['EUR']['market_value'])
        self.assertEqual(models.money({'value': 1, 'currency': 'USD'}, 'EUR'), (None, None))
        self.assertIsNone(models.number('NaN'))
        self.assertIsNone(models.number('1,000.00'))
        self.assertIsNone(models.number(True))
        self.assertIsNone(models.interest_rate({'rate': '0.02'}))
        self.assertEqual(models.interest_rate({'annualRate': '2,5 %'}), Decimal('2.5'))

    def test_classified_and_settled_flows_only(self):
        data = analytics.flows(*models.transactions(TRANSACTIONS), 'recent', 'Europe/Rome')
        self.assertEqual(data['observed']['dividend']['EUR'], Decimal('3.10'))
        self.assertEqual(data['observed']['inflows']['EUR'], Decimal('3.10'))
        self.assertEqual(data['observed']['outflows']['EUR'], Decimal('-10'))
        self.assertNotIn('interest', data['observed'])
        self.assertNotIn('PRIVATE-MERCHANT', repr(data))
        self.assertFalse(data['coverage']['complete'])
        self.assertEqual(data['coverage']['unclassified_or_unsettled'], 2)

    def test_real_broker_event_categories_and_aggregation(self):
        def event(code, subtitle, amount):
            return {'eventType': code, 'subtitle': subtitle, 'timestamp': '2026-03-15T12:00:00Z',
                    'status': 'SETTLED', 'amount': {'value': amount, 'currency': 'EUR'}}
        data = [
            event('TRADING_TRADE_EXECUTED', 'Acquisto', '-10'),
            event('ORDER_EXECUTED', 'Vendita', '12'),
            event('TRADE_INVOICE', 'Vendita', '12'),
            event('BANK_TRANSACTION_INCOMING', 'Private text', '40'),
            event('BANK_TRANSACTION_OUTGOING', None, '-2'),
            event('PAYMENT_OUTBOUND', None, '-2'),
            event('SSP_CORPORATE_ACTION_CASH', 'Dividendo', '2'),
            event('SSP_CORPORATE_ACTION_CASH', 'Private text', '1'),
            event('ORDER_EXECUTED', None, '13'),
            event('SOMETHING_UNVERIFIED', None, '99'),
        ]
        rows, count, dropped = models.transactions(data)
        self.assertEqual([r['category'] for r in rows], [
            'buy', 'sell', 'trade_invoice', 'bank_transfer_in', 'bank_transfer_out',
            'payment_out', 'dividend', 'corporate_action', 'trade', 'unknown',
        ])
        totals = analytics.flows(rows, count, dropped, 'recent', 'Europe/Rome')['observed']
        self.assertEqual(totals['inflows']['EUR'], 42)
        self.assertEqual(totals['outflows']['EUR'], -2)
        self.assertNotIn('Private text', repr(rows))

    def test_raw_portfolio_without_valid_quote_never_uses_virtual_size(self):
        position = {'netSize': '0.25', 'virtualSize': '50',
                    'averageBuyIn': {'currency': 'EUR', 'value': '20'}}
        raw = {'fake': {'categories': [{'positions': [position]}]}}
        rows, _ = models.portfolio(raw, {'fake': 'EUR'})
        self.assertEqual(rows[0]['quantity'], Decimal('0.25'))
        self.assertEqual(rows[0]['cost_basis'], Decimal(5))
        self.assertIsNone(rows[0]['value'])
        self.assertIsNone(models.instrument_details(
            {'listings': [{'slug': 'TIB', 'currencyId': 'EUR'}], 'priceFactor': 100})['quote_currency'])

    def test_history_value_change_is_not_return(self):
        series = models.history({'PRIVATE-SEC-1': {'points': [
            {'date': '2026-03-15', 'cashBalance': '0.1', 'netValue': '1.2', 'totalValue': 123},
            {'date': '2026-03-16', 'cashBalance': '0.2', 'netValue': '2.0'},
        ]}}, {'PRIVATE-SEC-1': 'EUR'})
        self.assertEqual(analytics.history_change(series)[0]['value_change'], Decimal('.9'))
        self.assertNotIn('PRIVATE-SEC', repr(series))


class RoutingTests(unittest.TestCase):
    def test_direct_and_generic(self):
        self.assertEqual(direct('Quanta liquidità ho disponibile?')[0], 'finance_cash_balance')
        self.assertEqual(direct('Quanto ho ricevuto in dividendi quest’anno?')[1], {'period': 'year'})
        self.assertEqual(direct('Mostrami le ultime cinque transazioni')[1], {'limit': 5})
        self.assertEqual(direct('Cerca l’ETF Vanguard FTSE All-World')[0], 'finance_search_instrument')
        self.assertEqual(direct('Mostrami l’andamento di Apple nell’ultimo anno')[1]['range'], '1y')
        for question in ('Cosa sono gli ETF?', 'Apri Firefox', 'Mostrami una casa in 3D', 'Spiegami cosa fa un portafoglio'):
            self.assertIsNone(direct(question))
            self.assertFalse(candidate(question))

    def test_semantic_margin_and_catalog(self):
        items = [{'function': {'name': name}} for name in ('finance_cash_balance', 'agenda_create')]
        with patch.dict(os.environ, {}, clear=True), patch('core.tool_router.score_domains') as scores:
            scores.return_value = np.array([.7, .77, .87, .73])
            self.assertEqual(classify_intent('Una richiesta', items, object()), 'finance')
            scores.return_value = np.array([.7, .85, .87, .73])
            self.assertIsNone(classify_intent('Una richiesta', items, object()))
        self.assertEqual(select_tool_schemas(items, 'finance'), items[:1])

    def test_disabled_default(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(FinanceManager.from_env())


class FinanceIntegrationTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.key = Path(temp.name) / 'secret'
        self.key.write_text('a' * 43)
        self.key.chmod(0o600)
        self.responses = {
            '/neo-finance/status': {'state': 'connected'},
            '/api/accounts': ACCOUNTS, '/api/portfolio': BOOK,
            '/api/transactions': TRANSACTIONS, '/api/interests': {'annualRatePercent': '2.5'},
            '/api/orders': {'PRIVATE-SEC-1': {'orders': [{'isin': 'US0378331005', 'state': 'OPEN'}]}},
            '/api/price-alarms': {'priceAlarms': [{'isin': 'US0378331005', 'targetPrice': {'value': 123, 'currency': 'EUR'}}]},
            '/api/accounts-history': {'PRIVATE-SEC-1': {'points': []}},
            '/api/instrument-history': {'currency': 'EUR', 'aggregates': [
                {'timestamp': '2026-03-15', 'close': 100}, {'timestamp': '2026-03-16', 'close': 110},
            ]},
            '/api/search-instruments': [{'id': 'US0378331005', 'name': 'Apple'}],
        }
        self.calls = []
        self.failure = None
        self.marker = True
        self.gate = None
        self.entered = asyncio.Event()
        self.adapter = TradeRepublicAdapter('http://127.0.0.1:8000', self.key, timeout=.5,
                                            transport=httpx.MockTransport(self.mock))
        self.manager = FinanceManager(self.adapter, cloud_available=True)
        self.addAsyncCleanup(self.manager.close)
        self.manager.privacy(local=True, cloud=False)

    async def mock(self, req):
        path = req.url.path
        headers = {'X-NEO-Finance': 'read-only-v1'} if self.marker else {}
        if self.failure == 'connect':
            raise httpx.ConnectError('private exception', request=req)
        if self.failure == 'timeout':
            raise httpx.ReadTimeout('private exception', request=req)
        if path == '/neo-finance/status' and 'x-api-key' not in req.headers:
            return httpx.Response(401, headers=headers)
        self.assertEqual(req.headers['x-api-key'], self.key.read_text())
        self.calls.append(path)
        if self.gate and path == '/api/accounts':
            self.entered.set()
            await self.gate.wait()
        if isinstance(self.failure, int):
            return httpx.Response(self.failure, headers=headers, text='private response content')
        return httpx.Response(200, headers=headers, json=self.responses[path])

    async def test_transport_refuses_mutations_paths_and_unmarked_service(self):
        for method, path in [('POST', '/api/place-order'), ('POST', '/api/cancel-order'),
                             ('POST', '/api/set-price-alarm'), ('POST', '/api/delete-price-alarm'),
                             ('GET', '/api/instrument'), ('GET', '/api/accounts?raw=true')]:
            with self.assertRaisesRegex(FinanceError, 'soltanto'):
                await self.adapter.read(method, path)
        self.marker = False
        with self.assertRaisesRegex(FinanceError, 'read-only'):
            await self.adapter.read('GET', '/api/accounts')
        self.assertEqual(self.calls, [])
        with self.assertRaises(ValueError):
            TradeRepublicAdapter('http://example.test:8000', self.key)
        with self.assertRaises(FinanceError):
            await self.adapter.read('POST', '/api/accounts-history', {'range': 'bad'})

    async def test_connection_errors_and_private_key_permissions(self):
        for response, code in [('connect', 'offline'), ('timeout', 'timeout'), (401, 'unauthorized'),
                               (410, 'expired'), (429, 'rate_limited'), (504, 'timeout')]:
            self.failure = response
            with self.assertRaises(FinanceError) as caught:
                await self.adapter.read('GET', '/api/accounts')
            self.assertEqual(caught.exception.code, code)
        self.key.chmod(0o644)
        with self.assertRaises(FinanceError) as caught:
            await self.adapter.read('GET', '/api/accounts')
        self.assertEqual(caught.exception.code, 'key_missing')

    async def test_cache_concurrent_ttl_refresh_and_logout(self):
        clock = [0]
        self.manager.cache.clock = lambda: clock[0]
        await asyncio.gather(*[self.manager.accounts() for _ in range(10)])
        self.assertEqual(self.calls.count('/api/accounts'), 1)
        clock[0] += 61
        await self.manager.accounts()
        await self.manager.accounts(refresh=True)
        self.assertEqual(self.calls.count('/api/accounts'), 3)
        self.gate = asyncio.Event()
        flight = asyncio.create_task(self.manager.accounts(refresh=True))
        await self.entered.wait()
        self.manager.privacy(local=False, cloud=False)
        with self.assertRaises(FinanceError):
            await flight
        self.assertFalse(self.manager.cache.entries)
        self.assertFalse(self.manager.cache.pending)

    async def test_key_rotation_and_removal_invalidate_account_cache(self):
        await self.manager.accounts()
        self.key.write_text('b' * 43)
        await self.manager.accounts()
        self.assertEqual(self.calls.count('/api/accounts'), 2)
        self.key.unlink()
        with self.assertRaises(FinanceError) as caught:
            await self.manager.accounts()
        self.assertEqual(caught.exception.code, 'key_missing')
        self.assertFalse(self.manager.cache.entries)

    async def test_real_format_portfolio_with_tib_quote(self):
        self.responses['/api/portfolio'] = {
            'PRIVATE-SEC-1': {'categories': [{'positions': [{
                'isin': 'US0378331005', 'name': 'Apple', 'netSize': '2.5', 'virtualSize': '90',
                'averageBuyIn': {'value': '80.01', 'currency': 'EUR'},
            }]}]}, 'PRIVATE-SEC-2': {'categories': []},
        }
        self.responses['/api/instrument'] = {
            'isin': 'US0378331005', 'priceFactor': 1,
            'listings': [{'slug': 'TIB', 'currencyId': 'EUR'}, {'slug': 'XETR', 'currencyId': 'USD'}],
        }
        self.responses['/api/instrument-history'] = {'aggregates': [
            {'time': 1773532800000, 'close': '101.23'},
            {'time': 1773446400000, 'close': '99.12'},
        ]}
        summary = (await self.manager.summary())['data']
        p = summary['positions'][0]
        self.assertEqual(p['quantity'], Decimal('2.5'))
        self.assertEqual(p['price'], Decimal('101.23'))
        self.assertEqual(p['price_as_of'], '2026-03-15T00:00:00+00:00')
        self.assertEqual(p['value'], Decimal('253.075'))
        self.assertEqual(p['unrealized'], Decimal('53.05'))
        self.assertEqual(summary['totals']['EUR']['total_assets'], Decimal('303.075'))
        self.assertEqual(summary['last_quote_count'], 1)
        await self.manager.summary()
        self.assertEqual(self.calls.count('/api/instrument-history'), 1)
        # A conflicting currency must leave the value unknown.
        self.responses['/api/instrument-history']['currency'] = 'USD'
        summary = (await self.manager.summary(refresh=True))['data']
        self.assertIsNone(summary['positions'][0]['value'])
        self.assertIsNone(summary['totals']['EUR']['total_assets'])

    async def test_dashboard_origin_token_nostore_and_data_projections(self):
        app = make_app(SimpleNamespace(zone='Europe/Rome'), SimpleNamespace(token=Path('/nonexistent')),
                       finance=self.manager, finance_token='session')
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),
                                     base_url='http://127.0.0.1:8766') as client:
            path = '/api/finance/snapshot'
            self.assertEqual((await client.get(path)).status_code, 403)
            headers = {'X-NEO-Finance-Token': 'session'}
            self.assertEqual((await client.get(path, headers={**headers, 'Origin': 'http://bad.test'})).status_code, 403)
            self.assertEqual((await client.post('/api/finance/privacy', headers=headers,
                                               json={'local': False, 'cloud': False})).status_code, 403)
            response = await client.get(path, headers=headers)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.headers['Cache-Control'], 'no-store')
            self.assertEqual(response.json()['portfolio']['data']['totals']['EUR']['total_assets'], 250.10)
            self.assertEqual(response.json()['orders']['data'][0]['isin'], 'US0378331005')
            self.assertNotIn('PRIVATE-', response.text)
            self.assertNotIn('aggregatedDividends', response.text)
            self.assertEqual((await client.post('/api/finance/privacy', headers={
                **headers, 'Origin': 'http://127.0.0.1:8766'
            }, json={'local': False, 'cloud': False})).status_code, 200)
            self.assertEqual((await client.get(path, headers=headers)).status_code, 503)

    async def test_private_turn_zero_calls_and_cloud_single_finance_call(self):
        ai = SimpleNamespace(primary=SimpleNamespace(name='gemini'))
        captured = []
        async def stream_primary(messages, schemas):
            captured.append((messages, schemas))
            yield 'gemini', ToolCalls((ToolCall('test', 'finance_cash_balance', '{}'),))
        ai.stream_primary = stream_primary
        settings = Settings()
        bus = SimpleNamespace(publish=AsyncMock())
        context = Mock()
        tools = ToolManager(settings, bus, ai)
        self.addAsyncCleanup(tools.http.aclose)
        finance = FinanceTools(self.manager, AsyncMock())
        finance.register(tools)
        orchestrator = Orchestrator(bus, ai, tools, context, settings)
        orchestrator.finance = finance
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'NEO_USAGE_DB': temp + '/usage.db'}):
            await orchestrator._run('one', 'cli', 'Quanto ho sul conto?')
            self.assertFalse(captured)
            self.assertFalse(context.mock_calls)
            events = [entry.args[0] for entry in bus.publish.call_args_list]
            self.assertTrue(any(event.type == EventType.LLM_TOKEN and '45.99' in event.payload['text']
                                and event.payload['speech_text'] == '' for event in events))
            self.assertFalse(any(event.type == EventType.TOOL_RESULT for event in events))
            await orchestrator._run('two', 'cli', 'Verifica quello che riesco a spendere su Trade Republic')
            self.assertFalse(captured)
            self.manager.privacy(local=True, cloud=True)
            with patch('finance.tools.classify_intent', return_value='finance'):
                await orchestrator._run('three', 'cli', 'Verifica quello che riesco a spendere su Trade Republic')
            self.assertEqual(len(captured), 1)
            self.assertTrue(all(x['function']['name'].startswith('finance_') for x in captured[0][1]))
            self.assertNotIn('45.99', repr(captured))
            self.assertNotIn('PRIVATE-', repr(captured))
            self.assertFalse(context.mock_calls)
            with patch('core.orchestrator.classify_intent', return_value=None) as route:
                await orchestrator._run('four', 'cli', 'Raccontami qualcosa di interessante')
            self.assertFalse(any(s['function']['name'].startswith('finance_') for s in route.call_args.args[1]))


    async def test_ambiguous_e5_allows_explicit_finance_with_one_gemini_call(self):
        ai = SimpleNamespace(primary=SimpleNamespace(name='gemini'))
        captured = []

        async def stream_primary(messages, schemas):
            captured.append((messages, schemas))
            yield 'gemini', ToolCalls((ToolCall('test', 'finance_portfolio', '{}'),))

        ai.stream_primary = stream_primary
        settings = Settings()
        bus = SimpleNamespace(publish=AsyncMock())
        context = Mock()
        tools = ToolManager(settings, bus, ai)
        self.addAsyncCleanup(tools.http.aclose)
        finance = FinanceTools(self.manager, AsyncMock())
        finance.register(tools)
        orchestrator = Orchestrator(bus, ai, tools, context, settings)
        orchestrator.finance = finance
        questions = ['come vanno le mie posizioni su trade republic', 'le mie posizioni',
                     'Vorrei un quadro delle mie posizioni']
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'NEO_USAGE_DB': temp + '/usage.db'}):
            await orchestrator._run('consent-off', 'cli', questions[0])
            self.assertFalse(captured)
            self.assertTrue(any('abilita l’accesso a Gemini' in event.args[0].payload.get('text', '')
                                for event in bus.publish.call_args_list))
            self.manager.privacy(local=True, cloud=True)
            with patch('finance.tools.classify_intent', side_effect=[None, 'finance', None, None, 'desktop']) as classify:
                for index, question in enumerate(questions, 1):
                    await orchestrator._run(str(index), 'cli', question)
                    self.assertEqual(len(captured), index)
                    self.assertEqual(classify.call_count, index)
                    self.assertEqual(classify.call_args.args[0], question)
                    self.assertEqual(captured[-1][0][-1], {'role': 'user', 'content': question})
                    index_events = [e.args[0] for e in bus.publish.call_args_list if e.args[0].request_id == str(index)]
                    self.assertTrue(any(event.type == EventType.LLM_TOKEN
                                        and 'quantità 2' in event.payload['text']
                                        and '50.10 EUR' in event.payload['text']
                                        and event.payload['speech_text'] == '' for event in index_events))
                    self.assertNotIn('50.10', repr(captured[-1][0]))
                    self.assertTrue(all(x['function']['name'].startswith('finance_') for x in captured[-1][1]))
                await orchestrator._run('ambiguous', 'cli', 'Vorrei capire la liquidità')
                self.assertEqual(len(captured), len(questions))
                await orchestrator._run('different-domain', 'cli', questions[0])
                self.assertEqual(classify.call_count, len(questions) + 2)
                self.assertEqual(len(captured), len(questions))
            self.assertFalse(context.mock_calls)


class SidecarTests(unittest.IsolatedAsyncioTestCase):
    async def test_router_removes_disallowed_operations(self):
        # Load the exact guard copied by the installer, stubbing the broker cookie reader.
        package = ModuleType('_finance_test_sidecar')
        package.__path__ = []
        fake_fetch = ModuleType('_finance_test_sidecar.fetch')
        fake_fetch.get_cookies = lambda: {}
        fake_fetch.decode_cookie = lambda value: {}
        path = Path(__file__).resolve().parents[1] / 'finance' / 'sidecar_guard.py'
        spec = importlib.util.spec_from_file_location('_finance_test_sidecar.guard', path)
        guard = importlib.util.module_from_spec(spec)
        with patch.dict('sys.modules', {package.__name__: package, fake_fetch.__name__: fake_fetch}):
            spec.loader.exec_module(guard)
        def verify_api_key(key):
            if key != 'fake-key':
                raise HTTPException(401)
        app = FastAPI(dependencies=[Depends(lambda: None)])
        reads = []
        @app.get('/api/accounts')
        async def read():
            reads.append(True)
            return {}
        for path in ('/api/place-order', '/api/cancel-order', '/api/set-price-alarm', '/api/delete-price-alarm'):
            app.post(path)(read)
        guard.attach(app, verify_api_key)
        self.assertEqual({route.path for route in app.router.routes}, {'/api/accounts', '/neo-finance/status'})
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1') as client:
            response = await client.get('/neo-finance/status')
            self.assertEqual(response.status_code, 401)
            self.assertEqual(response.headers['X-NEO-Finance'], 'read-only-v1')
            headers = {'X-API-Key': 'fake-key'}
            self.assertEqual((await client.get('/neo-finance/status', headers=headers)).json(), {'state': 'expired'})
            self.assertEqual((await client.get('/api/accounts', headers=headers)).status_code, 410)
            self.assertEqual((await client.post('/api/place-order', headers=headers)).status_code, 404)
            self.assertFalse(reads)


if __name__ == '__main__':
    unittest.main()
