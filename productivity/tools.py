import asyncio
from calendar import monthrange
from datetime import datetime, timedelta
import re
import time
from zoneinfo import ZoneInfo

from core.router import Route
from productivity.availability import MONTHS, PERIODS, day_range, days_reply, describe_day, recognize_whole_days
from productivity.calendar import operation_key
from productivity.read_routing import calendar_lookup, plain_calendar_lookup
from productivity.recurrence import ambiguous_month_end, apply_requested_deadline
from tools.tool_manager import Tool, string

PROMPT = """Per il calendario usa agenda_*, anche dopo un chiarimento. Ricava date relative dal contesto o da agenda_now; «e mezza» = 30 minuti. Prima di scrivere chiarisci date ambigue, compreso se «fino a dicembre» include dicembre. Recupera i dettagli dai turni precedenti.
Serie: una agenda_create, start alla prima occorrenza, rrule con FREQ, INTERVAL e BYDAY pertinenti. COUNT per il numero di ripetizioni; UNTIL=YYYYMMDD per la data finale inclusa nel fuso locale. Copia la data esplicita dalla richiesta. Anticipo: notify_minutes, anche 0.
Modifica o cancellazione: usa gli ID da agenda_list. single = ID occorrenza; future = ID prima occorrenza coinvolta; series = ID serie. Chiarisci lo scope ambiguo. Se serve conferma, descrivi l'operazione e chiedi «Confermo». Solo dopo un nuovo turno di conferma invia il codice del backend ad agenda_confirm. Segnala conflicts ed exceptions_removed quando presenti.
agenda_plan: chiedi fasce mancanti, preview per proposta, save solo se richiesto. Per le giornate interamente libere usa agenda_free_days.
Posta: destinatari espliciti, email_draft prepara la bozza, invio con conferma nel browser."""


