"""Allowlisted projections from the broker's undocumented response fields."""
import re
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation

from .adapter import ISIN, FinanceError


def number(value):
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        return None
    if isinstance(value, str) and (len(value) > 40 or not re.fullmatch(r'[+-]?\d+(?:\.\d+)?', value)):
        return None
    try:
        result = Decimal(str(value))
        if result.is_finite() and abs(result) <= Decimal('1e16') and result.as_tuple().exponent >= -18:
            return result
    except InvalidOperation:
        pass
    return None


def currency(value):
    return value if isinstance(value, str) and re.fullmatch('[A-Z]{3}', value) else None


def money(value, default=None):
    if isinstance(value, dict):
        unit = currency(value.get('currency')) or currency(value.get('unit'))
        if unit and default and unit != default:
            return None, None
        return number(value.get('value', value.get('amount'))), unit or default
    return number(value), default


def clean_label(value):
    if not isinstance(value, str) or not all(c.isprintable() for c in value) or not 1 <= len(value) <= 100:
        return None
    # Public instrument labels only. Suppress URLs, emails and long identifiers.
    if not re.fullmatch(r"[\w .,&+()'/®™\-–]+", value) or re.search(r'\d{8,}', value):
        return None
    return value.strip() or None


def isin(row):
    for key in ('isin', 'instrumentId', 'symbol', 'id'):
        value = row.get(key)
        if isinstance(value, str) and ISIN.fullmatch(value) and re.fullmatch('[A-Z]{2}[A-Z0-9]{9}[0-9]', value):
            return value
    return None


def timestamp(value):
    try:
        if isinstance(value, (int, float, Decimal)) and not isinstance(value, bool):
            seconds = float(value)
            dt = datetime.fromtimestamp(seconds / 1000 if seconds >= 1e11 else seconds, timezone.utc)
        elif isinstance(value, str) and len(value) <= 40:
            dt = datetime.fromisoformat(value)
            if dt.tzinfo is None and len(value) != 10:
                return None
        else:
            return None
        dt = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
        return dt.isoformat() if 1990 <= dt.year <= 2100 else None
    except (ValueError, TypeError, OSError, OverflowError):
        return None


def require(value, kind):
    if not isinstance(value, kind):
        raise FinanceError('invalid')
    return value


def account_data(raw):
    accounts, securities = {}, {}
    missing = 0
    for row in require(raw, list):
        if not isinstance(row, dict):
            missing += 1
            continue
        unit = currency(row.get('currency'))
        sec = row.get('securitiesAccountNumber')
        if isinstance(sec, str):
            securities[sec] = unit
        ident = row.get('cashAccountNumber')
        if not isinstance(ident, str) or not ident:
            missing += 1
            continue
        current, current_unit = money(row.get('cashAmount'), unit)
        available, available_unit = money(row.get('availableCashAmount'), unit)
        entry = (current, current_unit, available, available_unit)
        if ident in accounts and accounts[ident] != entry:
            accounts[ident] = (None, None, None, None)
        else:
            accounts[ident] = entry
    by_currency = defaultdict(dict)
    missing_cash = missing_available = missing
    for current, unit, available, available_unit in accounts.values():
        if current is None or not unit:
            missing_cash += 1
        else:
            by_currency[unit]['cash'] = by_currency[unit].get('cash', Decimal(0)) + current
        if available is None or not available_unit:
            missing_available += 1
        else:
            by_currency[available_unit]['available'] = by_currency[available_unit].get('available', Decimal(0)) + available
    display = {unit: {key: (None if absent else values.get(key))
                      for key, absent in (('cash', missing_cash), ('available', missing_available))}
               for unit, values in sorted(by_currency.items())}
    return {'balances': display, 'missing_cash': missing_cash, 'missing_available': missing_available}, securities


