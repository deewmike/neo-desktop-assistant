import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
from datetime import date
import sqlite3
import tempfile
from types import SimpleNamespace
import unittest

from fastapi.testclient import TestClient

from config.settings import Settings
from core.context_manager import ContextManager
from core.event_bus import EventBus
from core.events import EventType
from core.orchestrator import Orchestrator
from productivity.availability import recognize_whole_days
from productivity.service import make_app
from productivity.store import Store
from productivity.tools import register_productivity_tools
from providers.base_provider import TextDelta, ToolCall, ToolCalls
from tools.tool_manager import ToolManager


class CalendarTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / 'calendar.sqlite'
        self.store = Store(self.path)

    def series(self, start='2026-11-03T14:00', rule='FREQ=WEEKLY;BYDAY=TU;COUNT=6', **fields):
        return self.store.item(dict(title='Algoritmi', start=start, rrule=rule, **fields))

    def test_weekdays_interval_until_and_open_ended(self):
        row = self.series('2026-11-02T18:00', 'FREQ=WEEKLY;BYDAY=MO,TH;INTERVAL=2;UNTIL=20261119')
        out = self.store.list('2026-11-01', '2026-12-01')
        self.assertEqual([x['start'][8:10] for x in out], ['02', '05', '16', '19'])
        self.assertTrue(all(x['series_id'] == row['id'] for x in out))
        self.series('2026-01-31T09:00', 'FREQ=MONTHLY;COUNT=3')
        self.series('2024-02-29T09:00', 'FREQ=YEARLY')
        self.assertEqual([x['start'][:10] for x in self.store.list('2026-01-01', '2026-06-01')],
                         ['2026-01-31', '2026-03-31', '2026-05-31'])
        self.assertEqual([x['start'][:10] for x in self.store.list('2027-12-31', '2028-03-01')], ['2028-02-29'])
        with self.store.db() as c:
            self.assertEqual(c.execute('SELECT COUNT(*) FROM items').fetchone()[0], 3)

    def test_local_hour_and_count_across_dst(self):
        self.series('2026-03-28T02:30', 'FREQ=DAILY;COUNT=3')
        times = self.store.list('2026-03-28', '2026-04-02')
        self.assertEqual([x['start'][:16] for x in times], ['2026-03-28T01:30', '2026-03-30T00:30', '2026-03-31T00:30'])
        self.series('2026-10-24T02:30', 'FREQ=DAILY;COUNT=3')
        times = self.store.list('2026-10-24', '2026-10-28')
        self.assertEqual([x['start'][:16] for x in times], ['2026-10-24T00:30', '2026-10-25T00:30', '2026-10-26T01:30'])

    def test_moved_and_deleted_occurrences_and_future_split(self):
        row = self.series(end='2026-11-03T17:00', notify_minutes=30)
        out = self.store.list('2026-11-01', '2027-01-01')
        moved = self.store.change(out[1]['id'], {'start': '2026-12-31T15:00'})
        self.assertEqual(moved['end'][:16], '2026-12-31T17:00')
        self.assertEqual(moved['notify'][:16], '2026-12-31T13:30')
        self.store.delete(out[2]['id'])
        with self.assertRaises(ValueError):
            self.store.change(out[3]['id'], {'title': 'ASD'}, 'future')
        series = self.store.change(out[3]['id'], {'title': 'ASD'}, 'future', confirm=True)
        after = Store(self.path).list('2026-11-01', '2027-01-01')
        self.assertEqual([x['title'] for x in after], ['Algoritmi', 'ASD', 'ASD', 'ASD', 'Algoritmi'])
        self.assertEqual(len(self.store.exceptions(row['id'])), 2)
        self.store.delete(series['id'], 'series', confirm=True)
        self.assertEqual(len(self.store.list('2026-11-01', '2027-01-01')), 2)

    def test_changing_future_time_preserves_remaining_count(self):
        self.series(rule='FREQ=WEEKLY;COUNT=4')
        rows = self.store.list('2026-11-01', '2027-01-01')
        self.store.change(rows[1]['id'], {'start': '2026-11-10T15:00'}, 'future', confirm=True)
        out = self.store.list('2026-11-01', '2027-01-01')
        self.assertEqual([x['start'][11:16] for x in out], ['13:00', '14:00', '14:00', '14:00'])
        self.store.delete(out[-1]['id'], 'future', confirm=True)
        self.assertEqual(len(self.store.list('2026-11-01', '2027-01-01')), 3)

    def test_scheduler_restart_cancel_and_expired(self):
        self.series('2026-11-01T10:00', 'FREQ=DAILY', kind='reminder', notify_minutes=30)
        self.assertEqual(self.store.tick(stamp='2026-11-01T09:30'), 1)
        got = self.store.notifications(True)[0]['id']
        other = Store(self.path)
        self.assertTrue(self.store.claim_voice(got))
        self.assertFalse(other.claim_voice(got))
        self.assertEqual(other.tick('2026-11-01T09:30'), 0)
        row = other.list('2026-11-02', '2026-11-03')[0]
        other.delete(row['id'])
        self.assertEqual(other.tick('2026-11-02T09:30'), 0)
        one = other.item(dict(kind='reminder', title='scaduto', start='2026-11-03T08:00'))
        self.assertEqual(Store(self.path).tick('2026-11-05T10:00'), 2)
        self.assertEqual([n['id'] for n in other.notifications(True)], [next(
            n['id'] for n in other.notifications() if '2026-11-05' in n['id']
        )])
        self.assertTrue(any(n['id'] == one['id'] and n['spoken'] for n in other.notifications()))
        self.assertTrue(any(n['id'].startswith('calendar-gap@') for n in other.notifications()))

    def test_notification_moves_with_exception(self):
        series = self.series('2026-11-03T10:00', 'FREQ=DAILY;COUNT=2', notify_minutes=30)
        first, second = self.store.list('2026-11-03', '2026-11-05')
        self.store.change(first['id'], {'start': '2026-11-02T10:00'})
        self.assertEqual(self.store.tick('2026-11-02T09:30'), 1)
        self.store.delete(second['id'])
        self.assertEqual(self.store.tick('2026-11-04T09:30'), 0)
        self.assertEqual(self.store.exceptions(series['id'])[0]['replacement']['start'][:10], '2026-11-02')

    def test_concurrent_retry_overlap_availability_and_atomic_plan(self):
        data = dict(title='Occupato', start='2026-11-05T10:00', end='2026-11-05T12:00')
        with ThreadPoolExecutor(3) as pool:
            rows = list(pool.map(lambda _: self.store.item(data, key='retry'), range(3)))
        self.assertEqual(len({row['id'] for row in rows}), 1)
        other = self.store.item(dict(data, title='Conflitto'))
        self.assertEqual(other['conflicts'][0]['id'], rows[0]['id'])
        free = self.store.free('2026-11-05T09:00', '2026-11-05T17:00', 180)
        self.assertEqual(free[0]['start'][:16], '2026-11-05T11:00')
        params = dict(title='Studio', start='2026-11-05T09:00', end='2026-11-05T17:00',
                      day_start='09:00', day_end='17:00', mode='save', count=4, minutes=120)
        self.assertFalse(self.store.plan(params)['saved'])
        self.assertEqual(len(self.store.list('2026-11-05', '2026-11-06')), 2)
        params['count'] = 2
        saved = self.store.plan(params, key='schedule')
        self.assertTrue(saved['saved'])
        self.assertEqual(saved, self.store.plan(params, key='schedule'))

    def test_whole_days_follow_local_midnight_and_include_reminders(self):
        self.store.item(dict(kind='reminder', title='Notifica', start='2026-03-28T09:00'))
        self.store.item(dict(title='A cavallo di mezzanotte', start='2026-03-30T23:00', end='2026-03-31T01:00'))
        self.assertEqual(self.store.free_days('2026-03-28', '2026-04-02'), [date(2026, 3, 29), date(2026, 4, 1)])
        self.assertEqual(recognize_whole_days('Quando ho tutta la giornata libera sta settimana?'), 'this_week')
        self.assertEqual(recognize_whole_days('Quali giorni senza impegni la prossima settimana?'), 'next_week')
        self.assertEqual(recognize_whole_days('Domani ho la giornata libera?'), 'tomorrow')
        self.assertIsNone(recognize_whole_days('Quando ho la giornata libera questa settimana eccetto sabato?'))
        self.assertIsNone(recognize_whole_days('Quando ho tre ore libere questa settimana?'))
        self.assertIsNone(recognize_whole_days('Quando ho una giornata libera questa settimana? Poi apri il calendario.'))

    def test_previous_db_and_http_mutations(self):
        legacy = self.path.with_name('legacy.sqlite')
        with sqlite3.connect(legacy) as conn:
            conn.executescript("""
                CREATE TABLE items(id TEXT PRIMARY KEY, kind TEXT NOT NULL, title TEXT NOT NULL,
                    start TEXT NOT NULL, end TEXT, notify TEXT, notes TEXT NOT NULL, fired INTEGER NOT NULL DEFAULT 0);
                INSERT INTO items VALUES('old','event','Prima','2026-11-01T09:00:00+00:00',NULL,NULL,'note',0);
            """)
        store = Store(legacy)
        self.assertEqual(Store(legacy).get('old')['notes'], 'note')
        with TestClient(make_app(store, SimpleNamespace(token=self.path)), base_url='http://localhost') as client:
            headers = {'Origin': 'http://localhost'}
            data = dict(title='Nuovo', start='2026-11-02T09:00', rrule='FREQ=WEEKLY;COUNT=2')
            series = client.post('/api/items', json=data, headers=headers).json()
            path = '/api/items/' + series['id']
            blocked = client.request('DELETE', path, json={'scope': 'series'}, headers=headers)
            self.assertEqual(blocked.status_code, 400)
            edited = client.put(path, json={'scope': 'series', 'confirm': True, 'title': 'Modificato'}, headers=headers)
            self.assertEqual(edited.json()['title'], 'Modificato')
            self.assertEqual(client.get(path + '/exceptions').json(), [])
            self.assertEqual(client.request('DELETE', path, json={'scope': 'series', 'confirm': True}, headers=headers).status_code, 200)
            self.assertEqual(store.get('old')['title'], 'Prima')


