"""Repeatable local routing and latency benchmark; all HTTP responses are fixtures."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

import httpx
from tokenizers import Tokenizer

from config.settings import Settings
from core import context_manager
from core.ai_manager import AIManager
from core.event_bus import EventBus
from core.events import EventType
from core.orchestrator import Orchestrator
from core.output_manager import OutputManager
from core.tool_router import PREFIXES, classify_intent
from memory.context import MemoryContext
from productivity.tools import PROMPT as AGENDA, register_productivity_tools
from providers.gemini_provider import GeminiProvider
from rendering.tools import PROMPT as RENDER, register_render_tools
from routines.conversation import register_routine_tools
from timers.tools import register_timer_tools
from tools.desktop_tools import register_desktop_tools
from tools.memory_tools import register_memory_tools
from tools.tool_manager import ToolManager


CASES = (
    ('presence', 'Ci sei?'),
    ('napoli', 'quando gioca il napoli'),
    ('napoli_variant', 'quando gioca il napoli calcio?'),
    ('sports_generic', 'Chi gioca domani?'),
    ('serie_a', 'Chi gioca domani della Serie A?'),
    ('clock', 'Che ore sono?'),
    ('calendar', 'Che impegni ho domani?'),
    ('desktop', 'Apri Firefox'),
    ('basic', 'Spiegami in parole semplici che cos’è un algoritmo.'),
    ('compound', 'Cerca sul web e poi apri Firefox'),
    ('ambiguous', 'Puoi aiutarmi con una cosa?'),
    ('transient', 'Fammi un riassunto conciso del concetto.'),
)
SEMANTIC_CASES = (
    ('Chi gioca domani della Serie A?', 'research'),
    ('Quand’è il prossimo GP di Formula 1?', 'research'),
    ('Quando è il mio prossimo impegno?', 'calendar'),
    ('Quando è il prossimo appuntamento della mia squadra di calcetto?', 'calendar'),
    ('Apri Chrome sul computer.', 'desktop'),
    ('Che ore sono adesso a New York?', 'system'),
    ('Cosa ho copiato negli appunti?', 'clipboard'),
    ('Traduci in inglese il brano che ho appena copiato nella clipboard.', 'clipboard_transform'),
    ('Qual è la capitale della Francia?', 'basic'),
    ('Ciao, come stai?', 'conversation'),
    ('Vorrei fare qualcosa.', None),
)
SPORTS_CASES = (
    ('quando gioca il napoli', 'research'),
    ('Chi gioca domani?', 'research'),
    ('Chi gioca domani della Serie A?', 'research'),
    ('A che ora gioca la prossima partita il Milan?', 'research'),
    ('Quando gioca la Roma?', 'research'),
    ('Quando gioca la Fiorentina?', 'research'),
    ('Dove si gioca la finale di Champions?', 'research'),
    ('Quand’è il prossimo GP di Formula 1?', 'research'),
    ('Quando gioca Luca?', None),
    ('Quando gioca il nonno?', None),
    ('Quando gioco a calcetto con Luca?', None),
    ('Quando è il mio prossimo impegno?', 'calendar'),
    ('Chi ha fondato il Napoli?', 'basic'),
    ('A che ora è la lezione di domani?', 'calendar'),
)


class FixtureMemory:
    s = SimpleNamespace(enabled=True, cloud_context=True)

    async def context(self, *args):
        return [{'content': 'Fixture: preferisco risposte brevi.', 'category': 'preference'}]

    def after_turn(self, *args):
        pass


def rss_kib():
    return next(int(line.split()[1]) for line in Path('/proc/self/status').read_text().splitlines()
                if line.startswith('VmRSS:'))


def sse(part):
    frame = {'candidates': [{'content': {'parts': [part]}, 'finishReason': 'STOP'}]}
    return httpx.Response(200, text='data: ' + json.dumps(frame) + '\n\n')


async def run_case(case, question, tokenizer):
    requests, searches = [], []
    settings = Settings(gemini_api_key='fixture', tavily_api_key='fixture', ollama_enabled=False,
                        first_event_timeout=.5, request_timeout=1.6)
    now = time.perf_counter

    async def gemini(request):
        body = json.loads(request.content)
        requests.append((len(request.content), len(tokenizer.encode(
            request.content.decode(), add_special_tokens=False).ids)))
        attempt = len(requests)
        tools = body.get('tools', [])
        names = {declaration['name'] for item in tools for declaration in item['functionDeclarations']}
        if case in {'napoli', 'napoli_variant', 'serie_a'} and tools:
            if attempt == 1 and 'dispatch' in names:
                return sse({'functionCall': {'name': 'dispatch', 'id': 'bad', 'args': {
                    'action': 'search_web', 'arguments': '{"query":'}}})
            await asyncio.sleep(.8)
        if case in {'presence', 'sports_generic', 'calendar'} and attempt == 1 and tools:
            name = 'get_current_time' if case == 'presence' else 'agenda_list'
            args = {'timezone': 'Europe/Rome'} if name == 'get_current_time' else {
                'start': '2026-03-16', 'end': '2026-03-17'}
            if 'dispatch' in names:
                return sse({'functionCall': {'name': 'dispatch', 'id': 'fixture',
                                            'args': {'action': name, 'arguments': args}}})
            if name in names:
                return sse({'functionCall': {'name': name, 'id': 'fixture', 'args': args}})
        if case == 'transient' and attempt == 1:
            return httpx.Response(503, headers={'Retry-After': '0'})
        return sse({'text': 'Risposta del provider simulato.'})

    def tavily(request):
        searches.append(request.url.host)
        return httpx.Response(200, json={'answer': 'Orario dalla fonte fittizia.', 'results': []})

    bus = EventBus()
    provider = GeminiProvider(settings, client=httpx.AsyncClient(transport=httpx.MockTransport(gemini)))
    ai = AIManager(settings, primary=provider, specialist=provider, visual=provider)
    tools = ToolManager(settings, bus, ai)
    await tools.http.aclose()
    tools.http = httpx.AsyncClient(transport=httpx.MockTransport(tavily))
    memory = FixtureMemory()
    context = MemoryContext(10, memory)
    context.sessions['bench'].append(('Domanda precedente fittizia', 'Risposta precedente fittizia'))
    store = SimpleNamespace(zone='Europe/Rome', list=lambda *args: [])
    productivity = SimpleNamespace(store=store, cloud_mail=True)
    register_desktop_tools(tools)
    register_render_tools(tools, None, 8765)
    register_productivity_tools(tools, productivity, context)
    register_timer_tools(tools, None)
    register_routine_tools(tools, None)
    register_memory_tools(tools, memory)
    orch = Orchestrator(bus, ai, tools, context, settings, use_dispatcher=True)
    original_prompt = context_manager.SYSTEM_PROMPT
    if hasattr(orch, 'tool_instructions'):
        orch.tool_instructions = (
            (('show_model', 'show_scene', 'render_', 'search_models', 'edit_visual'), RENDER),
            (('agenda_', 'email_'), AGENDA),
        )
    else:
        context_manager.SYSTEM_PROMPT += '\n' + RENDER + '\n' + AGENDA
    output = OutputManager(bus, tts_enabled=True)
    events = bus.subscribe(EventType.SPEAK_REQUEST, EventType.LLM_COMPLETED, EventType.TOOL_REQUEST)
    await orch.start()
    await output.start()
    started, cpu_started = now(), time.process_time()
    completion = None
    used = []
    first_buffer_ms = None
    try:
        # Publish directly to the orchestrator task but drive the normal event loop and output manager.
        task = asyncio.create_task(orch._run(case, 'bench', question))
        async with asyncio.timeout(3):
            while True:
                event = await events.get()
                if event.type == EventType.LLM_COMPLETED:
                    completion = event.payload
                elif event.type == EventType.TOOL_REQUEST:
                    used.append(event.payload['name'])
                elif event.payload.get('final'):
                    break
                elif first_buffer_ms is None:
                    # Only the handoff is representative. The fake buffer has no synthesis engine.
                    await asyncio.sleep(.002)
                    first_buffer_ms = round((now() - started) * 1000, 2)
        await task
        if completion is None:
            raise RuntimeError('Missing completion event')
        usage = completion['usage']
        return {
            'provider': completion['provider'], 'status': completion['status'], 'tools': used,
            'gemini_posts': len(requests), 'tavily_posts': len(searches),
            'input_bytes': sum(row[0] for row in requests), 'input_e5_proxy': sum(row[1] for row in requests),
            'output_e5_proxy': len(tokenizer.encode(completion['text'], add_special_tokens=False).ids),
            'input_estimate_sections': usage.get('prompt_est_local', {}),
            'ttft_ms': round(completion['ttft'] * 1000, 2) if completion['ttft'] is not None else None,
            'first_buffer_sim_ms': first_buffer_ms, 'elapsed_ms': round(completion['elapsed'] * 1000, 2),
            'cpu_ms': round((time.process_time() - cpu_started) * 1000, 2),
        }
    finally:
        context_manager.SYSTEM_PROMPT = original_prompt
        await output.stop()
        await orch.stop()
        await tools.close()
        await ai.close()


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--models', type=Path, default=Path('models/embeddings'))
    args = parser.parse_args()
    models = args.models.resolve()
    tokenizer = Tokenizer.from_file(str(models / 'e5-small/tokenizer.json'))
    tokenizer.no_truncation()
    catalog = [{'function': {'name': prefixes[0]}} for prefixes in PREFIXES.values()
               if prefixes != PREFIXES.get('finance')]
    with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {
            'NEO_TOOL_ROUTER_MODEL_DIR': str(models / 'e5-base'), 'NEO_TOOL_ROUTER_THREADS': '2',
            'NEO_TOOL_ROUTER_THRESHOLD': '.68', 'NEO_TOOL_ROUTER_TOLERANCE': '.03',
            'NEO_INTENT_ROUTER_TOLERANCE': '.025', 'NEO_USAGE_DB': str(Path(temp) / 'usage.db'),
    }):
        before_rss = rss_kib()
        started = time.perf_counter()
        classify_intent('Riscaldamento iniziale', catalog)
        warmup = round((time.perf_counter() - started) * 1000, 2)
        semantic = {}
        for question, expected in SEMANTIC_CASES:
            result = classify_intent(question, catalog, include_clipboard=expected in {'clipboard', 'clipboard_transform'})
            semantic[question] = {'expected': expected, 'result': result}
        sports_catalog = [schema for schema in catalog if schema['function']['name'] != PREFIXES['clipboard'][0]]
        sports = {question: {'expected': expected, 'result': classify_intent(question, sports_catalog)}
                  for question, expected in SPORTS_CASES}
        results = {label: await run_case(label, question, tokenizer) for label, question in CASES}
    print(json.dumps({'fixtures': True, 'encoder_warmup_ms': warmup, 'rss_before_kib': before_rss,
                      'rss_after_kib': rss_kib(), 'semantic': semantic, 'sports': sports, 'turns': results},
                     indent=2, ensure_ascii=False))


if __name__ == '__main__':
    asyncio.run(main())