def register_productivity_tools(tools, p, context):
    deadline_drafts = {}

    def request_deadline(question, session):
        match = ambiguous_month_end(question)
        if not match:
            return None
        month = match['month'].casefold()
        turns = context.sessions[session]
        deadline_drafts[session] = (time.monotonic() + 300, question, match, turns)
        return f'Vuoi includere tutto {month} nella ricorrenza, oppure terminarla prima che inizi il mese?'

    def calendar_clarification(question, session):
        pending = deadline_drafts.pop(session, None)
        if pending and pending[0] > time.monotonic() and context.sessions.get(session) is pending[3]:
            _, original, match, _ = pending
            month_name = match['month'].casefold()
            today = datetime.now(ZoneInfo(p.store.zone)).date()
            month = MONTHS.index(month_name) + 1
            year = int(match['year']) if match['year'] else today.year + (month < today.month)
            text = ' '.join(question.casefold().strip(' .!?').split())
            included = re.fullmatch(r'(?:(?:s[ìi],? )?(?:includi|includilo|includila|compreso|incluso)(?: (?:anche|tutto))?(?: ' + month_name + r')?|s[ìi])', text)
            excluded = re.fullmatch(r'(?:(?:no,? )?(?:escludi|escludilo|escluso)(?: ' + month_name + r')?|no)', text)
            if included or excluded:
                boundary = today.replace(year=year, month=month, day=1)
                boundary += timedelta(days=monthrange(year, month)[1]-1 if included else -1)
                return original[:match.start()] + f'fino al {boundary.isoformat()} incluso' + original[match.end():], None
            if re.fullmatch(r'(?:fino\s+al\s+)?\d{1,2}\s+' + month_name + r'(?:\s+\d{4})?(?:\s+incluso)?', text):
                day = int(re.search(r'\d+', text)[0])
                explicit_year = re.search(r'\b\d{4}\b', text)
                try:
                    boundary = today.replace(year=int(explicit_year[0]) if explicit_year else year, month=month, day=day)
                except ValueError:
                    deadline_drafts[session] = pending
                    return question, 'Qual è la data di fine valida per la ricorrenza?'
                return original[:match.start()] + f'fino al {boundary.isoformat()} incluso' + original[match.end():], None
        if (re.match(r'^(?:mi\s+puoi\s+|puoi\s+|potresti\s+)?(?:metti|aggiungi|salva|programma|inserisci|crea|sposta|modifica|prolunga)\b', question, re.I)
                and re.search(r'\b(?:agenda|calendario|serie|ricorrenza|appuntamento|lezione|impegno)\b', question, re.I)
                and re.search(r'\b(?:ogni|tutti|tutte|serie|ricorren\w*)\b', question, re.I)):
            return question, request_deadline(question, session)
        return question, None

    tools.calendar_clarification = calendar_clarification

    def register(name, desc, props, required, fn):
        async def handler(args, ctx):
            context.private_turn = True
            if name.startswith('agenda_'):
                context.calendar_turn = True
            try:
                return await fn(args, ctx)
            except (ValueError, TypeError, KeyError, OverflowError) as exc:
                return {'ok': False, 'error': str(exc)[:250]}
        tools.register(Tool(name, Route.ACTION, desc, props, required, handler))

    def integer(description, minimum, maximum):
        return {'type': 'integer', 'description': description, 'minimum': minimum, 'maximum': maximum}

    async def clock(a, ctx):
        local = datetime.now(ZoneInfo(p.store.zone))
        today = local.date()
        monday = today - timedelta(days=today.weekday())
        return {'ok': True, 'now': local.isoformat(), 'timezone': p.store.zone,
                'today': today.isoformat(), 'weekday': today.weekday(),
                'week_start': monday.isoformat(), 'week_end_exclusive': (monday + timedelta(days=7)).isoformat()}

    async def listing(a, ctx):
        rows = await asyncio.to_thread(p.store.list, a['start'], a['end'])
        zone = ZoneInfo(p.store.zone)
        items = [dict(row) for row in rows[:50]]
        for item in items:
            for field in ('start', 'end'):
                item[field] = datetime.fromisoformat(item[field]).astimezone(zone).isoformat()
        result = {'ok': True, 'items': items, 'truncated': len(rows) > 50}
        if items and plain_calendar_lookup(ctx.user_text):
            lines = ['Hai un impegno in agenda.' if len(rows) == 1 else f'Hai {len(rows)} impegni in agenda.']
            for item in items:
                start = datetime.fromisoformat(item['start'])
                when = f'{describe_day(start.date())} alle {start:%H:%M}'
                if item['end']:
                    end = datetime.fromisoformat(item['end'])
                    when += f' fino alle {end:%H:%M}' if end.date() == start.date() else f' fino a {describe_day(end.date())} alle {end:%H:%M}'
                lines.append(f"- {item['title']} · {when}.")
            if result['truncated']:
                lines.append('Sono mostrati i primi 50 impegni.')
            result['local_reply'] = '\n'.join(lines)
        return result

    async def create(a, ctx):
        if reply := request_deadline(ctx.user_text, ctx.session_id):
            return {'ok': False, 'deadline_clarification': reply}
        if a.get('rrule'):
            rule = apply_requested_deadline(a['rrule'], a['start'], ZoneInfo(p.store.zone), ctx.user_text)
            a = dict(a, rrule=rule)
        item = await asyncio.to_thread(p.store.item, a, key=operation_key(ctx.request_id, 'create', a))
        result = {'ok': True, 'item': item}
        if a.get('rrule'):
            zone = ZoneInfo(p.store.zone)
            start = datetime.fromisoformat(item['start']).astimezone(zone)
            reply = f"Ho salvato la serie «{item['title']}». Il primo appuntamento è il {start:%d/%m/%Y} alle {start:%H:%M}."
            if item.get('conflicts'):
                reply += ' Alcune occorrenze si sovrappongono a impegni già in agenda.'
            result['local_reply'] = reply
        return result

    async def update(a, ctx):
        if reply := request_deadline(ctx.user_text, ctx.session_id):
            return {'ok': False, 'deadline_clarification': reply}
        params = dict(a)
        ident = params.pop('id')
        scope = params.pop('scope', 'single')
        if not params:
            raise ValueError('Indica almeno un campo da modificare')
        if params.get('rrule'):
            start = params.get('start')
            if not start:
                current = await asyncio.to_thread(p.store.get, ident)
                start = current['start']
            params['rrule'] = apply_requested_deadline(params['rrule'], start, ZoneInfo(p.store.zone), ctx.user_text)
        if scope != 'single':
            pending = await asyncio.to_thread(p.store.prepare, ctx.session_id, ctx.request_id, 'update', ident, scope, params)
            return {'ok': False, 'confirmation_required': True, **pending}
        item = await asyncio.to_thread(p.store.change, ident, params, scope,
                                       key=operation_key(ctx.request_id, 'update', a))
        return {'ok': True, 'item': item}

    async def delete(a, ctx):
        pending = await asyncio.to_thread(p.store.prepare, ctx.session_id, ctx.request_id, 'delete',
                                          a['id'], a.get('scope', 'single'))
        return {'ok': False, 'confirmation_required': True, **pending}

    async def confirm(a, ctx):
        code = a['code']
        match = re.fullmatch(r'(?:s[ìi][, ]+)?(?:confermo|conferma)(?:[ ,]+([0-9]{6}))?[.!]?',
                             ctx.user_text.strip().lower())
        if not match or match[1] is not None and match[1] != code:
            return {'ok': False, 'error': 'Per confermare, rispondi «Confermo» in un nuovo turno.'}
        return await asyncio.to_thread(p.store.confirm, ctx.session_id, ctx.request_id, code)

    async def free(a, ctx):
        slots = await asyncio.to_thread(p.store.free, a['start'], a['end'], a['minutes'])
        return {'ok': True, 'slots': slots[:50], 'truncated': len(slots) > 50}

    async def free_days(a, ctx=None):
        today = datetime.now(ZoneInfo(p.store.zone)).date()
        start, end = day_range(today, a['period'])
        days = await asyncio.to_thread(p.store.free_days, start.isoformat(), end.isoformat())
        return {'ok': True, 'days': [day.isoformat() for day in days],
                'local_reply': days_reply(start, end, days)}

    async def local_day_query(question):
        period = recognize_whole_days(question)
        if period is None:
            return None
        context.private_turn = True
        context.calendar_turn = True
        return await free_days({'period': period})

    tools.local_day_query = local_day_query

    def calendar_lookup_prompt(question):
        if not calendar_lookup(question):
            return None
        today = datetime.now(ZoneInfo(p.store.zone)).date()
        return (
            'Sei NEO. Consulta il calendario con agenda_list, senza scrivere testo prima della chiamata. '
            f'Fuso: {p.store.zone}. Oggi: {today}. Domani: {today + timedelta(days=1)}. '
            'Pomeriggio: dalle 12:00 alle 18:00. Usa date ISO locali, fine esclusa. '
            'Se la domanda è ambigua chiedi un dettaglio. Usa il risultato per rispondere in italiano.'
        )

    tools.calendar_lookup_prompt = calendar_lookup_prompt

    def calendar_date_context():
        today = datetime.now(ZoneInfo(p.store.zone)).date()
        return f'Calendario: oggi è {today}, domani è {today + timedelta(days=1)}, fuso {p.store.zone}.'

    tools.calendar_date_context = calendar_date_context

    async def plan(a, ctx):
        return await asyncio.to_thread(p.store.plan, a, key=operation_key(ctx.request_id, 'plan', a))

    async def exceptions(a, ctx):
        changes = await asyncio.to_thread(p.store.exceptions, a['id'])
        return {'ok': True, 'exceptions': changes[:50], 'truncated': len(changes) > 50}

    async def show(a, ctx):
        return await p.open('calendar')

    async def mail_show(a, ctx):
        return await p.open('mail')

    async def search(a, ctx):
        return {'ok': True, 'untrusted_email_metadata': await asyncio.to_thread(p.gmail.search, a['query'], 8)}

    async def read(a, ctx):
        result = await asyncio.to_thread(p.gmail.read, a['id'])
        result['body'] = result['body'][:6000]
        return {'ok': True, 'untrusted_email': result}

    async def draft(a, ctx):
        ident = await asyncio.to_thread(p.store.draft, a['recipient'], a['subject'], a['body'])
        await p.open('mail')
        return {'ok': True, 'draft_id': ident, 'status': 'pending_manual_confirmation'}

    date = string('Data e ora ISO, con offset UTC in caso di ora ambigua', 40)
    title = string('Titolo', 250)
    ident = string('ID ricavato dal calendario', 100)
    scope = string('Una occorrenza, quella indicata e tutte le future, oppure tutta la serie',
                   10, enum=['single', 'future', 'series'])
    fields = {
        'kind': string('Tipo', 12, enum=['event', 'reminder']), 'title': title,
        'start': date, 'end': date, 'notify': date, 'notes': string('Note'),
        'rrule': string('Regola RRULE. Per una data di fine inclusiva usa UNTIL=YYYYMMDD con la data richiesta.', 500),
        'notify_minutes': integer('Minuti di anticipo precedenti ogni occorrenza', 0, 10080),
    }
    range_fields = {'start': date, 'end': date}
    duration = integer('Durata minima in minuti', 1, 1440)
    register('agenda_now', 'Data, ora e settimana correnti nel fuso del calendario.', {}, [], clock)
    register('agenda_list', 'Elenca gli impegni fra inizio e fine esclusa.', range_fields, list(range_fields), listing)
    register('agenda_create', 'Crea evento o promemoria singolo o ricorrente.', fields, ['kind', 'title', 'start'], create)
    register('agenda_update', 'Modifica un evento o una serie. Indica solo i campi da cambiare.', {'id': ident, 'scope': scope, **fields}, ['id'], update)
    register('agenda_delete', 'Prepara la cancellazione da far confermare all’utente.', {'id': ident, 'scope': scope}, ['id'], delete)
    register('agenda_confirm', 'Applica la modifica in attesa usando il codice del backend dopo una conferma esplicita dell’utente.', {'code': string('Codice di conferma a 6 cifre', 6)}, ['code'], confirm)
    register('agenda_exceptions', 'Mostra le eccezioni e le occorrenze cancellate di una serie.', {'id': ident}, ['id'], exceptions)
    register('agenda_free', 'Cerca finestre libere di almeno la durata indicata.', {**range_fields, 'minutes': duration}, ['start', 'end', 'minutes'], free)
    register('agenda_free_days', 'Trova giornate interamente libere, senza eventi o promemoria.',
             {'period': string('Oggi, domani, questa o la prossima settimana', 16, enum=list(PERIODS))},
             ['period'], free_days)
    plan_fields = {**range_fields, 'title': title, 'minutes': duration, 'count': integer('Numero di sessioni', 1, 30),
                   'day_start': string('Inizio fascia giornaliera HH:MM', 5), 'day_end': string('Fine fascia giornaliera HH:MM', 5),
                   'mode': string('Proponi o salva', 7, enum=['preview', 'save'])}
    register('agenda_plan', 'Pianifica sessioni senza sovrapposizioni nella fascia giornaliera.', plan_fields, list(plan_fields), plan)
    register('agenda_show', 'Apri il calendario grafico locale.', {}, [], show)
    register('email_show', 'Apri la gestione email locale.', {}, [], mail_show)
    if p.cloud_mail:
        register('email_search', 'Cerca email Gmail.', {'query': string('Query Gmail', 500)}, ['query'], search)
        register('email_read', 'Leggi un’email per ID ottenuto da email_search.', {'id': string('ID Gmail', 128)}, ['id'], read)
        register('email_draft', 'Prepara una bozza locale.', {'recipient': string('Indirizzo completo', 320),
                 'subject': string('Oggetto', 250), 'body': string('Testo', 12000)}, ['recipient', 'subject', 'body'], draft)
