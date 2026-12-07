import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch
import httpx
from config.settings import Settings
from core.ai_manager import AIManager
from core.context_manager import ContextManager
from core.event_bus import EventBus
from core.events import Event, EventType
from core.orchestrator import Orchestrator
from core.router import DirectRouteParser, Route, infer_route
from core.output_manager import OutputManager
from core.tool_dispatcher import resolve_dispatch
from providers.base_provider import TextDelta, ToolCall, ToolCalls, ProviderError, OpenAICompatibleProvider
from productivity.store import Store
from timers.manager import TimerManager
from timers.tools import register_timer_tools
from tools.desktop_tools import register_desktop_tools
from tools.tool_manager import Tool, ToolManager, _brief_research_answer, string


class FakeProvider:
    def __init__(self, name, scripts):
        self.name, self.scripts, self.requests = name, list(scripts), []

    async def stream(self, messages, tools):
        self.requests.append((list(messages), list(tools)))
        for item in self.scripts.pop(0):
            if isinstance(item, Exception): raise item
            if item == 'WAIT': await asyncio.sleep(30)
            else: yield item

    async def close(self): pass


class BrainTests(unittest.IsolatedAsyncioTestCase):
    async def test_compound_terminal_actions_execute_in_order_and_skip_final_model_round(self):
        app = ToolCall('open', 'desktop_open_app', '{"application":"firefox"}')
        timer = ToolCall('timer', 'timer_create', '{"seconds":420,"name":"Focus"}')
        provider = FakeProvider('gemini', [[ToolCalls((app,))], [ToolCalls((timer,))], [ProviderError('gemini: HTTP 429')]])
        await self.setup_brain(provider)
        self.orch.use_dispatcher = True
        calls = []

        async def open_app(args, ctx):
            calls.append(args['application'])
            return {'ok': True, 'local_reply': 'Firefox avviato.'}

        self.tools.register(Tool('desktop_open_app', Route.ACTION, 'Apertura',
                                 {'application': string('App')}, ['application'], open_app))
        with TemporaryDirectory() as directory:
            manager = TimerManager(Store(Path(directory) / 'timer.db'))
            self.orch.timers = manager
            register_timer_tools(self.tools, manager)
            await self.request(text='Apri Firefox e poi imposta un timer di 7 minuti chiamato Focus.')
            events = await self.collect()
            tools = [event.payload['name'] for event in events if event.type == EventType.TOOL_RESULT]
            self.assertEqual(tools, ['desktop_open_app', 'timer_create'])
            self.assertEqual(calls, ['firefox'])
            self.assertEqual(len(manager.list()), 1)
            self.assertIn('Focus', events[-1].payload['text'])
            self.assertIn('Firefox', events[-1].payload['text'])
            self.assertEqual(events[-1].payload['status'], 'ok')
            self.assertEqual(len(provider.requests), 2)

    async def test_named_and_listed_timers_use_the_same_local_state(self):
        provider = FakeProvider('gemini', [])
        await self.setup_brain(provider)
        with TemporaryDirectory() as directory:
            manager = TimerManager(Store(Path(directory) / 'timer.db'))
            manager.create(600, 'Meridiana')
            self.orch.timers = manager
            register_timer_tools(self.tools, manager)
            for index, question in enumerate(('Quanto manca al timer Meridiana?', 'Elenca i timer attivi.')):
                rid = str(index)
                await self.request(rid, question)
                result = (await self.collect(rid))[-1].payload
                self.assertIn('Meridiana', result['text'])
                self.assertEqual(result['provider'], 'local')
            self.assertFalse(provider.requests)

    def test_population_ranking_does_not_present_conflicting_urban_count_as_municipal(self):
        answer = 'La città più popolosa è Zurigo. Ha 689.657 abitanti. Le fonti mostrano discrepanze.'
        reply = _brief_research_answer(answer, 'Qual è la città più popolosa della Svizzera?')
        self.assertIn('Zurigo', reply)
        self.assertIn('area urbana', reply)
        self.assertNotIn('689.657', reply)

    async def setup_brain(self, primary, fallback=None):
        self.settings = Settings(ollama_enabled=False, first_event_timeout=1)
        self.bus = EventBus()
        self.ai = AIManager(self.settings, primary=primary, fallback=fallback,
                            specialist=FakeProvider('specialist', [[TextDelta('Analisi specialistica')]]))
        self.tools = ToolManager(self.settings,self.bus,self.ai)
        self.context = ContextManager()
        self.orch = Orchestrator(self.bus,self.ai,self.tools,self.context,self.settings)
        self.queue = self.bus.subscribe()
        await self.orch.start()
        self.addAsyncCleanup(self.ai.close)
        self.addAsyncCleanup(self.tools.close)
        self.addAsyncCleanup(self.orch.stop)

    async def request(self, rid='r1', text='Raccontami qualcosa'):
        await self.bus.publish(Event(EventType.USER_REQUEST,'test',{'text':text,'session_id':'test'},rid))

    async def collect(self, rid='r1'):
        result=[]
        while True:
            event = await asyncio.wait_for(self.queue.get(),3)
            if event.request_id != rid: continue
            result.append(event)
            if event.type==EventType.LLM_COMPLETED: return result

    async def test_greeting_skips_provider(self):
        p = FakeProvider('gemini', [])
        await self.setup_brain(p)
        await self.request(text='Ciao, NEO!')
        events = await self.collect()
        self.assertEqual(events[-1].payload['provider'], 'local')
        self.assertFalse(p.requests)

    async def test_definition_has_no_tools(self):
        p = FakeProvider('gemini', [[TextDelta('[[FAST]] Una spiegazione.')]])
        await self.setup_brain(p)
        await self.request(text="Cos'è un algoritmo?")
        events = await self.collect()
        self.assertEqual(events[-1].payload['status'], 'ok')
        self.assertEqual(p.requests[0][1], [])

    async def test_biography_skips_productivity_dispatcher(self):
        p = FakeProvider('gemini', [[TextDelta('[[FAST]] Una breve biografia.')]])
        await self.setup_brain(p)
        self.orch.use_dispatcher = True
        await self.request(text='chi è mario draghi?')
        events = await self.collect()
        self.assertEqual(events[-1].payload['status'], 'ok')
        self.assertEqual(p.requests[0][1], [])
        self.assertFalse(any(event.type == EventType.TOOL_REQUEST for event in events))

    def test_inferred_routes(self):
        questions = {
            'chi e mario draghi': Route.FAST,
            'Chi ha scritto la Divina Commedia?': Route.FAST,
            'Qual è la capitale della Francia?': Route.FAST,
            'Quanto fa 7 per 8?': Route.FAST,
            'Cerca le ultime notizie su Roma': None,
            'Chi è il presidente attuale della Francia?': None,
            'Cerca fonti su Dante': None,
            'Cerca sul web Dante e salva i risultati': None,
            'Chi è Dante e apri il calendario': None,
            'Cerca un file nel computer': None,
        }
        for question, expected in questions.items():
            with self.subTest(question=question):
                self.assertEqual(infer_route(question)[0], expected)

    def test_direct_call_rejects_tool_outside_selected_catalog(self):
        with self.assertRaises(ProviderError):
            resolve_dispatch(ToolCall('test', 'get_current_time', '{}'), {'search_web'})

    async def test_dispatcher_accepts_authorized_direct_call(self):
        direct = ToolCall('allowed', 'get_current_time', '{"timezone":"Europe/Rome"}')
        p = FakeProvider('gemini', [[ToolCalls((direct,))]])
        await self.setup_brain(p)
        self.orch.use_dispatcher = True
        await self.request(text='Dimmi che ore sono a Roma')
        events = await self.collect()
        self.assertEqual(p.requests[0][1][0]['function']['name'], 'dispatch')
        result = next(event.payload['result'] for event in events if event.type == EventType.TOOL_RESULT)
        self.assertTrue(result['ok'])
        self.assertEqual(events[-1].payload['status'], 'ok')

    async def test_dispatcher_recovers_without_executing_rejected_call(self):
        calls = (ToolCall('rejected', 'delete_file', '{}'), ToolCall('malformed', 'dispatch', '[]'))
        p = FakeProvider('gemini', [[ToolCalls((calls[0],))], [TextDelta('Mi serve un chiarimento.')],
                                    [ToolCalls((calls[1],))], [TextDelta('Mi serve un chiarimento.')]])
        await self.setup_brain(p)
        self.orch.use_dispatcher = True
        for index, call in enumerate(calls):
            with self.subTest(call=call.name):
                rid = f'r{index}'
                await self.request(rid, text='Mi serve una mano')
                events = await self.collect(rid)
                self.assertFalse(any(event.type == EventType.TOOL_REQUEST for event in events))
                self.assertIn('Dispatcher', p.requests[2 * index + 1][0][-1]['content'])
                self.assertEqual(events[-1].payload['status'], 'ok')

    async def test_desktop_launch_confirms_agent_result_in_one_call(self):
        launch = ToolCalls((ToolCall('open', 'desktop_open_app', '{"application":"firefox"}'),))
        provider = FakeProvider('gemini', [[launch], [launch], [launch], [TextDelta('Ho completato entrambe le richieste.')]])
        await self.setup_brain(provider)
        register_desktop_tools(self.tools)
        self.orch.use_dispatcher = True
        requests = []

        def fake_agent(request):
            requests.append(json.loads(request.content)['application'])
            if len(requests) == 2:
                return httpx.Response(200, json={'ok': False, 'error': 'Applicazione non disponibile.'})
            return httpx.Response(200, json={'ok': True, 'application': 'firefox', 'status': 'launch_requested'})

        desktop_http = SimpleNamespace(AsyncClient=lambda **kwargs: httpx.AsyncClient(
            transport=httpx.MockTransport(fake_agent)), HTTPError=httpx.HTTPError)
        turns = [('Apri Firefox', 'Ho avviato Firefox.'), ('Apri Firefox', 'Applicazione non disponibile.'),
                 ('Apri Firefox e poi mostrami il calendario', 'Ho completato entrambe le richieste.')]
        with (patch('tools.desktop_tools.httpx', desktop_http),
              patch('tools.desktop_tools.read_token', return_value='fixture'),
              patch('core.orchestrator.classify_intent', return_value='desktop')):
            for index, (question, reply) in enumerate(turns):
                await self.request(str(index), question)
                self.assertEqual((await self.collect(str(index)))[-1].payload['text'], reply)
        self.assertEqual(requests, ['firefox'] * 3)
        self.assertEqual(len(provider.requests), 4)

    async def test_timer_create_uses_one_native_call_and_confirms_persisted_duration(self):
        tool = ToolCalls((ToolCall('timer', 'timer_create', '{"seconds":720,"name":"Pasta"}'),))
        invalid = ToolCalls((ToolCall('invalid', 'timer_create', '{"seconds":0,"name":"Errore"}'),))
        provider = FakeProvider('gemini', [[tool], [invalid]])
        await self.setup_brain(provider)
        self.orch.use_dispatcher = True
        with TemporaryDirectory() as folder:
            timers = TimerManager(Store(Path(folder) / 'timer.sqlite'))
            self.orch.timers = timers
            register_timer_tools(self.tools, timers)
            await self.request(text='Imposta un timer per la pasta di 12 minuti.')
            result = (await self.collect())[-1].payload
            self.assertEqual(result['text'], 'Timer «Pasta» impostato per 12 minuti.')
            self.assertEqual(timers.list()[0]['duration'], 720)
            await self.request('r2', text='Imposta un timer di 10 minuti.')
            self.assertEqual((await self.collect('r2'))[-1].payload['text'], 'Argomenti dello strumento non validi')
            self.assertEqual(len(timers.list()), 1)
        self.assertEqual(len(provider.requests), 2)
        self.assertEqual([tool['function']['name'] for tool in provider.requests[0][1]],
                         ['timer_create', 'timer_list', 'timer_change', 'timer_clear'])

    async def test_explicit_research_uses_tavily_directly(self):
        p = FakeProvider('gemini', [])
        await self.setup_brain(p)
        self.tools.settings = Settings(tavily_api_key='test')
        await self.tools.http.aclose()

        def handler(request):
            self.assertEqual(request.url.host, 'api.tavily.com')
            body = json.loads(request.content)
            self.assertEqual(body['include_answer'], 'basic')
            self.assertEqual(body['language'], 'it')
            self.assertTrue(body['query'].endswith('Rispondi in italiano.'))
            self.assertIn('notizie', body['query'])
            return httpx.Response(200, json={'answer': 'Una notizia.', 'results': [
                {'title': 'Fonte', 'url': 'https://example.com/notizia'}
            ]})

        self.tools.http = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        await self.request(text='Cerca sul web notizie su Roma')
        events = await self.collect()
        self.assertEqual(events[-1].payload['provider'], 'tavily')
        self.assertIn('https://example.com/notizia', events[-1].payload['text'])
        spoken = next(event.payload['speech_text'] for event in events if event.type == EventType.LLM_TOKEN)
        self.assertEqual(spoken, 'Una notizia.')
        self.assertFalse(p.requests)

    async def test_tavily_shortens_long_answers_and_keeps_caveats_and_unique_links(self):
        provider = FakeProvider('gemini', [])
        await self.setup_brain(provider)
        self.tools.settings = Settings(tavily_api_key='fixture')
        await self.tools.http.aclose()
        answer = ('Secondo il dott. Rossi il servizio potrebbe ripartire lunedì mattina. '
                  'Gli orari indicativi sono dalle nove alle dodici. '
                  'Il servizio serve da anni centinaia di persone che abitano e lavorano nella zona del centro. '
                  'La data non è confermata dal gestore. '
                  'Il servizio è molto apprezzato.')
        posts = []

        def respond(request):
            posts.append(request.url.host)
            return httpx.Response(200, json={'answer': answer, 'results': [
                {'title': ' Avviso   del gestore ', 'url': 'https://example.com/avviso'},
                {'title': 'Copia', 'url': 'https://example.com/avviso'},
            ]})

        self.tools.http = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        with patch('core.orchestrator.classify_intent', return_value='research_explicit'):
            await self.request(text='Cerca sul web quando riparte il servizio')
            events = await self.collect()
        expected = ('Secondo il dott. Rossi il servizio potrebbe ripartire lunedì mattina. '
                    'Gli orari indicativi sono dalle nove alle dodici. La data non è confermata dal gestore.')
        output = next(event.payload for event in events if event.type == EventType.LLM_TOKEN)
        self.assertEqual(output['speech_text'], expected)
        self.assertEqual(output['text'], expected + '\n\nFonti\n- Avviso del gestore: https://example.com/avviso')
        self.assertEqual(posts, ['api.tavily.com'])
        self.assertFalse(provider.requests)

    def test_tavily_keeps_all_parts_of_a_requested_comparison(self):
        answer = ('Il servizio di base si attiva rapidamente e permette di partire con un costo ridotto. '
                  'Può essere comodo se hai solo un progetto e lavori sempre con lo stesso gruppo. '
                  'Il limite principale è la mancanza di assistenza fuori orario nei fine settimana. '
                  'Il servizio avanzato include invece il supporto in fasce più estese.')
        self.assertEqual(_brief_research_answer(answer, 'Quali vantaggi e limiti hanno i due servizi?'), answer)

    async def test_gemini_search_standalone_keeps_sources_off_the_voice_channel(self):
        provider = FakeProvider('gemini', [])
        provider.search = AsyncMock(return_value={'local_reply': 'Una notizia.', 'sources': ['https://example.com']})
        await self.setup_brain(provider)
        self.tools.settings = Settings(web_search_provider='gemini')
        await self.request(text='Quali sono le notizie di oggi a Roma?')
        events = await self.collect()
        provider.search.assert_awaited_once_with('Quali sono le notizie di oggi a Roma?')
        token = next(event.payload for event in events if event.type == EventType.LLM_TOKEN)
        self.assertEqual(token['speech_text'], 'Una notizia.')
        self.assertIn('https://example.com', token['text'])
        self.assertEqual(events[-1].payload['provider'], 'gemini')
        self.assertFalse(provider.requests)
        self.assertFalse(self.context.sessions['test'])

    async def test_gemini_search_compound_reports_sources_before_continuing(self):
        call = ToolCall('research', 'search_web', '{"query":"notizie su Roma"}')
        provider = FakeProvider('gemini', [[ToolCalls((call,))], [TextDelta('Continuo la richiesta.')]])
        provider.search = AsyncMock(return_value={'local_reply': 'Una notizia.', 'sources': ['https://example.com']})
        await self.setup_brain(provider)
        self.tools.settings = Settings(web_search_provider='gemini')
        await self.request(text='Quali sono le notizie di oggi a Roma e apri Firefox')
        events = await self.collect()
        self.assertIn('Una notizia.\n\nFonti\nhttps://example.com', events[-1].payload['text'])
        followup = json.loads(provider.requests[1][0][-1]['content'])
        self.assertTrue(followup['displayed_to_user'])
        self.assertNotIn('https://example.com', json.dumps(followup))

    async def test_single_invalid_dispatch_only_gets_one_correction(self):
        def malformed(ident):
            return ToolCalls((ToolCall(ident, 'dispatch', '{"action":"search_web","arguments":"{"}'),))

        provider = FakeProvider('gemini', [[malformed('first')], [malformed('second')]])
        await self.setup_brain(provider)
        self.orch.use_dispatcher = True
        with patch('core.orchestrator.classify_intent', return_value=None):
            await self.request(text='Puoi aiutarmi con una cosa?')
            events = await self.collect()
        self.assertEqual(len(provider.requests), 2)
        self.assertEqual(events[-1].payload['status'], 'error')
        self.assertIn('dopo la correzione', events[-1].payload['error'])
        self.assertFalse(any(event.type == EventType.TOOL_STARTED for event in events))

    async def test_presence_question_skips_encoder_and_provider(self):
        provider = FakeProvider('gemini', [])
        await self.setup_brain(provider)
        with (patch('core.orchestrator.classify_intent') as router,
              self.assertLogs('NEO.Debug', level='DEBUG') as debug):
            await self.request(text='Ci sei?')
            events = await self.collect()
        router.assert_not_called()
        self.assertNotIn('Ci sei?', ' '.join(debug.output))
        self.assertTrue(any('characters=7' in message for message in debug.output))
        self.assertEqual(events[-1].payload['text'], 'Sì, ci sono. Dimmi pure.')
        self.assertFalse(provider.requests)

    async def test_semantic_current_question_uses_gemini_without_tavily(self):
        provider = FakeProvider('gemini', [])
        provider.search = AsyncMock(return_value={'local_reply': 'Partita alle 20.45.', 'sources': ['https://example.com']})
        await self.setup_brain(provider)
        with patch('core.orchestrator.classify_intent', return_value='research'):
            await self.request(text='Chi gioca domani della Serie A?')
            events = await self.collect()
        self.assertEqual(events[-1].payload['provider'], 'gemini')
        provider.search.assert_awaited_once_with('Chi gioca domani della Serie A?')
        self.assertFalse(provider.requests)

    async def test_current_research_uses_tavily_only_for_gemini_billing(self):
        from providers.gemini_provider import GeminiSearchBillingRequired
        provider = FakeProvider('gemini', [])
        provider.search = AsyncMock(side_effect=GeminiSearchBillingRequired('Billing required', status_code=429))
        await self.setup_brain(provider)
        self.tools.settings = Settings(tavily_api_key='fixture')
        await self.tools.http.aclose()
        requests = []
        def respond(request):
            requests.append(request.url.host)
            return httpx.Response(200, json={'answer': 'Dato verificato.', 'results': []})
        self.tools.http = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        with patch('core.orchestrator.classify_intent', return_value='research'):
            await self.request(text='Quanti abitanti ha Milano?')
            events = await self.collect()
        provider.search.assert_awaited_once()
        self.assertEqual(requests, ['api.tavily.com'])
        self.assertEqual(events[-1].payload['provider'], 'tavily')
        self.assertIn('Dato verificato.', events[-1].payload['text'])

    async def test_unclassified_model_search_never_uses_tavily_when_gemini_fails(self):
        call = ToolCall('research', 'search_web', '{"query":"notizie su Roma"}')
        provider = FakeProvider('gemini', [[ToolCalls((call,))]])
        provider.search = AsyncMock(side_effect=ProviderError('Ricerca integrata indisponibile'))
        await self.setup_brain(provider)
        self.orch.use_dispatcher = True
        self.tools.settings = Settings(tavily_api_key='test')
        with patch('core.orchestrator.classify_intent', return_value=None):
            await self.request(text='Puoi aggiornarmi su Roma?')
            events = await self.collect()
        self.assertIn('Non ho potuto verificare', events[-1].payload['text'])
        self.assertEqual(events[-1].payload['provider'], 'gemini')
        provider.search.assert_awaited_once()
        self.assertEqual(len(provider.requests), 1)

    async def test_compound_request_can_continue_after_search(self):
        call = ToolCall('research', 'search_web', '{"query":"notizie su Roma"}')
        p = FakeProvider('gemini', [[ToolCalls((call,))], [TextDelta('Continuo la richiesta.')]])
        await self.setup_brain(p)
        self.tools.settings = Settings(tavily_api_key='test')
        await self.tools.http.aclose()
        self.tools.http = httpx.AsyncClient(transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json={'results': []})))
        await self.request(text='Cerca sul web notizie su Roma e salva i risultati')
        events = await self.collect()
        self.assertEqual(events[-1].payload['text'], 'Continuo la richiesta.')
        self.assertEqual(p.requests[1][0][-1]['role'], 'tool')

    async def test_fast_stream_and_memory(self):
        p=FakeProvider('groq', [[TextDelta('[[FA'),TextDelta('ST]] Ciao!')], [TextDelta('[[STANDARD]] Ancora ciao.')]])
        await self.setup_brain(p)
        await self.request()
        events=await self.collect()
        self.assertEqual(events[-1].payload['text'],'Ciao!')
        self.assertEqual(events[-1].payload['status'],'ok')
        self.assertEqual([e.payload['route'] for e in events if e.type==EventType.ROUTE_SELECTED],['FAST'])
        await self.request('r2','Ancora')
        await self.collect('r2')
        self.assertEqual(len(p.requests),2)
        self.assertEqual(p.requests[1][0][2]['content'],'Ciao!')

    async def test_action_marker_is_not_displayed_or_spoken(self):
        p = FakeProvider('groq', [[TextDelta('[[ACT'), TextDelta('ION]]'), TextDelta('\nRisposta.')]])
        await self.setup_brain(p)
        await self.request()
        events = await self.collect()
        self.assertEqual(events[-1].payload['text'], 'Risposta.')
        self.assertEqual([e.payload['route'] for e in events if e.type == EventType.ROUTE_SELECTED], ['DIRECT'])

    async def test_local_clock_skips_provider(self):
        p = FakeProvider('gemini', [])
        await self.setup_brain(p)
        await self.request(text='che ore sono?')
        events = await self.collect()
        self.assertEqual(events[-1].payload['provider'], 'local')
        self.assertRegex(events[-1].payload['text'], r'^Sono le \d{2}:\d{2}\.$')
        self.assertFalse(p.requests)

    async def test_tool_call_and_context(self):
        call=ToolCall('c1','get_current_time','{"timezone":"Europe/Rome"}')
        p=FakeProvider('groq',[[ToolCalls((call,))],[TextDelta('Ora italiana.')]])
        await self.setup_brain(p)
        await self.request(text='Che ore sono a Roma?')
        events=await self.collect()
        self.assertEqual(events[-1].payload['status'],'ok')
        result=next(e.payload['result'] for e in events if e.type==EventType.TOOL_RESULT)
        self.assertTrue(result['ok'])
        self.assertEqual(p.requests[1][0][-1]['role'],'tool')
        self.assertEqual(p.requests[1][0][-1]['tool_call_id'],'c1')
        self.assertEqual([e.payload['route'] for e in events if e.type==EventType.ROUTE_SELECTED],['ACTION'])

    async def test_deep(self):
        p=FakeProvider('groq',[[ToolCalls((ToolCall('d','delegate_deep','{"question":"Analizza"}'),))],[TextDelta('Analisi specialistica')]])
        await self.setup_brain(p)
        await self.request()
        events=await self.collect()
        self.assertEqual(events[-1].payload['text'],'Analisi specialistica')
        self.assertEqual(len(self.ai.specialist.requests),1)

    async def test_fallback_before_output(self):
        p=FakeProvider('groq',[[ProviderError('503',retryable=True)]])
        q=FakeProvider('ollama',[[TextDelta('[[FAST]] Locale')]])
        await self.setup_brain(p,q)
        await self.request()
        events=await self.collect()
        self.assertEqual(events[-1].payload['provider'],'ollama')
        self.assertEqual(events[-1].payload['text'],'Locale')

    async def test_no_fallback_after_output(self):
        p=FakeProvider('groq',[[TextDelta('[[FAST]] Parziale'),ProviderError('503',retryable=True)]])
        q=FakeProvider('ollama',[[TextDelta('Non deve apparire')]])
        await self.setup_brain(p,q)
        await self.request()
        events=await self.collect()
        self.assertEqual(events[-1].payload['status'],'error')
        self.assertFalse(q.requests)
        self.assertEqual(len(self.context.sessions['test']),0)

    async def test_interrupt(self):
        await self.setup_brain(FakeProvider('groq',[['WAIT']]))
        await self.request()
        await self.bus.publish(Event(EventType.INTERRUPT,'test',{},'r1'))
        events=await self.collect()
        self.assertEqual(events[-1].payload['status'],'cancelled')

    async def test_tool_validation_and_unconnected_worker(self):
        await self.setup_brain(FakeProvider('groq',[]))
        result=await self.tools.execute(ToolCall('1','get_current_time','{"timezone":12}'),'r')
        self.assertFalse(result['ok'])
        result=await self.tools.execute(ToolCall('2','inspect_camera','{"question":"Cosa vedi?"}'),'r')
        self.assertFalse(result['ok'])

    async def test_tts_phrases(self):
        bus=EventBus(); output=OutputManager(bus,tts_enabled=True)
        queue=bus.subscribe(EventType.SPEAK_REQUEST)
        await output.start()
        self.addAsyncCleanup(output.stop)
        await bus.publish(Event(EventType.LLM_TOKEN,'test',{'text':'Ciao. Come '},'r'))
        await bus.publish(Event(EventType.LLM_TOKEN,'test',{'text':'va?'},'r'))
        await bus.publish(Event(EventType.LLM_COMPLETED,'test',{'status':'ok'},'r'))
        self.assertEqual((await asyncio.wait_for(queue.get(),2)).payload['text'],'Ciao.')
        self.assertEqual((await asyncio.wait_for(queue.get(),2)).payload['text'],'Come va?')

    async def test_http_fragmented_tool_call(self):
        chunks=[{'choices':[{'delta':{'tool_calls':[{'index':0,'id':'call_1','function':{'name':'get_current_time','arguments':'{"time'}}]},'finish_reason':None}]},
                {'choices':[{'delta':{'tool_calls':[{'index':0,'function':{'arguments':'zone":"Europe/Rome"}'}}]},'finish_reason':'tool_calls'}]}]
        body=''.join('data: '+json.dumps(c)+'\n\n' for c in chunks)+'data: [DONE]\n\n'
        def handler(request):
            self.assertIn('max_completion_tokens',json.loads(request.content))
            return httpx.Response(200,text=body)
        client=httpx.AsyncClient(transport=httpx.MockTransport(handler))
        provider=OpenAICompatibleProvider('groq','https://example.test/v1','test',client=client)
        self.addAsyncCleanup(provider.close)
        events=[event async for event in provider.stream([],[]) ]
        self.assertEqual(events[0].calls[0].arguments,'{"timezone":"Europe/Rome"}')


if __name__=='__main__': unittest.main()
