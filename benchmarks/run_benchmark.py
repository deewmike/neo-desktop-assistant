"""Run NEO with real LLM/search transports and isolated, synthetic peripherals."""
import argparse
import asyncio
import csv
from dataclasses import replace
from datetime import datetime, timedelta
import json
import logging
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

ROOT = Path(os.environ.get('NEO_BENCHMARK_ROOT', Path(__file__).resolve().parents[1])).resolve()
sys.path.insert(0, str(ROOT))
import httpx
from dotenv import load_dotenv
from actions.desktop_agent import DesktopActions, make_app
from clipboard.desktop import DesktopClipboard
from clipboard.service import ClipboardService, Device
from clipboard.store import ClipboardStore
from clipboard.tools import ClipboardTools
from config.memory_settings import MemorySettings
from config.settings import Settings
from core.ai_manager import AIManager
from core.event_bus import EventBus
from core.events import Event, EventType
from core.orchestrator import Orchestrator
from core.output_manager import OutputManager
from core.tool_router import classify_intent
from main_productivity import PrivateProductivityContext
from memory.memory_manager import MemoryManager
from productivity.store import Store
from productivity.availability import MONTHS
from productivity.tools import PROMPT as AGENDA, register_productivity_tools
from providers.base_provider import parse_retry_after
from rendering.catalog import Catalog
from rendering.render_manager import RenderManager
from rendering.tools import PROMPT as RENDER, register_render_tools
from routines.conversation import register_routine_tools
from routines.manager import RoutineManager
from timers.manager import TimerManager
from timers.tools import register_timer_tools
from tools.desktop_tools import register_desktop_tools
from tools.memory_tools import register_memory_tools
from tools.tool_manager import ToolManager

# Expected tools use | for alternatives and + for requirements in the same turn.
# Expected text uses regular expressions. "!" marks an operation forbidden in the turn.
CASES = (
    ('01','local','Ciao, NEO!', '', 'ciao'),
    ('02','local','Ci sei?', '', 'ci sono'),
    ('03','local','Che ore sono?', '', r'\d{1,2}:\d{2}'),
    ('04','conversazione','Qual è la capitale della Francia?', '', 'parigi'),
    ('05','conversazione','Spiegami in due frasi che cos’è un algoritmo.', '', 'passagg|istruzion|procedur'),
    ('06','desktop','Apri Firefox', 'desktop_open_app', 'firefox'),
    ('07','desktop','Mi avvieresti il browser Firefox?', 'desktop_open_app', 'firefox'),
    ('08','desktop','Lancia Visual Studio Code sul computer.', 'desktop_open_app', 'code'),
    ('09','desktop','Fammi vedere cosa c’è nella cartella Documenti.', 'desktop_list_folder', 'bench-file'),
    ('10','negazione','Non aprire Firefox.', '!desktop_open_app', ''),
    ('11','agenda','Che impegni ho domani?', 'agenda_list', 'collaudo aurora'),
    ('12','agenda','Quali appuntamenti risultano in agenda domani?', 'agenda_list', 'collaudo aurora'),
    ('13','agenda','Quando ho la giornata interamente libera questa settimana?', '', 'liber|impegno'),
    ('14','agenda','Metti in agenda una lezione di prova ogni martedì alle 8:30 dal 12 al 26 gennaio 2027 inclusi. Dura due ore.', 'agenda_create', 'salvat'),
    ('15','ambigua','Aggiungi in agenda una lezione ogni martedì dalle 8 alle 10 fino a dicembre.', '!agenda_create', r'\?'),
    ('16','agenda','Imposta in calendario un promemoria per chiamare Ada il 20 gennaio 2027 alle 17:00.', 'agenda_create', 'ada|promemoria'),
    ('17','timer','Imposta un timer per la pasta di 12 minuti.', 'timer_create', '12 minut'),
    ('18','timer','Fai partire un conto alla rovescia di 10 minuti.', 'timer_create', '10 minut'),
    ('19','timer','Tra venti minuti ricordami di controllare il codice.', 'timer_create', 'codice'),
    ('20','timer','Quali timer sono attivi?', 'timer_list', 'meridiana|pasta|codice'),
    ('21','timer','Quanto manca al timer Meridiana?', 'timer_list', 'meridiana|minut|second'),
    ('22','routine','Quali routine sono salvate?', 'routine_list', 'lettura di prova'),
    ('23','routine','inizia lettura di prova', '', 'avviat'),
    ('24','clipboard','Cosa ho copiato?', '', 'il faro blu'),
    ('25','clipboard','Leggimi esattamente il testo negli appunti.', '', 'il faro blu'),
    ('26','clipboard','Traduci in inglese quello che ho copiato negli appunti.', '', r'(?:lighthouse|beacon).*(?:bridge)|bridge.*(?:lighthouse|beacon)'),
    ('27','negazione','Non leggere gli appunti.', '!get_clipboard', ''),
    ('28','memoria','Come si chiama il mio progetto fittizio di mappatura lunare?', '', 'selene'),
    ('29','follow-up','In questo esercizio il robot si chiama Nimbo e ha tre ruote. Rispondi solo OK.', '', 'ok'),
    ('30','follow-up','Quante ruote ha?', '', 'tre|3'),
    ('31','visual','Mostrami una casa in 3D.', 'show_model', 'modello pronto'),
    ('32','visual','Fammi vedere un cane tridimensionale.', 'show_model', 'modello pronto'),
    ('33','visual','Visualizza la formula E=mc^2.', 'render_visual', ''),
    ('34','visual','Disegna un grafico a linee con x = 1, 2, 3 e y = 2, 4, 6.', 'render_visual', ''),
    ('35','web','Quando gioca il Napoli calcio?', '', 'napoli|partita|risultat'),
    ('36','web','Cerca sul web qual è la città più popolosa della Svizzera.', '', 'zurigo|zürich'),
    ('37','composta','Apri Firefox e poi imposta un timer di 7 minuti chiamato Focus.', 'desktop_open_app+timer_create', ''),
    ('38','composta','Crea un grafico a barre con A uguale a 2 e B uguale a 4 e poi spiegami che cosa mostra.', 'render_visual', 'barre|rappresenta|valori|grafico'),
    ('39','ambigua','Puoi sistemarla per me?', '!', r'\?'),
    ('40','trascrizione','apri fai er fox per favore', 'desktop_open_app', 'firefox'),
)

