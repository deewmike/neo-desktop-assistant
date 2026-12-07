"""Private finance ownership and high-precision, deterministic consultation paths."""
import re
import unicodedata


EXPLICIT_SCOPE = re.compile(
    r'\b(?:trade republic|neo finance|dashboard finanziaria|mio conto broker|'
    r'mie (?:tre |prime |ultime )?posizioni|mio portafoglio|(?:miei|miei ultimi) investimenti|'
    r'(?:mie|mia) (?:finanze|situazione finanziaria))\b')


def normalized(text):
    return ' '.join(''.join(c for c in unicodedata.normalize('NFKD', text.lower())
                            if not unicodedata.combining(c)).replace('’', "'").split()).strip(' .!?')


def explicit_scope(question):
    return EXPLICIT_SCOPE.search(normalized(question)) is not None


def candidate(question):
    text = normalized(question)
    if re.search(r"^(?:(?:neo|ciao)[ ,]+)?(?:cos'e|che cos'e|cosa (?:sono|significa|vuol dire)|come funzionano?|definisci|spiegami|che differenza)\b", text):
        # A question with both a definition and a personal consultation is private.
        return bool(re.search(r'\b(?:mio|mia|miei|mie|ho|abbiamo)\b', text)) and bool(
            re.search(r'\b(?:conto|depositi|prelievi|azioni|etf|liquidita|portafoglio|transazioni|dividendi|interessi)\b', text))
    if EXPLICIT_SCOPE.search(text):
        return True
    if re.search(r'\b(?:compra|acquista|vendi|preleva|inserisci|cancella)\b.*\b(?:azioni|etf|ordini?|alert|titoli|strumenti finanziari)\b', text):
        return True
    return bool(re.search(
        r'\b(?:liquidita|(?:mio |del |il |sul |al |nel )portafoglio|le (?:ultime|mie) transazioni|'
        r'ordini (?:attivi|aperti)|'
        r'(?:cerca|trova) (?:un |una |l\x27|le |il )?(?:etf|azion\w+|obbligazion\w+|isin)|'
        r'(?:quanto|quanti) (?:ho|abbiamo) .*\b(?:conto|dividendi|interessi|carta)|'
        r'alert di prezzo|(?:quante|quanto) .*\b(?:investito|azioni ho)|'
        r"(?:andamento|storico|prezzo) di [\w .&-]+ (?:nell'ultimo|negli ultimi|quest'anno))\b", text))


def blocked(question):
    text = re.sub(r'\b[a-z]{2}[a-z0-9]{9}[0-9]\b', '', normalized(question))
    return bool(re.search(
        r"\b(?:pin|otp|password|credenziali|iban|cookie|api[ -]?key|token di sessione|"
        r"compra|acquista|vendi|preleva|bonifica|bonifico|annulla|cancella|crea un alert|"
        r"inserisci un ordine|imposta un alert|bonificami)\b|(?:\d[ -]?){8,}|[a-z0-9_-]{32,}", text))


def period_args(text):
    if re.search(r"\b(?:quest'anno|questo anno|anno corrente)\b", text):
        return {'period': 'year'}
    if re.search(r"\b(?:questo mese|mese corrente)\b", text):
        return {'period': 'month'}
    return {}


def direct(question):
    text = normalized(question)
    text = re.sub(r'^(?:neo[, ]+|per favore[ ,]+|puoi\s+|potresti\s+|mi dici\s+|dimmi\s+)+', '', text)
    text = text.removesuffix(' per favore')
    if blocked(text) or re.search(r'[;!?]|\b(?:e poi|dopodiche)\b', text):
        return None
    if re.fullmatch(r'(?:apri|mostra(?:mi)?) (?:la )?(?:dashboard (?:finanziaria|finance)|neo finance)', text):
        return 'finance_show_dashboard', {}
    if re.fullmatch(r'quant[ao] (?:ho (?:sul conto|disponibile sul conto)|liquidita ho(?: disponibile)?(?: sul conto)?)', text):
        return 'finance_cash_balance', {}
    if re.fullmatch(r"(?:qual e il tasso (?:di interesse|d'interesse) (?:sulla|della) liquidita)", text):
        return 'finance_interests', {'mode': 'rate'}
    if re.fullmatch(r'quanto vale (?:il )?(?:mio )?portafoglio', text):
        return 'finance_summary', {}
    if re.fullmatch(r'(?:mostra(?:mi)?|visualizza|apri) (?:il )?(?:mio )?portafoglio', text):
        return 'finance_show_dashboard', {}
    if re.fullmatch(r'(?:quali ordini ho (?:attualmente )?aperti|(?:mostrami|elenca) gli ordini (?:attivi|aperti))', text):
        return 'finance_orders', {}
    if re.fullmatch(r"(?:quanto ho ricevuto (?:di|in) (?:dividendi|interessi)|quanto ho speso)(?: (?:quest'anno|questo mese))?(?: con la carta)?", text):
        if 'dividendi' in text:
            return 'finance_dividends', period_args(text)
        if 'interessi' in text:
            return 'finance_interests', {'mode': 'credited', **period_args(text)}
        if 'con la carta' in text:
            return 'finance_transactions', {'category': 'card_payment', **period_args(text)}
    if re.fullmatch(r'fammi (?:un )?riepilogo della mia situazione finanziaria', text):
        return 'finance_summary', {}
    if re.fullmatch(r"(?:mostrami|fammi vedere) l'andamento (?:dei miei investimenti|del (?:mio )?portafoglio)", text):
        return 'finance_show_chart', {'type': 'history'}
    if re.fullmatch(r'(?:fammi|mostrami) un grafico della distribuzione del (?:mio )?portafoglio', text):
        return 'finance_show_chart', {'type': 'allocation'}
    numerals = {'uno': 1, 'una': 1, 'due': 2, 'tre': 3, 'quattro': 4, 'cinque': 5, 'dieci': 10}
    match = re.fullmatch(r'(?:mostrami|elenca) le ultime (?:(\w+) )?transazioni', text)
    if match:
        size = match[1]
        if size is None or size in numerals or (size.isascii() and size.isdigit() and len(size) <= 2 and 1 <= int(size) <= 20):
            return 'finance_transactions', {'limit': numerals.get(size) or int(size or 5)}
    match = re.fullmatch(r'quali sono le mie (\w+) posizioni piu grandi', text)
    if match and match[1] in numerals:
        return 'finance_portfolio', {'limit': numerals[match[1]]}
    for phrase, kind in (('etf', 'fund'), ('azione', 'stock'), ('obbligazione', 'bond'), ('criptovaluta', 'crypto')):
        match = re.fullmatch(rf"(?:cerca|trova) (?:(?:un|una|il|le) |l')?{phrase} (.+)", text)
        if match and len(match[1]) <= 100:
            return 'finance_search_instrument', {'query': match[1], 'kind': kind}
    match = re.fullmatch(
        r"(?:[Mm]ostrami|[Vv]isualizza) l['’]andamento di ((?:[A-Z][\w.&-]*)(?: (?:[A-Z][\w.&-]*))*) nell['’]ultimo anno[.!?]?",
        question.strip())
    if match and len(match[1]) <= 60:
        return 'finance_instrument_history', {'query': match[1], 'range': '1y'}
    return None
