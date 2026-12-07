"""Expand calendar rules in local wall time, with UTC identities."""
from datetime import date, datetime, timedelta, timezone
from calendar import monthrange
from itertools import islice
import re

from dateutil.rrule import rrulestr
from .availability import MONTHS

UTC = timezone.utc
DAY = timedelta(days=1)
PARTS = {
    'FREQ', 'INTERVAL', 'COUNT', 'UNTIL', 'BYDAY', 'BYMONTHDAY', 'BYMONTH', 'BYSETPOS',
    'BYWEEKNO', 'BYYEARDAY', 'WKST',
}
_EXPLICIT_END = re.compile(
    r"\b(?:fino\s+(?:al|alla|a)(?:\s+il)?|until|through)\s+"
    r"(?:(?P<iso>\d{4}-\d{2}-\d{2})|(?P<numeric>\d{1,2}/\d{1,2}(?:/\d{4})?)|"
    r"(?P<day>\d{1,2})\s+(?P<month>" + '|'.join(MONTHS) + r")(?:\s+(?P<year>\d{4}))?)\b",
    re.IGNORECASE,
)
_MONTH_END = re.compile(
    r'\bfino\s+(?:a|al)\s+(?P<month>' + '|'.join(MONTHS) + r')\b(?:\s+(?P<year>\d{4}))?', re.I)


def ambiguous_month_end(question):
    """A bare ending month needs an explicit inclusive or exclusive boundary."""
    match = _MONTH_END.search(question)
    if match and not re.match(r'\s*(?:,\s*)?(?:inclus\w*|compres\w*|esclus\w*)\b', question[match.end():], re.I):
        return match
    return None


def parse_rule(value, zone):
    if not isinstance(value, str) or len(value) > 500:
        raise ValueError('Regola di ricorrenza non valida')
    fields = {}
    for part in value.strip().upper().removeprefix('RRULE:').split(';'):
        key, sep, val = part.partition('=')
        if not sep or key not in PARTS or key in fields or not re.fullmatch(r'[A-Z0-9,+-]+', val):
            raise ValueError('Parte RRULE non supportata o ripetuta')
        fields[key] = val
    if fields.get('FREQ') not in {'DAILY', 'WEEKLY', 'MONTHLY', 'YEARLY'}:
        raise ValueError('FREQ deve essere DAILY, WEEKLY, MONTHLY o YEARLY')
    for key, maximum in (('INTERVAL', 366), ('COUNT', 10000)):
        if key in fields and (not fields[key].isdigit() or not 1 <= int(fields[key]) <= maximum):
            raise ValueError(f'{key} fuori dai limiti')
    for key, low, high in (('BYMONTH', 1, 12), ('BYMONTHDAY', -31, 31),
                           ('BYWEEKNO', -53, 53), ('BYYEARDAY', -366, 366),
                           ('BYSETPOS', -366, 366)):
        if key in fields:
            values = fields[key].split(',')
            if not all(re.fullmatch(r'[+-]?\d{1,3}', val) and low <= int(val) <= high and int(val) for val in values):
                raise ValueError(f'{key} fuori dai limiti')
    if 'BYDAY' in fields:
        for day in fields['BYDAY'].split(','):
            match = re.fullmatch(r'([+-]?\d{1,2})?(MO|TU|WE|TH|FR|SA|SU)', day)
            if not match or match[1] and (fields['FREQ'] not in {'MONTHLY', 'YEARLY'} or not 1 <= abs(int(match[1])) <= 53):
                raise ValueError('BYDAY non valido')
    if fields.get('WKST', 'MO') not in {'MO', 'TU', 'WE', 'TH', 'FR', 'SA', 'SU'}:
        raise ValueError('WKST non valido')
    if 'COUNT' in fields and 'UNTIL' in fields:
        raise ValueError('Scegli COUNT oppure UNTIL')
    if until := fields.get('UNTIL'):
        if re.fullmatch(r'\d{8}', until):
            day = date.fromisoformat(until)
            last = datetime.combine(day, datetime.max.time().replace(microsecond=0), zone)
            fields['UNTIL'] = last.astimezone(UTC).strftime('%Y%m%dT%H%M%SZ')
        elif not re.fullmatch(r'\d{8}T\d{6}Z', until):
            raise ValueError('UNTIL deve essere YYYYMMDD oppure YYYYMMDDTHHMMSSZ')
        datetime.strptime(fields['UNTIL'], '%Y%m%dT%H%M%SZ')
    return fields


def format_rule(fields):
    return ';'.join(f'{key}={value}' for key, value in fields.items())