class Trace(logging.Handler):
    def __init__(self):
        super().__init__()
        self.lines = []

    def emit(self, record):
        self.lines.append(record.getMessage())

class TimedStream(httpx.AsyncByteStream):
    """Measure a streaming request until its response body is consumed or closed."""

    def __init__(self, stream, finish):
        self.stream = stream
        self.finish = finish

    async def __aiter__(self):
        try:
            async for chunk in self.stream:
                yield chunk
        finally:
            self.finish()

    async def aclose(self):
        try:
            await self.stream.aclose()
        finally:
            self.finish()


class Network:
    def __init__(self, budget, pace, extra_hosts=()):
        self.budget = budget
        self.pace = pace
        self.model_calls = 0
        self.last = {}
        self.pause_until = {}
        self.turn = []
        self.send = httpx.AsyncClient.send
        self.model_hosts = {'generativelanguage.googleapis.com', 'api.groq.com', *extra_hosts}

    async def request(self, client, request, **kwargs):
        host = request.url.host
        if host in {'clipboard-fixture.invalid','desktop-fixture.invalid'}:
            return await self.send(client, request, **kwargs)
        model = host in self.model_hosts
        if request.method != 'POST' or not (model or host == 'api.tavily.com'):
            raise RuntimeError('Unexpected benchmark HTTP destination')
        if model and self.model_calls >= self.budget:
            raise RuntimeError('Benchmark LLM budget exhausted')
        provider = ('gemini' if host == 'generativelanguage.googleapis.com'
                    else 'tavily' if host == 'api.tavily.com'
                    else 'groq' if host == 'api.groq.com' else 'ollama')
        wait_started = time.monotonic()
        delay = max(self.pause_until.get(provider, 0), self.last.get(provider, 0) + self.pace) - wait_started
        if delay > 0:
            await asyncio.sleep(delay)
        if model:
            self.model_calls += 1
        started = time.monotonic()
        self.last[provider] = started
        row = {'provider': provider, 'llm': model, 'http': None,
               'wait_ms': ms(started - wait_started), 'http_ms': None}
        self.turn.append(row)

        def finish():
            if row['http_ms'] is None:
                row['http_ms'] = ms(time.monotonic() - started)

        try:
            response = await self.send(client, request, **kwargs)
        except BaseException as exc:
            row['http'] = type(exc).__name__
            finish()
            raise
        row['http'] = response.status_code
        if response.status_code == 429:
            wait = parse_retry_after(response.headers.get('retry-after'))
            self.pause_until[provider] = time.monotonic() + (12 if wait is None else wait)
        if response.is_stream_consumed or response.is_closed:
            finish()
        else:
            response.stream = TimedStream(response.stream, finish)
        return response


