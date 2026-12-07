"""Limit tool exposure for standalone calendar lookups."""
import re

_SUBJECT = re.compile(r'\b(?:impegn[io]|appuntament[io]|promemoria|event[io]|agenda|calendario)\b')
_LOOKUP = re.compile(r'^(?:neo[,:]?\s+)?(?:quali|che|cosa|quando|quanti|mostrami|elenca|dimmi)\b')
_OTHER = re.compile(
    r'\b(?:e poi|e anche|aggiungi|annulla|cancella|crea|modifica|organizza|pianifica|'
    r'sposta|salva|apri|capit[oa]|invia|mail|email|document[oi]|file|online|web|spiega|'
    r'schermo|webcam|3d|vocale|trova)\b'
)
_PLAIN_WORDS = set((
    'neo quali che cosa quando quanti quante mostrami mostra elenca dimmi sono ho hai i il gli la '
    'miei mie impegni appuntamenti agenda calendario oggi domani dopodomani in nel nella di del '
    'stasera pomeriggio pomeriggi mattina mattino sera questa questo prossima prossimo settimana '
    'per favore da a fino programmi mi puoi vedere dire risultano'
).split())


def calendar_lookup(question):
    text = question.casefold().strip()
    return len(text) <= 240 and bool(_LOOKUP.search(text) and _SUBJECT.search(text) and not _OTHER.search(text))


def plain_calendar_lookup(question):
    return calendar_lookup(question) and set(re.findall(r'\b\w+\b', question.casefold())) <= _PLAIN_WORDS


