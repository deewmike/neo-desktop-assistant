import asyncio
from contextlib import aclosing
from uuid import uuid4

from core.prompt_format import compact_json
from core.router import Route
from core.tool_router import classify_intent
from providers.base_provider import ProviderError, ToolCall, ToolCalls
from tools.tool_manager import Tool, string

from .adapter import ISIN, KINDS, MESSAGES, RANGES, FinanceError
from .routing import blocked, candidate, direct, explicit_scope

PERIOD = string('Periodo osservato', 6, enum=['recent', 'month', 'year'])
RANGE = string('Intervallo storico', 3, enum=list(RANGES))
LIMIT = {'type': 'integer', 'minimum': 1, 'maximum': 20}
QUERY = string('Nome o ISIN dello strumento', 100)
KIND = string('Tipo di strumento', 16, enum=list(KINDS))
CLARIFY = 'Quale dato vuoi consultare? Per esempio liquidità, posizioni, transazioni o andamento del portafoglio.'


def amounts(balances):
    available = [f'{value:.2f} {unit}' for unit, value in balances.items()
                 if value is not None]
    return ', '.join(available) or 'dato non disponibile'


def totals_for(data, field):
    return amounts({unit: totals[field] for unit, totals in data['totals'].items()})


class FinanceTools:
    def __init__(self, manager, open_dashboard):
        self.manager = manager
        self.open_dashboard = open_dashboard

    def register(self, tools):
        specs = [
            ('summary', 'Patrimonio, liquidità, valore delle posizioni e costo residuo.', {}, [], self.summary),
            ('portfolio', 'Mostra le singole posizioni aperte, quantità, prezzo, valore e risultato non realizzato.',
             {'limit': LIMIT}, [], self.portfolio),
            ('cash_balance', 'Saldo di cassa e liquidità disponibile.', {}, [], self.cash),
            ('performance', 'Mostra il risultato non realizzato complessivo e la variazione storica del portafoglio.',
             {'range': RANGE}, [], self.performance),
            ('transactions', 'Operazioni recenti e flussi osservati.',
             {'period': PERIOD, 'limit': LIMIT,
              'category': string('Tipo di flusso', 12, enum=['all', 'card_payment', 'inflows', 'outflows'])},
             [], self.transactions),
            ('dividends', 'Dividendi accreditati nello storico disponibile.', {'period': PERIOD}, [], self.dividends),
            ('interests', 'Tasso annuo o interessi già accreditati.',
             {'period': PERIOD, 'mode': string('Tasso o accrediti', 8, enum=['rate', 'credited'])}, [], self.interests),
            ('orders', 'Ordini aperti oppure alert di prezzo esistenti.',
             {'kind': string('Ordini o alert', 6, enum=['orders', 'alerts'])}, [], self.orders),
            ('search_instrument', 'Cerca un titolo per nome o ISIN.',
             {'query': QUERY, 'kind': KIND}, ['query', 'kind'], self.search),
            ('instrument_history', 'Storico quotazioni di uno strumento.',
             {'query': QUERY, 'kind': KIND, 'range': RANGE}, ['query'], self.instrument_history),
            ('show_dashboard', 'Apri la dashboard Finance locale.', {}, [], self.dashboard),
            ('show_chart', 'Apri il grafico storico o della distribuzione.',
             {'type': string('Grafico', 10, enum=['history', 'allocation']), 'range': RANGE}, ['type'], self.chart),
        ]
        for label, description, properties, required, handler in specs:
            async def handle(args, _context, handler=handler):
                try:
                    if handler != self.dashboard:
                        self.manager.check_local()
                    result = await handler(**args)
                    return {'ok': True, **result}
                except FinanceError as exc:
                    return {'ok': False, 'error': str(exc), 'code': exc.code}
            tools.register(Tool('finance_' + label, Route.ACTION, description, properties, required, handle))

    def classify(self, question):
        plan = direct(question)
        return plan is not None or candidate(question), plan

    async def interpret(self, question, catalog, ai, on_cloud):
        manager = self.manager
        epoch = manager.consent_epoch
        if not (manager.local and manager.cloud) or len(question) > 500:
            return None
        intent = await asyncio.to_thread(classify_intent, question, catalog)
        explicit_fallback = intent is None and explicit_scope(question)
        if intent != 'finance' and not explicit_fallback:
            return None
        if epoch != manager.consent_epoch:
            return None
        schemas = [s for s in catalog if s['function']['name'].startswith('finance_')]
        messages = [
            {'role': 'system', 'content': (
                'Per una consultazione interpretabile chiama esattamente uno strumento Finance. '
                'NEO presenterà il risultato. Distingui le singole posizioni dall’andamento dell’intero portafoglio. '
                'Se mancano informazioni necessarie per scegliere lo strumento, astieniti. '
                'Per lo storico di un titolo usa il nome o l’ISIN fornito. '
                'Nessuna consulenza o modifica del conto.')},
            {'role': 'user', 'content': question},
        ]
        selected = []
        await on_cloud(ai.primary.name)
        if epoch != manager.consent_epoch:
            return None
        async with aclosing(ai.stream_primary(messages, schemas)) as stream:
            async for _, delta in stream:
                if isinstance(delta, ToolCalls):
                    selected.extend(delta.calls)
                if len(selected) > 1 or epoch != manager.consent_epoch:
                    return None
        names = {s['function']['name'] for s in schemas}
        if len(selected) == 1 and selected[0].name in names and epoch == manager.consent_epoch:
            return selected[0]
        return None

    async def execute(self, question, plan, tools, ai, request_id, on_cloud):
        if blocked(question):
            return MESSAGES['forbidden']
        if plan:
            call = ToolCall(str(uuid4()), plan[0], compact_json(plan[1]))
        else:
            if not self.manager.local:
                return MESSAGES['disconnected'] + ' Apri la dashboard Finance per abilitarla.'
            if not self.manager.cloud:
                return 'Per interpretare questa richiesta, abilita l’accesso a Gemini nella dashboard Finance.'
            try:
                call = await self.interpret(question, tools.schemas(), ai, on_cloud)
            except ProviderError:
                return 'Gemini non è riuscito a interpretare la richiesta Finance. Riprova tra poco.'
            if call is None:
                return CLARIFY
        result = await tools.execute(call, request_id)
        return result.get('local_reply') or result.get('error', CLARIFY)

    async def summary(self):
        snap = await self.manager.summary()
        data = snap['data']
        valuation = 'Valore alle ultime quotazioni disponibili' if data['last_quote_count'] else 'Valore delle posizioni'
        return {'data': data['totals'], 'as_of': snap['as_of'], 'local_reply': (
            f"{valuation}: {totals_for(data, 'market_value')}. "
            f"Patrimonio incluse le disponibilità di cassa: {totals_for(data, 'total_assets')}.")}

    async def portfolio(self, limit=5):
        snap = await self.manager.holdings()
        rows = sorted(snap['data'][0], key=lambda p: (
            p['currency'] is None, p['currency'] or '', p['value'] is None, -(p['value'] or 0)))
        # Ranking is meaningful within a currency only. Unknown values go last in each currency.
        units = list(dict.fromkeys(row['currency'] for row in rows))
        selected = []
        for unit in units[:5]:
            group = [p for p in rows if p['currency'] == unit]
            selected.extend(group[:limit])
        reply = []
        for p in selected[:8]:
            name = p['name'] or p['isin'] or 'Posizione'
            unit = p['currency']
            details = []
            if p['quantity'] is not None:
                details.append(f"quantità {p['quantity']:f}")
            if unit and p['price'] is not None:
                label = 'ultimo prezzo' if p.get('price_source') else 'prezzo'
                details.append(f"{label} {amounts({unit: p['price']})}")
            value = amounts({unit: p['value']}) if unit else 'dato non disponibile'
            details.append('valore ' + value)
            if unit and p['unrealized'] is not None:
                result = 'risultato non realizzato ' + amounts({unit: p['unrealized']})
                if p['unrealized_pct'] is not None:
                    result += f" ({p['unrealized_pct']:+.2f}%)"
                details.append(result)
            reply.append(name + ' · ' + ' · '.join(details))
        return {'data': selected[:20], 'as_of': snap['as_of'],
                'local_reply': '\n'.join(reply) if reply else 'Non risultano posizioni aperte consultabili.'}

    async def cash(self):
        snap = await self.manager.accounts()
        data = snap['data'][0]
        return {'data': data['balances'], 'as_of': snap['as_of'], 'local_reply': (
            'Liquidità disponibile: ' + amounts({u: v['available'] for u, v in data['balances'].items()}) + '.')}

    async def performance(self, range=None):
        snap = await self.manager.summary()
        data = snap['data']
        reply = 'Risultato non realizzato: ' + totals_for(data, 'unrealized') + '.'
        series = []
        if range is not None:
            series = (await self.manager.chart(range))['data'][:8]
            changes = [f"{line['label']}: {amounts({line['currency']: line['value_change']})}"
                       for line in series if line['currency'] and line['value_change'] is not None]
            if changes:
                reply += ' Variazione del valore nello storico (depositi e prelievi inclusi): ' + ', '.join(changes) + '.'
        return {'data': data['totals'], 'history_changes': [
            {k: v for k, v in line.items() if k != 'points'} for line in series],
            'as_of': snap['as_of'], 'local_reply': reply + ' Rendimento effettivo e profitto realizzato non disponibili.'}

    async def transactions(self, period='recent', limit=5, category='all'):
        snap = await self.manager.transactions(period)
        data = snap['data']
        if category != 'all':
            observed = data['observed'].get(category, {})
            if category in {'card_payment', 'outflows'}:
                observed = {unit: abs(value) for unit, value in observed.items()}
            labels = {'card_payment': 'Spese con carta contabilizzate', 'inflows': 'Entrate osservate', 'outflows': 'Uscite osservate', 'dividend': 'Dividendi accreditati',
                      'interest': 'Interessi accreditati'}
            summary = labels.get(category, category) + ': ' + amounts(observed) + '.'
            rows = []
        else:
            rows = data['rows'][:limit]
            summary = '\n'.join(f"{r['date'][:10]} · {r['category']} · {amounts({r['currency']: r['amount']})}"
                                for r in rows[:8]) or 'Nessuna transazione leggibile nell’intervallo.'
        return {'data': rows, 'coverage': data['coverage'], 'as_of': snap['as_of'],
                'local_reply': summary + '\nRisultato parziale, basato sullo storico disponibile (fino a 500 movimenti).'}

    async def dividends(self, period='recent'):
        return await self.transactions(period, category='dividend')

    async def interests(self, mode='rate', period='recent'):
        if mode == 'credited':
            return await self.transactions(period, category='interest')
        snap = await self.manager.rate()
        rate = snap['data']
        reply = 'Tasso annuo sulla liquidità: non disponibile.' if rate is None else f'Tasso annuo sulla liquidità: {rate:.2f}%.'
        return {**snap, 'local_reply': reply}

    async def orders(self, kind='orders'):
        snap = await self.manager.watchlist(kind)
        label = 'Alert di prezzo leggibili' if kind == 'alerts' else 'Ordini aperti leggibili'
        return {**snap, 'local_reply': f'{label}: {len(snap["data"])}. I dettagli sono in Finance.'}

    async def search(self, query, kind):
        if blocked(query):
            raise FinanceError('parameters')
        snap = await self.manager.search(query, kind)
        rows = [f"{r['name'] or 'Strumento'} ({r['isin']})" for r in snap['data'][:5]]
        return {**snap, 'local_reply': '\n'.join(rows) or 'Nessuno strumento trovato.'}

    async def instrument_history(self, query, kind='stock', range='1y'):
        if blocked(query):
            raise FinanceError('parameters')
        ident = query.upper() if ISIN.fullmatch(query.upper()) else None
        if not ident:
            matches = (await self.manager.search(query, kind))['data']
            if len(matches) != 1:
                return {'data': matches, 'local_reply': (
                    'Specifica l’ISIN dello strumento. ' +
                    ', '.join(f"{r['name'] or 'Strumento'} ({r['isin']})" for r in matches[:5]))}
            ident = matches[0]['isin']
        snap = await self.manager.chart(range, ident)
        if not any(line['points'] for line in snap['data']):
            return {'ok': False, 'error': 'Storico quotazioni non disponibile.'}
        await self.open_dashboard('finance', chart='instrument', range_=range, isin=ident)
        return {'as_of': snap['as_of'], 'data': {'isin': ident, 'range': range},
                'local_reply': f'Storico prezzi di {ident} aperto in Finance.'}

    async def dashboard(self):
        result = await self.open_dashboard('finance')
        return {'data': {'url': result['url']},
                'local_reply': 'Dashboard Finance aperta.' if result['browser_requested']
                else 'Apri Finance dal workspace Productivity oppure usa /finance.'}

    async def chart(self, type, range='1m'):
        await self.open_dashboard('finance', chart=type, range_=range)
        return {'data': {'type': type, 'range': range}, 'local_reply': 'Grafico aperto nella dashboard Finance.'}

