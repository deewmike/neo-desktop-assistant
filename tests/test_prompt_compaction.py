import asyncio
import json
from pathlib import Path
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

import httpx

from config.settings import Settings
from core import usage_monitor
from core.prompt_format import compact_instructions, compact_json
from core.tool_dispatcher import compact_dispatcher, resolve_dispatch
from providers.base_provider import OpenAICompatibleProvider, ProviderError, ToolCall
from providers.gemini_provider import GeminiProvider


class PromptFormatTests(unittest.TestCase):
    def test_compact_catalog_keeps_actions_and_reuses_identical_field_notes(self):
        note = 'Data ISO con offset quando l’orario è ambiguo'
        def schema(name, required):
            return {'function': {'name': name, 'description': 'Descrizione specifica.',
                    'parameters': {'properties': {'start': {'type': 'string', 'description': note},
                                                  'minutes': {'type': 'integer'}}, 'required': required}}}

        dispatcher = compact_dispatcher([schema('agenda_list', ['start']), schema('agenda_free', ['minutes'])])['function']
        self.assertEqual(dispatcher['parameters']['properties']['action']['enum'], ['agenda_list', 'agenda_free'])
        description = dispatcher['description']
        self.assertEqual(description.count(note), 1)
        self.assertIn('agenda_list(start:string (@1),minutes?:integer)', description)
        self.assertIn('agenda_free(start?:string (@1),minutes:integer)', description)

    def test_code_and_json_strings_survive_compaction(self):
        code = 'for x in data:\n    print("a  b", x)  \n\n\nprint("fine")'
        fence = f'```python\n{code}\n```'
        formatted = compact_instructions(f'Prosa   \n\n\n{fence}\nTesto   ')
        self.assertEqual(formatted, f'Prosa\n\n{fence}\nTesto')
        self.assertEqual(json.loads(compact_json({'text': code}))['text'], code)
        tool = {'function': {'name':'set_clipboard', 'description':'Scrivi testo.',
                'parameters': {'properties': {'text': {'type': 'string'}}, 'required': ['text']}}}
        schema = compact_dispatcher([tool])['function']['parameters']
        self.assertEqual(schema['properties']['action']['enum'], ['set_clipboard'])
        self.assertEqual(schema['properties']['arguments']['type'], 'object')
        for arguments in ({'text': code}, compact_json({'text': code})):
            resolved = resolve_dispatch(ToolCall('1', 'dispatch', compact_json(
                {'action': 'set_clipboard', 'arguments': arguments}
            )), {'set_clipboard'})
            self.assertEqual((resolved.name, json.loads(resolved.arguments)), ('set_clipboard', {'text': code}))

    def test_structured_dispatch_preserves_types_and_rejects_unavailable_actions(self):
        def resolve(action, arguments):
            envelope = compact_json({'action': action, 'arguments': arguments})
            return resolve_dispatch(ToolCall('1', 'dispatch', envelope), {'timer_create', 'timer_list'})

        values = {'seconds': 720, 'name': 'Pasta'}
        self.assertEqual(json.loads(resolve('timer_create', values).arguments), values)
        self.assertEqual(json.loads(resolve('timer_list', {}).arguments), {})
        for action, arguments in (('timer_create', [720]), ('desktop_open_app', {'application': 'firefox'})):
            with self.assertRaises(ProviderError):
                resolve(action, arguments)