def portfolio(raw, securities):
    require(raw, dict)
    positions = []
    missing = len(securities.keys() - raw.keys())
    for account, value in raw.items():
        categories = value.get('categories') if isinstance(value, dict) else None
        if not isinstance(categories, list):
            missing += 1
            continue
        for category in categories:
            rows = category.get('positions') if isinstance(category, dict) else None
            if not isinstance(rows, list):
                missing += 1
                continue
            for row in rows:
                if not isinstance(row, dict):
                    missing += 1
                    continue
                unit = currency(row.get('currency')) or securities.get(account)
                quantity = number(row.get('netSize', row.get('quantity', row.get('size'))))
                value, value_unit = money(row.get('currentValue', row.get('marketValue')), unit)
                price, price_unit = money(row.get('currentPrice', row.get('marketPrice')), unit)
                basis, basis_unit = money(row.get('costBasis'), unit)
                average, average_unit = money(row.get('averageBuyIn', row.get('averagePurchasePrice')), unit)
                unit = unit or value_unit or price_unit or basis_unit or average_unit
                value = value if value_unit == unit and value is not None and value >= 0 else None
                quantity = quantity if quantity is not None and quantity >= 0 else None
                price = price if price_unit == unit and price is not None and price >= 0 else None
                basis = basis if basis_unit == unit and basis is not None and basis >= 0 else None
                if unit and value is None and price is not None and quantity is not None:
                    value = quantity * price
                if unit and basis is None and average_unit == unit and average is not None and average >= 0 and quantity is not None:
                    basis = quantity * average
                gain = value - basis if unit and value is not None and basis is not None else None
                positions.append({'isin': isin(row), 'name': clean_label(row.get('name')),
                                  'currency': unit, 'quantity': quantity, 'price': price,
                                  'value': value, 'cost_basis': basis, 'unrealized': gain,
                                  'unrealized_pct': gain / basis * 100 if gain is not None and basis else None})
    return positions, missing


BROKER_TRANSACTION_TYPES = {
    'banktransactionincoming': 'bank_transfer_in',
    'banktransactionoutgoing': 'bank_transfer_out',
    'paymentoutbound': 'payment_out',
    'paymentinbound': 'payment_in',
    'paymentinboundapplepay': 'payment_in',
    'paymentinboundcreditcard': 'payment_in',
    'tradeinvoice': 'trade_invoice',
}

TRADE_SUBTITLES = {
    'acquisto': 'buy', 'achat': 'buy', 'buy': 'buy', 'kauf': 'buy',
    'vendita': 'sell', 'vente': 'sell', 'sell': 'sell', 'verkauf': 'sell',
}

TRANSACTION_TYPES = {
    'deposit': 'deposit', 'cashdeposit': 'deposit', 'incomingtransfer': 'deposit',
    'withdrawal': 'withdrawal', 'cashwithdrawal': 'withdrawal', 'outgoingtransfer': 'withdrawal',
    'dividend': 'dividend', 'dividendpayment': 'dividend',
    'interest': 'interest', 'interestpayment': 'interest', 'interestcredited': 'interest',
    'cardpayment': 'card_payment', 'cardtransaction': 'card_payment',
    'cardrefund': 'card_refund', 'buy': 'buy', 'sell': 'sell', 'trade': 'trade',
    'fee': 'fee', 'tax': 'tax',
}


def tag(value):
    return re.sub(r'[^a-z0-9]', '', value.lower()) if isinstance(value, str) and len(value) < 70 else ''


def transaction_category(row):
    event = tag(row.get('eventType'))
    subtitle = row.get('subtitle')
    label = subtitle.strip().casefold() if isinstance(subtitle, str) else ''
    if event in {'tradingtradeexecuted', 'orderexecuted'}:
        return TRADE_SUBTITLES.get(label, 'trade')
    if event == 'sspcorporateactioncash':
        return 'dividend' if label in {'dividendo', 'dividendi', 'dividend', 'dividende'} else 'corporate_action'
    if event == 'reactivationpush' and label in {
        'commissione', 'commissioni', 'fee', 'frais', 'gebühr',
    }:
        return 'fee'
    if event in BROKER_TRANSACTION_TYPES:
        return BROKER_TRANSACTION_TYPES[event]
    return next((TRANSACTION_TYPES[k] for field in ('type', 'eventType', 'category')
                 if (k := tag(row.get(field))) in TRANSACTION_TYPES), 'unknown')


def transactions(raw):
    rows = require(raw, list)
    result = []
    rejected = 0
    for row in rows[:500]:
        if not isinstance(row, dict):
            rejected += 1
            continue
        if row.get('deleted') is True or row.get('hidden') is True:
            continue
        date = timestamp(row.get('date', row.get('timestamp')))
        state = tag(row.get('status', row.get('state')))
        category = transaction_category(row)
        # An icon or title alone never establishes whether a flow was credited.
        amount, unit = money(row.get('amount'), currency(row.get('currency')))
        settled = state in {'completed', 'executed', 'settled', 'booked', 'credited', 'confirmed', 'paid'}
        if date is None or amount is None or not unit:
            rejected += 1
            continue
        if ((category in {'deposit', 'dividend', 'interest', 'card_refund', 'sell', 'bank_transfer_in'} and amount < 0)
                or (category == 'bank_transfer_out' and amount > 0)):
            category = 'unknown'
        if category in {'withdrawal', 'card_payment', 'buy', 'fee', 'tax'}:
            amount = -abs(amount)
        result.append({'date': date, 'category': category, 'amount': amount,
                       'currency': unit, 'settled': settled})
    return sorted(result, key=lambda row: row['date'], reverse=True), min(len(rows), 500), rejected