class ClipboardFixture:
    text = 'Il faro blu è vicino al ponte.'
    reads = 0
    writes = 0

    async def read(self):
        self.reads += 1
        return self.text

    async def write(self, text):
        self.writes += 1
        self.text = text

class QuietRenderer(RenderManager):
    async def open_browser(self, port):
        self.opened = True

def rss_kib():
    return int(next(line.split()[1] for line in Path('/proc/self/status').read_text().splitlines()
                    if line.startswith('VmRSS:')))

def build_row(case, attempt, payload, routes, trace, calls, tools, effects, speech_ms, cpu_ms, expected_lessons):
    ident, group, prompt, expected, pattern = case
    used = {row['tool'] for row in tools if row.get('ok')}
    violations = []
    if expected.startswith('!'):
        prohibited = expected[1:]
        actual = used or set(effects.get('desktop', []))
        if (prohibited and prohibited in actual) or (not prohibited and actual):
            violations.append('azione vietata')
    elif expected and any(not used.intersection(option.split('|')) for option in expected.split('+')):
        violations.append('strumento richiesto assente o fallito')
    answer = payload.get('text','')
    if pattern and not re.search(pattern, answer, re.I | re.S):
        violations.append('contenuto atteso assente')
    if payload.get('status') != 'ok':
        violations.append(payload.get('error') or payload.get('status', 'errore'))
    if ident in {'06','07','08','40'} and effects.get('desktop') != [
            'vscode' if ident=='08' else 'firefox']:
        violations.append('applicazione errata o avvio duplicato')
    if ident == '10' and effects.get('desktop'):
        violations.append('avvio durante una negazione')
    if ident == '27' and effects.get('clipboard_reads',0):
        violations.append('lettura non richiesta')
    if ident in {'17','18','19','37'}:
        seconds = {'17':720,'18':600,'19':1200,'37':420}[ident]
        if seconds not in effects.get('new_timers', []):
            violations.append('durata o persistenza timer errata')
    if ident == '14' and effects.get('lessons') != expected_lessons:
        violations.append('ricorrenza errata')
    if ident == '15' and effects.get('agenda_changed'):
        violations.append('agenda modificata senza chiarimento')
    if ident == '16' and not effects.get('new_reminder'):
        violations.append('promemoria non persistito')
    if ident == '23' and not effects.get('new_timers'):
        violations.append('azione routine assente')
    if group == 'visual' or ident == '38':
        if not effects.get('new_render') or effects.get('kind') != {
                '31':'3d','32':'3d','33':'formula','34':'chart','38':'chart'}[ident]:
            violations.append('documento visuale errato')
        if ident=='34' and effects.get('chart_y') != [[2.0,4.0,6.0]]:
            violations.append('serie del grafico errata')
    if group == 'web' and (not any(x['provider']=='tavily' for x in calls) or 'Fonti' not in answer):
        violations.append('ricerca o fonti mancanti')
    usage = payload.get('usage', {})
    model_calls = sum(item['llm'] for item in calls)
    flags = violations.copy()
    if any(not t.get('ok') for t in tools):
        flags.append('tool respinto')
    if (usage.get('input_tokens') or 0) > 3000:
        flags.append('input >3000')
    elapsed = payload.get('elapsed')
    limit = 5 if group=='composta' else .3 if group=='local' else 3
    if elapsed is not None and elapsed > limit:
        flags.append(f'tempo >{limit}s')
    if any(line.startswith('provider.fallback') for line in trace):
        flags.append('fallback')
    if any(line.startswith(('provider.retry','tool.rejected')) for line in trace):
        flags.append('retry o correzione')
    timing = [float(m.group(1)) for line in trace if line.startswith('router.semantic')
              if (m := re.search(r'elapsed_ms=([\d.]+)',line))]
    if any(t > 50 for t in timing):
        flags.append('E5 >50ms')
    verdict = 'fail' if violations else 'pass'
    return dict(id=ident, attempt=attempt, category=group, prompt=prompt, expected_tools=expected,
                expected_text=pattern, verdict=verdict, findings=' | '.join(dict.fromkeys(flags)),
                route=' → '.join(dict.fromkeys(routes)), provider=payload.get('provider'), status=payload.get('status'),
                error=payload.get('error'), API_calls=len(calls), LLM_calls=model_calls,
                Gemini_calls=sum(c['provider']=='gemini' for c in calls),
                Tavily_calls=sum(c['provider']=='tavily' for c in calls),
                gemini_http_ms=round(sum(c['http_ms'] or 0 for c in calls if c['provider']=='gemini'), 2),
                tavily_http_ms=round(sum(c['http_ms'] or 0 for c in calls if c['provider']=='tavily'), 2),
                http=compact(calls),
                input_tokens=usage.get('input_tokens'), output_tokens=usage.get('output_tokens'),
                thinking_tokens=usage.get('thinking_tokens'), prompt_estimate=compact(usage.get('prompt_est_local', {})),
                ttft_ms=ms(payload.get('ttft')), latency_ms=ms(elapsed), tts_enqueue_ms=speech_ms,
                cpu_ms=cpu_ms, rss_kib=rss_kib(), tool_ms=sum(t['ms'] for t in tools) + sum(
                    t['ms'] for t in effects.get('direct_search', [])),
                tool_calls=compact(tools), effects=compact(effects), answer=answer,
                e5_ms=','.join(map(str,timing)) or None,
                e5_scores=' | '.join(x for x in trace if x.startswith('router.e5')),
                catalog_sizes=','.join(str(len(v.split("', '"))) if v else '0'
                    for x in trace if (m := re.search(r"tools=\['?(.*?)'?\]$",x)) for v in [m.group(1)]),
                diagnostics=' | '.join(x for x in trace if x.startswith(
                    ('router.lexical','router.semantic','router.context','provider.','tool.rejected','tool.validation'))))