def apply_requested_deadline(rule, start, zone, question):
    """Keep an explicit end date from the request when Gemini builds a rule."""
    matches = list(_EXPLICIT_END.finditer(question))
    if not matches:
        bare_month = _MONTH_END.search(question)
        qualifier = (re.match(r'\s*(?:,\s*)?(inclus\w*|compres\w*|esclus\w*)\b', question[bare_month.end():], re.I)
                     if bare_month else None)
        if not qualifier:
            return rule
        anchor = datetime.fromisoformat(start)
        local = anchor.astimezone(zone) if anchor.tzinfo else anchor
        month = MONTHS.index(bare_month['month'].casefold()) + 1
        year = int(bare_month['year']) if bare_month['year'] else local.year + (month < local.month)
        boundary = date(year, month, 1)
        boundary += timedelta(days=-1 if qualifier[1].casefold().startswith('esclus') else monthrange(year, month)[1]-1)
        question = f'fino al {boundary.isoformat()}'
        matches = list(_EXPLICIT_END.finditer(question))
    anchor = datetime.fromisoformat(start)
    local_start = (anchor.astimezone(zone) if anchor.tzinfo else anchor).date()
    deadlines = set()
    for match in matches:
        tail = question[match.end():]
        if re.match(r'(?:T\d|\s+(?:alle|ore|at|\d{1,2}:)\b)', tail, re.IGNORECASE):
            return rule  # A date with a specific time keeps the model's timed cutoff.
        if match['iso']:
            deadline = date.fromisoformat(match['iso'])
        else:
            if match['numeric']:
                day, month, *years = map(int, match['numeric'].split('/'))
                year = years[0] if years else None
            else:
                day = int(match['day'])
                month = MONTHS.index(match['month'].casefold()) + 1
                year = int(match['year']) if match['year'] else None
            deadline = date(year or local_start.year, month, day)
            if year is None and deadline < local_start:
                deadline = deadline.replace(year=deadline.year + 1)
        if re.match(r'\s*(?:,\s*)?(?:esclus[oa]|exclusive|excluded)\b', tail, re.IGNORECASE):
            deadline -= DAY
        deadlines.add(deadline)
    if len(deadlines) != 1:
        raise ValueError('Quale data di fine devo usare per la ricorrenza?')
    deadline = deadlines.pop()
    if deadline < local_start:
        raise ValueError('La fine della ricorrenza precede il primo appuntamento.')
    fields = parse_rule(rule, zone)
    if 'COUNT' in fields:
        raise ValueError('La richiesta indica una data di fine. Usa UNTIL al posto di COUNT.')
    fields['UNTIL'] = deadline.strftime('%Y%m%d')
    return format_rule(fields)


class Recurrence:
    def __init__(self, rule, anchor, zone):
        self.fields = parse_rule(rule, zone)
        self.anchor = datetime.fromisoformat(anchor)
        self.zone = zone
        self.wall = self.anchor.astimezone(zone).replace(tzinfo=None)
        options = {key: val for key, val in self.fields.items() if key not in {'UNTIL', 'COUNT'}}
        options.setdefault('WKST', 'MO')
        self.rule = rrulestr(format_rule(options), dtstart=self.wall)
        self.count = int(self.fields.get('COUNT', '0'))
        self.until = (
            datetime.strptime(self.fields['UNTIL'], '%Y%m%dT%H%M%SZ').replace(tzinfo=UTC)
            if 'UNTIL' in self.fields else None
        )

    def starts(self, lo, hi):
        """Yield the starts in [lo, hi), skipping wall times that do not exist."""
        if lo >= hi or self.until is not None and self.until < lo:
            return
        end_wall = hi.astimezone(self.zone).replace(tzinfo=None) + DAY
        if self.count:
            candidates = iter(self.rule)
        else:
            begin_wall = lo.astimezone(self.zone).replace(tzinfo=None) - DAY
            candidates = self.rule.xafter(begin_wall, inc=True)
        valid = 0
        for wall in candidates:
            if wall.year > 2200 or wall >= end_wall:
                break
            local = wall.replace(tzinfo=self.zone)
            start = self.anchor if wall == self.wall else local.astimezone(UTC)
            if start.astimezone(self.zone).replace(tzinfo=None) != wall:
                continue
            if self.until is not None and start > self.until:
                break
            valid += 1
            if self.count and valid > self.count:
                break
            if lo <= start < hi:
                yield start

    def ordinal(self, stamp):
        return sum(1 for _ in self.starts(self.anchor, stamp))


def bounded(starts, maximum=4000):
    rows = list(islice(starts, maximum + 1))
    if len(rows) > maximum:
        raise ValueError('Troppe occorrenze: scegli un intervallo più breve')
    return rows
