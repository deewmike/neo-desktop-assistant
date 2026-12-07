from collections import defaultdict
from datetime import datetime
from decimal import Decimal
from zoneinfo import ZoneInfo


def snapshot(cash, positions, missing):
    units = sorted(set(cash['balances']) | {p['currency'] for p in positions if p['currency']})
    unknown = sum(p['currency'] is None for p in positions)
    totals, allocation = {}, []
    for unit in units:
        holdings = [p for p in positions if p['currency'] == unit]
        values = [p['value'] for p in holdings]
        bases = [p['cost_basis'] for p in holdings]
        complete = not (missing or unknown) and all(v is not None for v in values)
        invested = sum(bases, Decimal(0)) if complete and all(v is not None for v in bases) else None
        market = sum(values, Decimal(0)) if complete else None
        balance = cash['balances'].get(unit, {})
        cash_amount = balance.get('cash')
        gain = market - invested if market is not None and invested is not None else None
        totals[unit] = {
            'market_value': market, 'cash': cash_amount, 'available': balance.get('available'),
            'total_assets': market + cash_amount if market is not None and cash_amount is not None else None,
            'invested_cost': invested, 'unrealized': gain,
            'unrealized_pct': gain / invested * 100 if gain is not None and invested else None,
        }
        if market:
            groups = defaultdict(Decimal)
            for position in holdings:
                groups[position['name'] or position['isin'] or 'Unidentified positions'] += position['value']
            shares = sorted(groups.items(), key=lambda row: (-row[1], row[0]))
            if len(shares) > 19:
                shares = shares[:19] + [('Other', sum(value for _, value in shares[19:]))]
            allocation.extend({'name': name, 'currency': unit, 'percentage': value / market * 100}
                              for name, value in shares)
    return {'totals': totals, 'allocation': allocation, 'position_count': len(positions),
            'last_quote_count': sum(p.get('price_source') == 'TIB' for p in positions),
            'missing_sections': missing, 'missing_values': sum(p['value'] is None for p in positions),
            'realized': None, 'effective_return_pct': None}


def flows(rows, raw_count, rejected, period, zone, now=None):
    now = now or datetime.now(ZoneInfo(zone))
    local_start = now.replace(hour=0, minute=0, second=0, microsecond=0, day=1,
                              month=1 if period == 'year' else now.month) if period != 'recent' else None
    seen = defaultdict(lambda: defaultdict(Decimal))
    selected = []
    for row in rows:
        date = datetime.fromisoformat(row['date'])
        if local_start and not local_start <= date <= now:
            continue
        selected.append(row)
        category = row['category']
        # Generic payment notices and trading documents may duplicate ledger entries.
        if row['settled'] and category in {
            'deposit', 'withdrawal', 'bank_transfer_in', 'bank_transfer_out',
            'dividend', 'interest', 'card_payment', 'card_refund', 'fee', 'tax',
        }:
            seen[category][row['currency']] += row['amount']
            direction = 'inflows' if row['amount'] >= 0 else 'outflows'
            seen[direction][row['currency']] += row['amount']
    return {
        'period': period, 'rows': selected[:50], 'observed': dict(seen),
        'coverage': {'complete': False, 'received': raw_count, 'discarded': rejected,
                     'unclassified_or_unsettled': sum(not row['settled'] or row['category'] == 'unknown'
                                                      for row in selected),
                     'oldest': rows[-1]['date'] if rows else None,
                     'newest': rows[0]['date'] if rows else None},
    }


def history_change(series):
    for line in series:
        points = line['points']
        line['value_change'] = points[-1][1] - points[0][1] if len(points) > 1 else None
    return series