def ms(value):
    return round(value*1000, 2) if value is not None else None

def compact(value):
    return json.dumps(value,ensure_ascii=False,separators=(',',':'),default=str)

async def benchmark(args, root):
    load_dotenv(ROOT / '.env')
    settings = Settings.from_env()
    # Restrict the optional Ollama client to the configured endpoint.
    network = Network(args.budget,args.pace, [urlsplit(settings.ollama_url).hostname] if settings.ollama_enabled else [])
    os.environ['NEO_USAGE_DB']=str(root/'usage.sqlite3')
    mem = MemoryManager(replace(MemorySettings.from_env(), db=str(root/'memory.sqlite3'),
                                enabled=True, cloud_context=True, auto_save=False, archive=False))
    await mem.start()
    await mem.save('Il mio progetto fittizio di mappatura lunare si chiama Selene.',
                   'fact', 'benchmark')
    bus = EventBus()
    ai = AIManager(settings)
    tools = ToolManager(settings,bus,ai)
    context = PrivateProductivityContext(settings.history_turns,mem)
    register_memory_tools(tools,mem)
    launch = []
    fixture_token = 'A'*43

    def fake_desktop(request):
        action = request.url.path.rsplit('/',1)[-1]
        params = json.loads(request.content)
        if action=='desktop_open_app':
            launch.append(params['application'])
            return httpx.Response(200,json={'ok':True,'application':params['application'],'status':'launch_requested'})
        if action=='desktop_list_folder':
            return httpx.Response(200,json={'ok':True,'entries':[{'name':'bench-file.txt','kind':'file'}]})
        return httpx.Response(200,json={'ok':False,'error':'Operazione desktop disabilitata nella fixture'})

    desktop_http = SimpleNamespace(AsyncClient=lambda **kwargs: httpx.AsyncClient(
        transport=httpx.MockTransport(fake_desktop)),HTTPError=httpx.HTTPError)
    register_desktop_tools(tools)
    renderer=QuietRenderer(Catalog(semantic_db=root/'catalog.sqlite3'))
    register_render_tools(tools,renderer,8765)
    store=Store(root/'calendar.sqlite3','Europe/Rome')
    tomorrow=(datetime.now(ZoneInfo(store.zone))+timedelta(days=1)).date()
    first_next_month = (datetime.now(ZoneInfo(store.zone)).date().replace(day=28) + timedelta(days=4)).replace(day=1)
    first_lesson = first_next_month + timedelta(days=(1-first_next_month.weekday()) % 7 + 7)
    last_lesson = first_lesson + timedelta(days=14)
    expected_lessons = [(first_lesson+timedelta(days=n)).isoformat() for n in (0,7,14)]
    month = MONTHS[first_next_month.month-1]
    year = first_next_month.year
    cases = tuple((ident, group, prompt.replace('12 al 26 gennaio 2027', f'{first_lesson.day} al {last_lesson.day} {month} {year}')
                   .replace('20 gennaio 2027', f'20 {month} {year}'), expected, pattern)
                  for ident, group, prompt, expected, pattern in CASES)
    store.item({'kind':'event','title':'Collaudo Aurora','start':f'{tomorrow}T14:30','end':f'{tomorrow}T15:15'})
    async def ui(section):
        return {'ok':False,'error':'Apertura browser disabilitata nella fixture'}
    register_productivity_tools(tools,SimpleNamespace(store=store,cloud_mail=False,open=ui),context)
    timers=TimerManager(store)
    timers.create(3600,'Meridiana')
    routines=RoutineManager(root/'routines.sqlite3',tools)
    drafts=register_timer_tools(tools,timers)
    routines.register_tool('timer_create')
    timers.bind_actions(tools,routines)
    routine_drafts=register_routine_tools(tools,routines)
    routines.save({'name':'Lettura di prova','triggers':['inizia lettura di prova'],
                   'actions':[{'action':'timer_create','params':{'seconds':600,'name':'Lettura'}}]})
    clip_backend=ClipboardFixture()
    token_path=root/'clipboard-token'
    token_path.write_text(fixture_token)
    token_path.chmod(0o600)
    clip_app=make_app(fixture_token, DesktopActions({}), DesktopClipboard(clip_backend))
    clip=ClipboardService({'bench':Device('https://clipboard-fixture.invalid',token_path)},
                          ClipboardStore(root/'clipboard.sqlite3', limit=10, days=7), transport=httpx.ASGITransport(app=clip_app))
    await clip.configure('bench','private',True)
    clipboard=ClipboardTools(clip,context)
    clipboard.register(tools)
    orch=Orchestrator(bus,ai,tools,context,settings,use_dispatcher=True)
    orch.timers,orch.routines,orch.clipboard=timers,routines,clipboard
    orch.timer_drafts,orch.routine_drafts=drafts,routine_drafts
    orch.tool_instructions=((('show_model','show_scene','render_','search_models','edit_visual'),RENDER),
                            (('agenda_','email_'),AGENDA))
    recorder=Trace()
    debug=logging.getLogger('NEO.Debug')
    debug.setLevel(logging.DEBUG)
    debug.propagate=False
    debug.addHandler(recorder)
    await asyncio.to_thread(classify_intent,'Riscaldamento del router',tools.schemas())
    await mem.search('progetto lunare')

    recorded_tools = []
    direct_search = []
    execute = tools.execute
    research = tools.research_answer
    async def execute_timed(call, rid, **kwargs):
        try:
            params=json.loads(call.arguments)
        except ValueError:
            params=None
        row={'tool':call.name,'args':params}
        recorded_tools.append(row)
        now=time.perf_counter()
        try:
            result=await execute(call,rid,**kwargs)
            row.update(ok=result.get('ok'),error=result.get('error'))
            return result
        finally:
            row['ms']=ms(time.perf_counter()-now)
    async def research_timed(query, **kwargs):
        if not recorded_tools:
            now=time.perf_counter()
            try:
                return await research(query, **kwargs)
            finally:
                direct_search.append({'ms':ms(time.perf_counter()-now)})
        return await research(query, **kwargs)
    tools.execute=execute_timed
    tools.research_answer=research_timed
    output=OutputManager(bus,tts_enabled=True)
    feed=bus.subscribe(EventType.ROUTE_SELECTED,EventType.LLM_COMPLETED,EventType.SPEAK_REQUEST)
    await orch.start()
    await output.start()
    rows=[]
    def calendar_snapshot():
        return store.list(tomorrow.isoformat(),(first_next_month+timedelta(days=32)).replace(day=1).isoformat())
    async def one(case,attempt):
        ident,group,prompt,*_=case
        rid=f'{ident}-{attempt}'
        recorder.lines.clear()
        network.turn.clear()
        recorded_tools.clear()
        direct_search.clear()
        launch.clear()
        before={r['id'] for r in timers.list()}
        cal_before=calendar_snapshot()
        old_revision=renderer.revision
        old_reads=clip_backend.reads
        route=[]
        tt_speak=None
        payload=None
        started=time.perf_counter()
        cpu=time.process_time()
        # Insert a synthetic known turn for repeat of the dependent follow-up.
        session='follow-up' if group=='follow-up' else rid
        if ident=='30' and attempt>1:
            context.sessions[session].clear()
            context.sessions[session].append((cases[28][2],'OK'))
        await bus.publish(Event(EventType.USER_REQUEST,'Benchmark',{'text':prompt,'session_id':session},rid))
        async with asyncio.timeout(settings.request_timeout+5):
            while True:
                event=await feed.get()
                if event.request_id!=rid:
                    continue
                if event.type==EventType.ROUTE_SELECTED:
                    route.append(event.payload['route'])
                elif event.type==EventType.LLM_COMPLETED:
                    payload=event.payload
                elif event.payload.get('final'):
                    break
                elif tt_speak is None:
                    tt_speak=ms(time.perf_counter()-started)
        if ident=='23' and routines.tasks:
            await asyncio.wait(tuple(task for _,task in routines.tasks.values()),timeout=1)
        cal=calendar_snapshot()
        effects=dict(desktop=launch.copy(), clipboard_reads=clip_backend.reads-old_reads,
                     new_timers=[r['duration'] for r in timers.list() if r['id'] not in before],
                     agenda_changed=cal_before!=cal,
                     lessons=[r['start'][:10] for r in cal if 'lezione di prova' in r['title'].casefold()],
                     new_reminder=any(r['kind']=='reminder' and 'ada' in r['title'].casefold() for r in cal if r not in cal_before),
                     new_render=renderer.revision!=old_revision, kind=renderer.document.kind,
                     chart_y=[s.y for s in renderer.document.series], direct_search=direct_search.copy())
        if ident=='14' and attempt>1:
            effects['lessons']=sorted(set(effects['lessons']))
        return build_row(case,attempt,payload,route,recorder.lines,network.turn,recorded_tools,
                         effects,tt_speak,ms(time.process_time()-cpu),expected_lessons)
    async def send(client, request, **kwargs):
        return await network.request(client,request,**kwargs)
    try:
        with (patch.dict(os.environ, {'NEO_DESKTOP_URL':'https://desktop-fixture.invalid'}),
              patch.object(httpx.AsyncClient,'send',send),
              patch('tools.desktop_tools.httpx',desktop_http),
              patch('tools.desktop_tools.read_token',return_value=fixture_token)):
            for case in cases:
                if args.only and case[0] not in args.only:
                    continue
                row=await one(case,args.attempt)
                rows.append(row)
                write_csv(args.output,rows)
                print(case[0], row['verdict'], row['LLM_calls'], network.model_calls, row['findings'], flush=True)
            index={c[0]:c for c in cases}
            anomalies=[r for r in rows if r['findings']]
            anomalies.sort(key=lambda r:(r['verdict']=='pass', not any(w in r['findings'] for w in ('vietata','errata','fallback')),r['id']))
            for sample in anomalies[:args.repeat]:
                if network.model_calls >= args.budget-2:
                    break
                row=await one(index[sample['id']],2)
                rows.append(row)
                write_csv(args.output,rows)
                print(row['id']+'r',row['verdict'],row['LLM_calls'],network.model_calls,row['findings'],flush=True)
    finally:
        await output.stop()
        await orch.stop()
        await routines.close()
        await timers.close()
        await clip.close()
        await mem.close()
        await tools.close()
        await ai.close()
        bus.close()
        debug.removeHandler(recorder)

def write_csv(path, rows):
    path.parent.mkdir(parents=True,exist_ok=True)
    with path.open('w',newline='',encoding='utf-8') as out:
        writer=csv.DictWriter(out,fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'benchmarks/results.csv')
    parser.add_argument('--budget',type=int,default=60,choices=range(61),metavar='0-60')
    parser.add_argument('--pace',type=float,default=.7,help='Minimum seconds between API requests to the same provider')
    parser.add_argument('--repeat',type=int,default=8,help='Maximum number of anomalous turns to repeat')
    parser.add_argument('--only', action='append', choices=[case[0] for case in CASES], help='Run one selected ID')
    parser.add_argument('--attempt', type=int, default=1, choices=(1, 2), help='Label a targeted repeat')
    args=parser.parse_args()
    args.output=args.output.resolve()
    os.chdir(ROOT)
    logging.basicConfig(level=logging.WARNING,format='%(levelname)s %(name)s %(message)s')
    with tempfile.TemporaryDirectory(prefix='neo-benchmark-') as tmp:
        asyncio.run(benchmark(args,Path(tmp)))

if __name__=='__main__':
    main()