class ScriptedAI:
    def __init__(self, rounds):
        self.rounds = iter(rounds)

    async def stream(self, messages, tools, preferred=None):
        for response in next(self.rounds):
            yield 'groq', response


class CalendarToolTests(unittest.IsolatedAsyncioTestCase):
    async def test_month_only_recurrence_needs_a_new_turn_before_write(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'calendar.sqlite')
            bus, context = EventBus(), ContextManager()
            args = dict(title='Lezione', kind='event', start='2030-12-03T08:30', end='2030-12-03T10:30',
                        rrule='FREQ=WEEKLY;BYDAY=TU;UNTIL=20301231')
            call = ToolCall('create', 'agenda_create', json.dumps(args))
            ai = ScriptedAI([[ToolCalls((call,))]])
            tools = ToolManager(Settings(), bus, ai)
            self.addAsyncCleanup(tools.close)
            register_productivity_tools(tools, SimpleNamespace(store=store, cloud_mail=False), context)
            question = 'Metti in agenda una lezione ogni martedì fino a dicembre 2030.'
            rejection = await tools.execute(call, 'direct', session_id='other', user_text=question)
            self.assertIn('includere tutto dicembre', rejection['deadline_clarification'])
            self.assertEqual(store.list('2030-12-01', '2031-01-01'), [])
            queue = bus.subscribe(EventType.LLM_COMPLETED)
            orchestrator = Orchestrator(bus, ai, tools, context, Settings())
            await orchestrator._run('one', 'session', question)
            self.assertIn('includere tutto dicembre', (await queue.get()).payload['text'])
            self.assertEqual(store.list('2030-12-01', '2031-01-01'), [])
            await orchestrator._run('two', 'session', 'Fino al 26 dicembre 2030 incluso.')
            self.assertEqual((await queue.get()).payload['status'], 'ok')
            rows = store.list('2030-12-01', '2031-01-01')
            self.assertEqual([row['start'][:10] for row in rows],
                             ['2030-12-03','2030-12-10','2030-12-17','2030-12-24'])

    async def test_week_availability_answers_without_a_provider(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'week.sqlite')
            bus = EventBus()
            ai = ScriptedAI([])
            context = ContextManager()
            tools = ToolManager(Settings(), bus, ai)
            self.addAsyncCleanup(tools.close)
            register_productivity_tools(tools, SimpleNamespace(store=store, cloud_mail=False), context)
            queue = bus.subscribe()
            orchestrator = Orchestrator(bus, ai, tools, context, Settings())
            await orchestrator._run('local', 'calendar', 'Quando ho la giornata libera questa settimana?')
            events = list(queue._queue)
            result = next(event.payload for event in events if event.type == EventType.LLM_COMPLETED)
            self.assertEqual(result['status'], 'ok')
            self.assertEqual(result['provider'], 'local')
            self.assertIn('giornata libera', result['text'])

    async def test_calendar_lookup_advertises_only_listing(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'lookup.sqlite')
            bus = EventBus()
            context = ContextManager()

            class LookupAI:
                async def stream(self, messages, tools, preferred=None):
                    self.schemas = [tool['function']['name'] for tool in tools]
                    self.prompt = messages[0]['content']
                    yield 'ollama', ToolCalls((ToolCall('read', 'agenda_list', json.dumps({
                        'start': '2026-12-01T12:00', 'end': '2026-12-01T18:00',
                    })),))

            ai = LookupAI()
            tools = ToolManager(Settings(), bus, ai)
            self.addAsyncCleanup(tools.close)
            register_productivity_tools(tools, SimpleNamespace(store=store, cloud_mail=False), context)
            self.assertIsNone(tools.calendar_lookup_prompt('Quali impegni ho domani? Poi apri Chrome'))
            queue = bus.subscribe()
            await Orchestrator(bus, ai, tools, context, Settings())._run(
                'lookup', 'test', 'Quali impegni ho domani pomeriggio?'
            )
            result = next(event.payload for event in list(queue._queue) if event.type == EventType.LLM_COMPLETED)
            self.assertEqual(ai.schemas, ['agenda_list'])
            self.assertIn('Domani:', ai.prompt)
            self.assertEqual(result['text'], 'Non risultano impegni nel periodo richiesto.')

    async def test_calendar_lookup_formats_correct_weekday_locally(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'lookup.sqlite')
            store.item(dict(title='Colloquio', start='2026-12-05T14:30', end='2026-12-05T15:00'))
            bus, context = EventBus(), ContextManager()
            call = ToolCall('read', 'agenda_list', '{"start":"2026-12-05","end":"2026-12-06"}')
            ai = ScriptedAI([[ToolCalls((call,))]])
            tools = ToolManager(Settings(), bus, ai)
            self.addAsyncCleanup(tools.close)
            register_productivity_tools(tools, SimpleNamespace(store=store, cloud_mail=False), context)
            queue = bus.subscribe(EventType.LLM_COMPLETED)
            await Orchestrator(bus, ai, tools, context, Settings())._run(
                'lookup', 'test', 'Che impegni ho domani?'
            )
            completion = (await queue.get()).payload
            self.assertEqual(completion['status'], 'ok')
            self.assertIn('Colloquio · sabato 5 dicembre alle 14:30', completion['text'])

    async def test_recurring_tool_uses_explicit_inclusive_end_instead_of_wrong_model_date(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'calendar.sqlite')
            call = ToolCall('create', 'agenda_create', json.dumps(dict(
                title='Lezione', kind='event', start='2026-12-08T08:30', end='2026-12-08T10:30',
                rrule='FREQ=WEEKLY;BYDAY=TU;UNTIL=20261220',
            )))
            bus, context = EventBus(), ContextManager()
            ai = ScriptedAI([[ToolCalls((call,))]])
            tools = ToolManager(Settings(), bus, ai)
            self.addAsyncCleanup(tools.close)
            register_productivity_tools(tools, SimpleNamespace(store=store, cloud_mail=False), context)
            queue = bus.subscribe(EventType.LLM_COMPLETED)
            await Orchestrator(bus, ai, tools, context, Settings())._run(
                'create', 'test', 'Metti in agenda una lezione ogni martedì fino al 22 dicembre 2026 incluso.'
            )
            self.assertEqual((await queue.get()).payload['status'], 'ok')
            rows = store.list('2026-12-01', '2027-01-01')
            self.assertEqual([row['start'][:10] for row in rows], ['2026-12-08', '2026-12-15', '2026-12-22'])

    async def test_natural_language_tool_flow_and_confirmation(self):
        with tempfile.TemporaryDirectory() as folder:
            store = Store(Path(folder) / 'calendar.sqlite')
            bus = EventBus()
            planning = ToolCall('create', 'agenda_create', json.dumps(dict(
                title='Algoritmi', kind='event', start='2026-12-01T14:00', end='2026-12-01T17:00',
                rrule='FREQ=WEEKLY;BYDAY=TU;UNTIL=20261220', notify_minutes=30,
            )))
            provider = ScriptedAI([[ToolCalls((planning,))], [TextDelta('Ho inserito le lezioni.')]])
            context = ContextManager()
            tools = ToolManager(Settings(), bus, provider)
            self.addAsyncCleanup(tools.close)
            register_productivity_tools(tools, SimpleNamespace(store=store, cloud_mail=False), context)
            queue = bus.subscribe()
            orchestrator = Orchestrator(bus, provider, tools, context, Settings())
            await orchestrator._run('voice-1', 'test', 'Lezione di Algoritmi ogni martedì dalle 14 alle 17 fino al 20 dicembre. Avvisami mezz’ora prima.')
            result = next(e.payload['result'] for e in list(queue._queue) if e.type == EventType.TOOL_RESULT)
            self.assertTrue(result['ok'])
            rows = store.list('2026-12-01', '2026-12-24')
            self.assertEqual(len(rows), 3)
            series = rows[0]['series_id']
            deletion = ToolCall('delete', 'agenda_delete', json.dumps({'id': series, 'scope': 'series'}))
            pending = await tools.execute(deletion, 'voice-2', session_id='test', user_text='Cancella la serie')
            confirm = ToolCall('confirm', 'agenda_confirm', json.dumps({'code': pending['code']}))
            self.assertFalse((await tools.execute(confirm, 'voice-2', session_id='test', user_text='Confermo'))['ok'])
            self.assertFalse((await tools.execute(confirm, 'voice-3', session_id='test', user_text='Non confermo'))['ok'])
            self.assertTrue((await tools.execute(confirm, 'voice-4', session_id='test', user_text='Sì, confermo.'))['ok'])
            self.assertEqual(store.list('2026-12-01', '2026-12-24'), [])