class UsageTests(unittest.IsolatedAsyncioTestCase):
    async def test_gemini_usage_is_kept_separate_from_local_sections(self):
        memory = '\nRicordi pertinenti, forse obsoleti.\n["testo sintetico"]'
        code = 'if ready:\n    print("ciao")'
        messages = [{'role':'system','content':'Istruzioni' + memory},
                    {'role':'user','content':'Domanda vecchia'},
                    {'role':'assistant','content':code},
                    {'role':'user','content':'Domanda attuale'}]
        schemas = [{'type': 'function', 'function': {'name':'prova', 'description':'Test.',
                    'parameters': {'type':'object', 'properties': {}}}}]

        def handle(request):
            body = json.loads(request.content)
            self.assertEqual(body['contents'][1]['parts'][0]['text'], code)
            self.assertEqual(body['tools'][0]['functionDeclarations'][0]['name'], 'prova')
            return httpx.Response(200, text='data: ' + json.dumps({
                'usageMetadata': {'promptTokenCount': 77, 'candidatesTokenCount': 3},
                'candidates':[{'content':{'parts':[{'text':'Fatto.'}]}, 'finishReason':'STOP'}]
            }) + '\n\n')

        with tempfile.TemporaryDirectory() as tmp:
            report = usage_monitor.begin('test', 'test')
            usage_monitor.note_memory(memory)
            async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
                provider = GeminiProvider(Settings(gemini_api_key='fixture'), client=client)
                self.assertEqual([x.text async for x in provider.stream(messages, schemas)], ['Fatto.'])
            summary = usage_monitor.finish(report, db_path=Path(tmp) / 'usage.db')
        self.assertEqual((summary['input_tokens'], summary['output_tokens']), (77, 3))
        self.assertEqual(summary['prompt_est_local']['memory'], (len(memory.encode()) + 3) // 4)
        self.assertGreater(summary['prompt_est_local']['history'], 0)
        self.assertGreater(summary['prompt_est_local']['tools'], 0)

    def test_usage_estimates_distinguish_tool_results(self):
        messages = [
            {'role': 'user', 'content': 'Question'},
            {'role': 'assistant', 'content': 'Prior answer'},
            {'role': 'tool', 'tool_call_id': 'id', 'content': '{"result": "synthetic"}'},
        ]
        token = usage_monitor.begin('test', 'test')
        try:
            estimate = usage_monitor.prompt_estimates(messages, None)['prompt_est_local']
        finally:
            usage_monitor.summarize(token)
        self.assertEqual(estimate['history'], (len(compact_json(messages[1]).encode()) + 3) // 4)
        self.assertEqual(estimate['tool_results'], (len(compact_json(messages[2]).encode()) + 3) // 4)

    async def test_usage_writer_leaves_event_loop_available_and_drains(self):
        started = asyncio.Event()
        release = Event()
        writer = usage_monitor.UsageWriter()
        loop = asyncio.get_running_loop()
        saved = []

        def write(report, route, path):
            loop.call_soon_threadsafe(started.set)
            if release.wait(2):
                saved.append((report, route, path))

        with patch('core.usage_monitor.persist', side_effect=write):
            writer.start()
            writer.submit({'calls': []}, 'ACTION', 'fixture')
            try:
                await asyncio.wait_for(started.wait(), .5)
                self.assertEqual(saved, [])
            finally:
                release.set()
                await writer.stop()
        self.assertEqual(saved, [({'calls': []}, 'ACTION', 'fixture')])

    async def test_openai_usage_chunk_without_choices(self):
        data = [{'choices':[{'delta':{'content':'Fatto.'}, 'finish_reason':'stop'}]},
                {'choices':[], 'usage':{'prompt_tokens':21,'completion_tokens':2,'total_tokens':23}}]
        async with httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(
                200, text=''.join('data: ' + json.dumps(row) + '\n\n' for row in data) + 'data: [DONE]\n\n'))) as client:
            provider = OpenAICompatibleProvider('ollama', 'http://localhost/v1', 'fixture', client=client)
            with tempfile.TemporaryDirectory() as tmp:
                report = usage_monitor.begin('test', 'test')
                self.assertEqual([x.text async for x in provider.stream([{'role':'user','content':'Ciao'}])], ['Fatto.'])
                summary = usage_monitor.finish(report, db_path=Path(tmp) / 'usage.db')
        self.assertEqual((summary['input_tokens'], summary['output_tokens'], summary['total_tokens']), (21, 2, 23))
