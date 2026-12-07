"""SQLite calendar operations shared by the HTTP interface, tools and scheduler."""
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
from uuid import uuid4
from zoneinfo import ZoneInfo

from .recurrence import DAY, Recurrence, bounded, format_rule

UTC = timezone.utc
SECOND = timedelta(seconds=1)
MAX_LEAD = 10080
CATCH_UP = DAY
SCOPES = {'single', 'future', 'series'}
ITEM_FIELDS = {'kind', 'title', 'start', 'end', 'notify', 'notes', 'rrule', 'notify_minutes'}


def stamp(dt):
    return dt.astimezone(UTC).isoformat(timespec='seconds')


def utc(value, zone):
    if not isinstance(value, str) or not value:
        raise ValueError('Data o ora non valida')
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        local_zone = ZoneInfo(zone)
        local = dt.replace(tzinfo=local_zone)
        if local.astimezone(UTC).astimezone(local_zone).replace(tzinfo=None) != dt:
            raise ValueError('Orario inesistente per cambio ora legale')
        if local.utcoffset() != local.replace(fold=1).utcoffset():
            raise ValueError('Orario ambiguo: specificare offset UTC')
        dt = local
    return stamp(dt)


def parse(value):
    return datetime.fromisoformat(value)


def now():
    return stamp(datetime.now(UTC))


def occurrence_id(series_id, original):
    return f'{series_id}@{original}'


def split_id(ident, zone):
    head, sep, tail = ident.partition('@')
    return (head, utc(tail, zone)) if sep else (head, None)


def overlap(item, lo, hi):
    start = parse(item['start'])
    return start < hi and (start >= lo or item.get('end') and parse(item['end']) > lo)


def dump(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':'))


def operation_key(request_id, name, data):
    return sha256(dump([request_id, name, data]).encode()).hexdigest()