def interest_rate(raw):
    if raw is None:
        return None
    require(raw, dict)
    for field in ('annualRatePercent', 'interestRatePercent', 'annualPercentageRate'):
        if (value := number(raw.get(field))) is not None and 0 <= value <= 100:
            return value
    for field in ('annualRate', 'rate', 'interestRate'):
        candidate = raw.get(field)
        if isinstance(candidate, str) and re.fullmatch(r'\s*\d+(?:[,.]\d+)?\s*%\s*', candidate):
            value = number(candidate.strip().removesuffix('%').strip().replace(',', '.'))
            if value is not None and 0 <= value <= 100:
                return value
    return None


def observations(raw, kind):
    if isinstance(raw, list):
        rows = raw
    else:
        raw = require(raw, dict)
        key = 'priceAlarms' if kind == 'alerts' else 'orders'
        rows = raw.get(key, raw.get(kind, raw.get('items')))
    require(rows, list)
    result = []
    for row in rows[:100]:
        if not isinstance(row, dict) or not isin(row):
            continue
        price, unit = money(row.get('limitPrice', row.get('targetPrice', row.get('price'))),
                            currency(row.get('currency')))
        state = tag(row.get('status', row.get('state')))
        if kind == 'orders' and state in {'filled', 'executed', 'cancelled', 'canceled', 'expired', 'rejected'}:
            continue
        result.append({'isin': isin(row), 'price': price if unit else None, 'currency': unit,
                       'quantity': number(row.get('quantity', row.get('size'))),
                       'side': {'buy': 'Buy', 'sell': 'Sell'}.get(tag(row.get('side', row.get('type')))),
                       'state': state if state in {'active', 'open', 'pending', 'partiallyfilled', 'triggered'} else None})
    return result[:30]


def instruments(raw):
    rows = raw if isinstance(raw, list) else [require(raw, dict)]
    return [{'isin': isin(row), 'name': clean_label(row.get('name', row.get('title')))}
            for row in rows[:10] if isinstance(row, dict) and isin(row)]


def instrument_details(raw):
    raw = require(raw, dict)
    listings = raw.get('listings')
    units = {currency(listing.get('currencyId'))
             for listing in (listings if isinstance(listings, list) else [])
             if isinstance(listing, dict) and listing.get('slug') == 'TIB'}
    # Multiplication by quantity only applies to a price per unit.
    quote_unit = next(iter(units)) if len(units) == 1 and number(raw.get('priceFactor')) == 1 else None
    return {'instruments': instruments(raw), 'quote_currency': quote_unit}


def value_at_quote(position, quote):
    unit, price, instant = quote
    if position['currency'] and position['currency'] != unit:
        return position
    value = position['quantity'] * price
    basis = position['cost_basis']
    gain = value - basis if basis is not None else None
    return {**position, 'currency': unit, 'price': price, 'price_as_of': instant,
            'price_source': 'TIB', 'value': value, 'unrealized': gain,
            'unrealized_pct': gain / basis * 100 if gain is not None and basis else None}


def history(raw, securities=None):
    require(raw, dict)
    accounts = securities is not None
    series = []
    for i, (account, block) in enumerate(raw.items() if accounts else [(None, raw)], start=1):
        block = require(block, dict)
        unit = currency(block.get('currency')) or (securities.get(account) if accounts else None)
        points = require(block.get('points') if accounts else block.get('aggregates', block.get('points')), list)
        valid = {}
        for point in points:
            if not isinstance(point, dict):
                continue
            date = timestamp(point.get('timestamp', point.get('date', point.get('time'))))
            if accounts:
                cash, asset = number(point.get('cashBalance')), number(point.get('netValue'))
                value = cash + asset if cash is not None and asset is not None else None
            else:
                value = number(point.get('close', point.get('price')))
            if date and value is not None:
                valid[date] = value
        sorted_points = sorted(valid.items())
        if len(sorted_points) > 1000:
            # Retain both endpoints and sample deterministically for display.
            last = len(sorted_points) - 1
            sorted_points = [sorted_points[i * last // 999] for i in range(1000)]
        series.append({'label': f'Account {i}' if accounts else 'Close', 'currency': unit,
                       'points': sorted_points})
    return series
