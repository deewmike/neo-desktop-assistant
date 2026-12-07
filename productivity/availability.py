"""Recognize simple whole-day questions without interpreting other requests."""
from datetime import timedelta
import re

WEEKDAYS = ('lunedì', 'martedì', 'mercoledì', 'giovedì', 'venerdì', 'sabato', 'domenica')
MONTHS = ('gennaio', 'febbraio', 'marzo', 'aprile', 'maggio', 'giugno',
          'luglio', 'agosto', 'settembre', 'ottobre', 'novembre', 'dicembre')
PERIODS = ('today', 'tomorrow', 'this_week', 'next_week')
ASK = set('quando che quale quali dimmi mostra mostrami sapere'.split())
DAY = set('giorno giorni giornata giornate'.split())
FREE = set('libero liberi libera libere'.split())
OTHER_WORDS = set((
    'neo per favore mi puoi dire vorrei ho abbiamo sono sarò sarei è risultano '
    'restano rimangono c ci e la le il i una un delle dei della di tutta tutte tutto tutti '
    'intera intere intero interi completamente interamente del nel nella in questa quest sta presente '
    'corrente settimana prossima seguente oggi domani senza impegni miei mie'
).split())


def recognize_whole_days(question):
    words = set(re.findall(r'\b\w+\b', question.casefold()))
    if not (words & ASK or question.rstrip().endswith('?')):
        return None
    if not words & DAY or not (words & FREE or {'senza', 'impegni'} <= words):
        return None
    if words - ASK - DAY - FREE - OTHER_WORDS:
        return None
    periods = []
    if 'oggi' in words:
        periods.append('today')
    if 'domani' in words:
        periods.append('tomorrow')
    if 'settimana' in words:
        following = bool(words & {'prossima', 'seguente'})
        current = bool(words & {'questa', 'quest', 'sta', 'presente', 'corrente'})
        if following == current:
            return None
        periods.append('next_week' if following else 'this_week')
    return periods[0] if len(periods) == 1 else None


def day_range(today, period):
    monday = today - timedelta(days=today.weekday())
    if period == 'today':
        return today, today + timedelta(days=1)
    if period == 'tomorrow':
        return today + timedelta(days=1), today + timedelta(days=2)
    if period == 'this_week':
        return today, monday + timedelta(days=7)
    if period == 'next_week':
        return monday + timedelta(days=7), monday + timedelta(days=14)
    raise ValueError('Periodo non valido')


def describe_day(day):
    return f'{WEEKDAYS[day.weekday()]} {day.day} {MONTHS[day.month - 1]}'


def days_reply(start, end, days):
    when = describe_day(start)
    if end - start > timedelta(days=1):
        when += f' a {describe_day(end - timedelta(days=1))}'
    if not days and end - start == timedelta(days=1):
        return f'{when.capitalize()} hai almeno un impegno in calendario.'
    if not days:
        return f'Non risultano giornate interamente libere nel calendario da {when}.'
    if len(days) == (end - start).days:
        if len(days) == 1:
            return f'Hai tutta la giornata libera {when}.'
        return f'Hai tutta la giornata libera ogni giorno da {when}.'
    return 'Hai la giornata interamente libera: ' + ', '.join(map(describe_day, days)) + '.'