class Calendar:
    @staticmethod
    def migrate_calendar(c):
        c.executescript("""
        CREATE TABLE IF NOT EXISTS calendar_series(
          item_id TEXT PRIMARY KEY REFERENCES items(id) ON DELETE CASCADE,
          zone TEXT NOT NULL, anchor TEXT NOT NULL, rule TEXT NOT NULL,
          first_key TEXT, stop_key TEXT, lead INTEGER);
        CREATE TABLE IF NOT EXISTS calendar_exceptions(
          series_id TEXT NOT NULL REFERENCES calendar_series(item_id) ON DELETE CASCADE,
          occurrence TEXT NOT NULL, replacement TEXT,
          PRIMARY KEY(series_id, occurrence));
        CREATE TABLE IF NOT EXISTS calendar_operations(
          key TEXT PRIMARY KEY, payload TEXT NOT NULL, result TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS calendar_confirmation(
          session TEXT PRIMARY KEY, code TEXT NOT NULL, request TEXT NOT NULL, payload TEXT NOT NULL,
          title TEXT NOT NULL, snapshot TEXT NOT NULL, expires TEXT NOT NULL, result TEXT);
        CREATE TABLE IF NOT EXISTS calendar_state(key TEXT PRIMARY KEY, value TEXT NOT NULL);
        """)

    def _values(self, data, zone=None):
        if not isinstance(data, dict) or set(data) - ITEM_FIELDS:
            raise ValueError('Campi dell’evento non validi')
        zone = zone or self.zone
        kind = data.get('kind', 'event')
        title = data.get('title')
        notes = data.get('notes') or ''
        if (kind not in ('event', 'reminder') or not isinstance(title, str) or not title.strip()
                or len(title.strip()) > 250 or not isinstance(notes, str) or len(notes) > 4000):
            raise ValueError('Evento non valido')
        start = utc(data.get('start'), zone)
        end = utc(data['end'], zone) if data.get('end') else None
        if end and (end <= start or kind == 'reminder'):
            raise ValueError('Fine successiva all’inizio, consentita solo per gli eventi')
        if end and parse(end) - parse(start) > 366 * DAY:
            raise ValueError('Durata oltre un anno')
        lead = data.get('notify_minutes')
        if lead == '':
            lead = None
        if lead is not None and (type(lead) is not int or not 0 <= lead <= MAX_LEAD):
            raise ValueError('Anticipo notifica fra 0 e 10080 minuti')
        notify = utc(data['notify'], zone) if data.get('notify') else None
        if lead is not None:
            notify = stamp(parse(start) - timedelta(minutes=lead))
        elif kind == 'reminder' and notify is None:
            notify = start
        return dict(kind=kind, title=title.strip(), start=start, end=end, notify=notify, notes=notes)

    def _series_for(self, data, values, zone):
        rule = data.get('rrule')
        if not rule:
            return None
        anchor = values['start']
        if not 1900 <= parse(anchor).year <= 2200:
            raise ValueError('Anno di inizio ricorrenza fuori intervallo')
        recurrence = Recurrence(rule, anchor, ZoneInfo(zone))
        start = parse(anchor)
        if next(recurrence.starts(start, start + SECOND), None) is None:
            raise ValueError('La data iniziale deve corrispondere alla regola di ricorrenza')
        if values['end'] and parse(values['end']) - start > 7 * DAY:
            raise ValueError('Durata massima di un’occorrenza: 7 giorni')
        if recurrence.fields.get('UNTIL') and recurrence.until.year > 2200:
            raise ValueError('Anno di termine ricorrenza fuori intervallo')
        lead = self._lead(values)
        return dict(zone=zone, anchor=anchor, rule=format_rule(recurrence.fields),
                    first_key=None, stop_key=None, lead=lead)

    @staticmethod
    def _lead(values):
        if not values['notify']:
            return None
        delta = (parse(values['start']) - parse(values['notify'])).total_seconds()
        if delta < 0 or delta % 60 or delta > MAX_LEAD * 60:
            raise ValueError('Per la serie indica un anticipo intero fra 0 e 10080 minuti')
        return int(delta / 60)

    @staticmethod
    def _row(c, ident):
        row = c.execute('SELECT * FROM items WHERE id=?', (ident,)).fetchone()
        if not row:
            raise ValueError('ID non trovato')
        return dict(row)

    @staticmethod
    def _series(c, ident):
        row = c.execute('SELECT * FROM calendar_series WHERE item_id=?', (ident,)).fetchone()
        return dict(row) if row else None

    @staticmethod
    def _save_item(c, ident, values, fired=0):
        c.execute("""INSERT INTO items(id,kind,title,start,end,notify,notes,fired)
            VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET kind=excluded.kind,
            title=excluded.title,start=excluded.start,end=excluded.end,notify=excluded.notify,
            notes=excluded.notes,fired=excluded.fired""",
            (ident, *(values[k] for k in ('kind', 'title', 'start', 'end', 'notify', 'notes')), fired))

    @staticmethod
    def _save_series(c, ident, info):
        c.execute("""INSERT INTO calendar_series VALUES(?,?,?,?,?,?,?)
            ON CONFLICT(item_id) DO UPDATE SET zone=excluded.zone,anchor=excluded.anchor,rule=excluded.rule,
            first_key=excluded.first_key,stop_key=excluded.stop_key,lead=excluded.lead""",
            (ident, *(info[k] for k in ('zone', 'anchor', 'rule', 'first_key', 'stop_key', 'lead'))))
        c.execute("INSERT OR REPLACE INTO calendar_state VALUES('rescan','1')")

    @staticmethod
    def _recurrence(info):
        return Recurrence(info['rule'], info['anchor'], ZoneInfo(info['zone']))

    @staticmethod
    def _instance(row, info, original):
        start = parse(original)
        duration = parse(row['end']) - parse(row['start']) if row['end'] else None
        return dict(row, start=original, end=stamp(start + duration) if duration is not None else None,
                    notify=stamp(start - timedelta(minutes=info['lead'])) if info['lead'] is not None else None)

    @staticmethod
    def _decorate(row, info, original, exception=False):
        ident = row['id']
        lead = info['lead']
        if exception:
            delta = ((parse(row['start']) - parse(row['notify'])).total_seconds() if row.get('notify') else -1)
            lead = int(delta / 60) if delta >= 0 and not delta % 60 else None
        return dict(row, id=occurrence_id(ident, original) if original else ident, series_id=ident,
                    occurrence=original, series_start=info['first_key'] or info['anchor'],
                    rrule=info['rule'], notify_minutes=lead,
                    recurrence_zone=info['zone'], exception=exception)

    def _stamp_in_series(self, info, original):
        if (info['first_key'] and original < info['first_key']
                or info['stop_key'] and original >= info['stop_key']):
            return False
        dt = parse(original)
        return next(self._recurrence(info).starts(dt, dt + SECOND), None) is not None

    def _occurrence(self, c, row, info, original, *, include_cancelled=False):
        if not self._stamp_in_series(info, original):
            raise ValueError('Occorrenza non trovata')
        change = c.execute('SELECT replacement FROM calendar_exceptions WHERE series_id=? AND occurrence=?',
                           (row['id'], original)).fetchone()
        if change and change['replacement'] is None and not include_cancelled:
            raise ValueError('Occorrenza cancellata')
        values = self._instance(row, info, original)
        if change and change['replacement'] is not None:
            values.update(json.loads(change['replacement']))
        return self._decorate(dict(values, id=row['id']), info, original, bool(change))

    def get(self, ident):
        base, original = split_id(ident, self.zone)
        with self.db() as c:
            c.execute('BEGIN')
            row = self._row(c, base)
            info = self._series(c, base)
            if original:
                if not info:
                    raise ValueError('Occorrenza non trovata')
                return self._occurrence(c, row, info, original)
            return self._decorate(row, info, None) if info else row

    def _expand(self, c, row, info, lo, hi, *, for_notification=False):
        changes = dict(c.execute('SELECT occurrence,replacement FROM calendar_exceptions WHERE series_id=?',
                                 (row['id'],)))
        shift = timedelta(minutes=info['lead'] or 0)
        if for_notification:
            if info['lead'] is None:
                lo_start = hi_start = lo
            else:
                lo_start, hi_start = lo + shift, hi + shift
        else:
            duration = parse(row['end']) - parse(row['start']) if row['end'] else timedelta()
            lo_start, hi_start = lo - duration, hi
        lo_start = max(lo_start, parse(info['first_key'] or info['anchor']))
        if info['stop_key']:
            hi_start = min(hi_start, parse(info['stop_key']))
        for start in self._recurrence(info).starts(lo_start, hi_start):
            original = stamp(start)
            if original not in changes:
                item = self._instance(row, info, original)
                if for_notification or overlap(item, lo, hi):
                    yield self._decorate(item, info, original)
        for original, change in changes.items():
            if not change:
                continue
            item = dict(self._instance(row, info, original), **json.loads(change))
            if for_notification:
                relevant = item.get('notify') and lo <= parse(item['notify']) < hi
            else:
                relevant = overlap(item, lo, hi)
            if relevant:
                yield self._decorate(dict(item, id=row['id']), info, original, True)

    def _range(self, start, end):
        lo, hi = parse(utc(start, self.zone)), parse(utc(end, self.zone))
        if hi <= lo or hi - lo > 367 * DAY:
            raise ValueError('Scegli un intervallo positivo di al massimo 367 giorni')
        return lo, hi

    def _list(self, c, lo, hi):
        return sorted(bounded(self._iter_items(c, lo, hi)), key=lambda item: (item['start'], item['id']))

    def _iter_items(self, c, lo, hi):
        for row in c.execute("""SELECT i.* FROM items i LEFT JOIN calendar_series s ON s.item_id=i.id
            WHERE s.item_id IS NULL AND i.start<? AND (i.start>=? OR i.end>?)""", (stamp(hi), stamp(lo), stamp(lo))):
            yield dict(row)
        for info in c.execute('SELECT * FROM calendar_series'):
            yield from self._expand(c, self._row(c, info['item_id']), dict(info), lo, hi)

    def list(self, start, end):
        lo, hi = self._range(start, end)
        with self.db() as c:
            c.execute('BEGIN')
            return self._list(c, lo, hi)

    def exceptions(self, ident):
        base, _ = split_id(ident, self.zone)
        with self.db() as c:
            info = self._series(c, base)
            if not info:
                raise ValueError('Serie non trovata')
            row = self._row(c, base)
            return [dict(occurrence=key, cancelled=value is None,
                         replacement=dict(self._instance(row, info, key), **json.loads(value)) if value else None)
                    for key, value in c.execute('SELECT occurrence,replacement FROM calendar_exceptions WHERE series_id=? ORDER BY occurrence',
                                               (base,))]

    def _idempotent(self, c, key, data, fn):
        if not key:
            return fn()
        if not isinstance(key, str) or len(key) > 128 or not key.strip():
            raise ValueError('Identificatore di operazione non valido')
        payload = dump(data)
        old = c.execute('SELECT payload,result FROM calendar_operations WHERE key=?', (key,)).fetchone()
        if old:
            if old['payload'] != payload:
                raise ValueError('Identificatore già usato per un’altra operazione')
            return json.loads(old['result'])
        result = fn()
        c.execute('INSERT INTO calendar_operations VALUES(?,?,?)', (key, payload, dump(result)))
        return result

    def _conflicts(self, c, rows):
        spans = [(parse(row['start']), parse(row['end']), row['id']) for row in rows
                 if row['kind'] == 'event' and row.get('end')]
        if not spans:
            return []
        clashes = []
        for other in self._list(c, min(a for a, _, _ in spans), max(b for _, b, _ in spans)):
            if other['kind'] != 'event' or not other.get('end'):
                continue
            if any(other['id'] != ident and overlap(other, a, b) for a, b, ident in spans):
                clashes.append(dict(id=other['id'], title=other['title'], start=other['start'], end=other['end']))
                if len(clashes) == 10:
                    break
        return clashes

    def _summary(self, c, row, info=None):
        if not info:
            return dict(row, conflicts=self._conflicts(c, [row]))
        start = parse(info['first_key'] or row['start'])
        rows = list(self._expand(c, row, info, start, start + 90 * DAY))
        return dict(self._decorate(row, info, None), conflicts=self._conflicts(c, rows),
                    conflict_checked_until=stamp(start + 90 * DAY))

    def _create(self, c, data):
        values = self._values(data)
        info = self._series_for(data, values, self.zone)
        ident = uuid4().hex
        self._save_item(c, ident, values)
        if info:
            self._save_series(c, ident, info)
        return self._summary(c, dict(values, id=ident, fired=0), info)

    def item(self, data, item_id=None, *, key=None):
        if item_id:
            return self.change(item_id, data, key=key, replace=True)
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            return self._idempotent(c, key, ['create', data], lambda: self._create(c, data))

    def _clear_pending(self, c, base, original=None, future=False):
        if original and future:
            c.execute("""DELETE FROM notifications WHERE spoken=0 AND dismissed=0
                      AND id GLOB ? AND substr(id, ?, 25)>=?""",
                      (base + '@*', len(base) + 2, original))
        elif original:
            c.execute('DELETE FROM notifications WHERE spoken=0 AND dismissed=0 AND id GLOB ?',
                      (occurrence_id(base, original) + '@*',))
        else:
            c.execute('DELETE FROM notifications WHERE spoken=0 AND dismissed=0 AND id GLOB ?', (base + '@*',))
        c.execute("INSERT OR REPLACE INTO calendar_state VALUES('rescan','1')")

    def _changes(self, source, patch, zone, info=None, replace=False):
        if set(patch) - ITEM_FIELDS:
            raise ValueError('Campi dell’evento non validi')
        merged = {} if replace else {k: source.get(k) for k in ITEM_FIELDS - {'rrule', 'notify_minutes'}}
        merged.update(patch)
        if not replace and 'start' in patch:
            start = parse(utc(patch['start'], zone))
            old = parse(source['start'])
            for field in ('end', 'notify'):
                if field not in patch and source.get(field):
                    merged[field] = stamp(start + (parse(source[field]) - old))
        if info and 'notify_minutes' not in patch and 'notify' not in patch:
            merged['notify_minutes'] = info['lead']
        if 'notify_minutes' in patch and patch['notify_minutes'] in (None, '') and 'notify' not in patch:
            merged['notify'] = None
        return merged

    def change(self, ident, patch, scope=None, *, key=None, replace=False, confirm=False):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            return self._idempotent(c, key, ['update', ident, scope, patch, replace],
                                    lambda: self._change(c, ident, patch, scope, replace, confirm))

    def _change(self, c, ident, patch, scope, replace, confirm):
        base, original = split_id(ident, self.zone)
        row = self._row(c, base)
        info = self._series(c, base)
        scope = scope or 'single'
        if scope not in SCOPES or not info and (scope != 'single' or original):
            raise ValueError('Ambito non valido per questo evento')
        if not info:
            merged = self._changes(row, patch, self.zone, replace=replace)
            values = self._values(merged)
            new_info = self._series_for(merged, values, self.zone)
            fired = row['fired'] if not new_info and row['notify'] == values['notify'] else 0
            self._save_item(c, base, values, fired)
            if not fired:
                c.execute('DELETE FROM notifications WHERE id=?', (base,))
            elif values['title'] != row['title']:
                c.execute("UPDATE notifications SET text=? WHERE id=? AND spoken=0 AND dismissed=0",
                          ('Promemoria: ' + values['title'], base))
            if new_info:
                self._save_series(c, base, new_info)
            return self._summary(c, dict(values, id=base, fired=fired), new_info)
        if scope in {'future', 'series'} and not confirm:
            raise ValueError('Conferma obbligatoria per modificare più occorrenze')
        zone = info['zone']
        if scope == 'single':
            if 'rrule' in patch:
                raise ValueError('La regola si modifica sull’intera serie o sulle occorrenze future')
            if not original:
                raise ValueError('Scegli la singola occorrenza da modificare')
            source = self._occurrence(c, row, info, original, include_cancelled=True)
            values = self._values(self._changes(source, patch, zone), zone)
            template = self._instance(row, info, original)
            override = {k: val for k, val in values.items() if val != template.get(k)}
            if override:
                c.execute('INSERT OR REPLACE INTO calendar_exceptions VALUES(?,?,?)', (base, original, dump(override)))
            else:
                c.execute('DELETE FROM calendar_exceptions WHERE series_id=? AND occurrence=?', (base, original))
            self._clear_pending(c, base, original)
            result = self._decorate(dict(values, id=base), info, original, bool(override))
            return dict(result, conflicts=self._conflicts(c, [result]))

        if scope == 'future' and not original:
            raise ValueError('Scegli la prima occorrenza da modificare')
        source = self._instance(row, info, original) if scope == 'future' else row
        if scope == 'future' and not self._stamp_in_series(info, original):
            raise ValueError('Occorrenza non trovata')
        merged = self._changes(source, patch, zone, info)
        values = self._values(merged, zone)
        pattern_changed = values['start'] != source['start'] or (
            'rrule' in patch and patch['rrule'] != info['rule']
        )
        new_info = dict(info)
        if pattern_changed:
            merged['rrule'] = patch.get('rrule', info['rule'])
            if scope == 'future' and 'rrule' not in patch:
                previous = self._recurrence(info)
                fields = dict(previous.fields)
                if previous.count:
                    fields['COUNT'] = str(previous.count - previous.ordinal(parse(original)))
                merged['rrule'] = format_rule(fields)
            new_info = self._series_for(merged, values, zone)
        else:
            new_info['lead'] = self._lead(values)
            if values['end'] and parse(values['end']) - parse(values['start']) > 7 * DAY:
                raise ValueError('Durata massima di un’occorrenza: 7 giorni')

        changed_exceptions = []
        if pattern_changed:
            changed_exceptions = c.execute(
                'SELECT occurrence,replacement FROM calendar_exceptions WHERE series_id=? AND occurrence>=?',
                (base, original if scope == 'future' else ''))
            changed_exceptions = list(changed_exceptions)
            c.executemany('DELETE FROM calendar_exceptions WHERE series_id=? AND occurrence=?',
                          ((base, exception['occurrence']) for exception in changed_exceptions))
        if scope == 'series':
            new_id = base
        else:
            new_id = uuid4().hex
            old_stop = info['stop_key']
            self._save_series(c, base, dict(info, stop_key=original))
            if new_info:
                new_info['first_key'] = None if pattern_changed else original
                new_info['stop_key'] = old_stop
        self._clear_pending(c, base, original if scope == 'future' else None, scope == 'future')
        self._save_item(c, new_id, values)
        if new_info:
            self._save_series(c, new_id, new_info)
        else:
            c.execute('DELETE FROM calendar_series WHERE item_id=?', (new_id,))
        kept = 0
        if scope == 'future' and new_info and not pattern_changed:
            c.execute('UPDATE calendar_exceptions SET series_id=? WHERE series_id=? AND occurrence>=?',
                      (new_id, base, original))
            if info['lead'] == new_info['lead']:
                c.execute("UPDATE notifications SET id=? || substr(id, ?) WHERE id GLOB ? AND substr(id, ?, 25)>=?",
                          (new_id, len(base) + 1, base + '@*', len(base) + 2, original))
        elif changed_exceptions and new_info:
            local_zone = ZoneInfo(zone)
            old_local = parse(source['start']).astimezone(local_zone).replace(tzinfo=None)
            new_local = parse(values['start']).astimezone(local_zone).replace(tzinfo=None)
            shift = new_local - old_local
            for exception in changed_exceptions:
                old = parse(exception['occurrence']).astimezone(local_zone).replace(tzinfo=None)
                proposed = stamp((old + shift).replace(tzinfo=local_zone, fold=0))
                if self._stamp_in_series(new_info, proposed):
                    c.execute('INSERT INTO calendar_exceptions VALUES(?,?,?)',
                              (new_id, proposed, exception['replacement']))
                    kept += 1
        result = self._summary(c, dict(values, id=new_id, fired=0), new_info)
        if kept < len(changed_exceptions):
            result['exceptions_removed'] = len(changed_exceptions) - kept
        return result

    def delete(self, ident, scope=None, *, confirm=False, key=None):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            return self._idempotent(c, key, ['delete', ident, scope],
                                    lambda: self._delete(c, ident, scope, confirm))

    def _delete(self, c, ident, scope, confirm):
        base, original = split_id(ident, self.zone)
        self._row(c, base)
        info = self._series(c, base)
        scope = scope or 'single'
        if scope not in SCOPES or not info and (scope != 'single' or original):
            raise ValueError('Ambito non valido per questo evento')
        if not info:
            c.execute('DELETE FROM items WHERE id=?', (base,))
            c.execute('DELETE FROM notifications WHERE id=?', (base,))
        else:
            if scope in {'future', 'series'} and not confirm:
                raise ValueError('Conferma obbligatoria per cancellare più occorrenze')
            if scope == 'series':
                c.execute('DELETE FROM items WHERE id=?', (base,))
                self._clear_pending(c, base)
            else:
                if not original or not self._stamp_in_series(info, original):
                    raise ValueError('Scegli un’occorrenza della serie')
                if scope == 'future':
                    self._save_series(c, base, dict(info, stop_key=original))
                    c.execute('DELETE FROM calendar_exceptions WHERE series_id=? AND occurrence>=?', (base, original))
                else:
                    c.execute('INSERT OR REPLACE INTO calendar_exceptions VALUES(?,?,NULL)', (base, original))
                self._clear_pending(c, base, original, scope == 'future')
        return {'ok': True}

    def _available(self, c, lo, hi, minutes):
        available = []
        cursor = lo
        for item in self._list(c, lo, hi):
            if item['kind'] != 'event' or not item.get('end'):
                continue
            start, end = parse(item['start']), parse(item['end'])
            if start - cursor >= timedelta(minutes=minutes):
                available.append((cursor, start))
            cursor = max(cursor, end)
        if hi - cursor >= timedelta(minutes=minutes):
            available.append((cursor, hi))
        return available

    @staticmethod
    def _minutes(value):
        if type(value) is not int or not 1 <= value <= 1440:
            raise ValueError('La durata deve essere fra 1 e 1440 minuti')
        return value

    def free(self, start, end, minutes):
        lo, hi = self._range(start, end)
        minutes = self._minutes(minutes)
        with self.db() as c:
            c.execute('BEGIN')
            return [dict(start=stamp(a), end=stamp(b)) for a, b in self._available(c, lo, hi, minutes)]

    def free_days(self, start, end):
        first, stop = date.fromisoformat(start), date.fromisoformat(end)
        if first >= stop or (stop - first).days > 31:
            raise ValueError('Scegli un periodo di giornate positivo di al massimo 31 giorni')
        zone = ZoneInfo(self.zone)
        with self.db() as c:
            c.execute('BEGIN')
            items = self._list(c, datetime.combine(first, time.min, zone).astimezone(UTC),
                               datetime.combine(stop, time.min, zone).astimezone(UTC))
        available = []
        for offset in range((stop - first).days):
            day = first + offset * DAY
            lo = datetime.combine(day, time.min, zone).astimezone(UTC)
            hi = datetime.combine(day + DAY, time.min, zone).astimezone(UTC)
            if not any(overlap(item, lo, hi) for item in items):
                available.append(day)
        return available

    def plan(self, data, *, key=None):
        lo, hi = self._range(data['start'], data['end'])
        minutes = self._minutes(data['minutes'])
        count = data['count']
        title = data['title']
        if type(count) is not int or not 1 <= count <= 30 or not isinstance(title, str) or not title.strip() or len(title) > 250:
            raise ValueError('Titolo o numero di sessioni non valido (massimo 30)')
        if hi - lo > 90 * DAY:
            raise ValueError('Pianifica le sessioni in un intervallo di al massimo 90 giorni')
        try:
            day_start, day_end = (time.fromisoformat(data[k]) for k in ('day_start', 'day_end'))
        except (ValueError, TypeError, KeyError):
            raise ValueError('Fornisci le fasce giornaliere in formato HH:MM') from None
        if day_start.tzinfo or day_end.tzinfo or day_start >= day_end:
            raise ValueError('La fascia giornaliera deve essere locale e crescente')
        if data.get('mode') not in {'preview', 'save'}:
            raise ValueError('Scegli se proporre o salvare le sessioni')
        zone = ZoneInfo(self.zone)
        duration = timedelta(minutes=minutes)

        def schedule(c):
            slots = []
            day = lo.astimezone(zone).date()
            last = hi.astimezone(zone).date()
            while day <= last and len(slots) < count:
                start = max(lo, parse(utc(datetime.combine(day, day_start).isoformat(), self.zone)))
                end = min(hi, parse(utc(datetime.combine(day, day_end).isoformat(), self.zone)))
                for a, b in self._available(c, start, end, minutes) if end > start else ():
                    while a + duration <= b and len(slots) < count:
                        slots.append(dict(title=title, start=stamp(a), end=stamp(a + duration)))
                        a += duration
                day += DAY
            enough = len(slots) == count
            if enough and data['mode'] == 'save':
                return {'ok': True, 'saved': True, 'items': [self._create(c, slot) for slot in slots]}
            return {'ok': enough, 'saved': False, 'items': slots, 'requested': count,
                    **({} if enough else {'error': 'Spazio insufficiente: nessuna sessione salvata.'})}

        with self.db() as c:
            c.execute('BEGIN IMMEDIATE' if data['mode'] == 'save' else 'BEGIN')
            return self._idempotent(c, key if data['mode'] == 'save' else None, ['plan', data], lambda: schedule(c))

    def _agenda_snapshot(self, c, ident):
        base, _ = split_id(ident, self.zone)
        row = self._row(c, base)
        row.pop('fired', None)
        series = self._series(c, base)
        exceptions = [tuple(r) for r in c.execute(
            'SELECT occurrence,replacement FROM calendar_exceptions WHERE series_id=? ORDER BY occurrence', (base,)
        )]
        return operation_key(base, 'snapshot', [row, series, exceptions])

    def prepare(self, session, request, name, ident, scope, patch=None):
        from secrets import randbelow
        if name not in {'delete', 'update'} or scope not in SCOPES:
            raise ValueError('Operazione da confermare non valida')
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            old = c.execute('SELECT * FROM calendar_confirmation WHERE session=?', (session,)).fetchone()
            payload = dump([name, ident, scope, patch])
            if old and old['request'] == request:
                if payload != old['payload']:
                    raise ValueError('Conferma una modifica alla volta')
                return {'code': old['code'], 'operation': name, 'scope': scope, 'event': old['title']}
            base, original = split_id(ident, self.zone)
            row = self._row(c, base)
            series = self._series(c, base)
            if scope in {'single', 'future'} and series:
                if not original or not self._stamp_in_series(series, original):
                    raise ValueError('Scegli un’occorrenza della serie')
            if not series and scope != 'single':
                raise ValueError('L’evento non fa parte di una serie')
            code = f'{randbelow(900000) + 100000}'
            expires = stamp(datetime.now(UTC) + timedelta(minutes=10))
            snapshot = self._agenda_snapshot(c, ident)
            c.execute('INSERT OR REPLACE INTO calendar_confirmation VALUES(?,?,?,?,?,?,?,NULL)',
                      (session, code, request, payload, row['title'], snapshot, expires))
            return {'code': code, 'operation': name, 'scope': scope, 'event': row['title']}

    def confirm(self, session, request, code):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            pending = c.execute('SELECT * FROM calendar_confirmation WHERE session=? AND code=?', (session, code)).fetchone()
            if not pending or pending['request'] == request or pending['expires'] < now():
                raise ValueError('Conferma assente o scaduta')
            if pending['result']:
                return json.loads(pending['result'])
            name, ident, scope, patch = json.loads(pending['payload'])
            if pending['snapshot'] != self._agenda_snapshot(c, ident):
                raise ValueError('L’evento è cambiato: richiedi nuovamente l’operazione')
            if name == 'delete':
                result = self._delete(c, ident, scope, True)
            else:
                result = {'ok': True, 'item': self._change(c, ident, patch, scope, False, True)}
            c.execute('UPDATE calendar_confirmation SET result=? WHERE session=?', (dump(result), session))
            return result

    def tick(self, stamp=None):
        current = parse(utc(stamp, self.zone)) if stamp else parse(now())
        return self._tick(current)

    def _tick(self, current):
        current_key = stamp(current)
        floor = current - CATCH_UP
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            cursor = c.execute("SELECT value FROM calendar_state WHERE key='cursor'").fetchone()
            previous = parse(cursor[0]) if cursor else floor
            if previous < floor:
                c.execute("""INSERT OR IGNORE INTO notifications(id,text,created,spoken) VALUES(?,?,?,1)""",
                          ('calendar-gap@' + stamp(previous),
                           'Calendario: le notifiche ricorrenti più vecchie di 24 ore durante la sospensione non saranno riprodotte.',
                           current_key))
            rescan = c.execute("DELETE FROM calendar_state WHERE key='rescan'").rowcount
            lo = floor if rescan else min(current, max(floor, previous))
            end = current + SECOND
            count = 0
            rows = c.execute("""SELECT i.* FROM items i LEFT JOIN calendar_series s ON s.item_id=i.id
                WHERE s.item_id IS NULL AND i.fired=0 AND i.notify<=? ORDER BY i.notify LIMIT 100""", (current_key,)).fetchall()
            for item in rows:
                stale = parse(item['notify']) < floor
                prefix = 'Promemoria scaduto: ' if stale else 'Promemoria: '
                count += c.execute('INSERT OR IGNORE INTO notifications(id,text,created,spoken) VALUES(?,?,?,?)',
                                   (item['id'], prefix + item['title'], current_key, int(stale))).rowcount
                c.execute('UPDATE items SET fired=1 WHERE id=?', (item['id'],))
            for series in c.execute('SELECT * FROM calendar_series'):
                item = self._row(c, series['item_id'])
                for instance in self._expand(c, item, dict(series), lo, end, for_notification=True):
                    alert_id = f"{instance['id']}@{instance['notify']}"
                    count += c.execute('INSERT OR IGNORE INTO notifications(id,text,created) VALUES(?,?,?)',
                                       (alert_id, 'Promemoria: ' + instance['title'], current_key)).rowcount
            c.execute("INSERT OR REPLACE INTO calendar_state VALUES('cursor',?)", (current_key,))
            c.execute("""UPDATE notifications SET spoken=1, text='Scaduto · ' || text
                WHERE spoken=0 AND created<? AND (id LIKE '%@%' OR id IN (SELECT id FROM items))""", (stamp(floor),))
            return count

    def claim_voice(self, ident):
        with self.db() as c:
            return bool(c.execute('UPDATE notifications SET spoken=1 WHERE id=? AND spoken=0 AND dismissed=0',
                                  (ident,)).rowcount)

    def retry_voice(self, ident):
        with self.db() as c:
            c.execute('UPDATE notifications SET spoken=0 WHERE id=? AND dismissed=0', (ident,))
