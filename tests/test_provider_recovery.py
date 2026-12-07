"""Provider recovery with isolated transports and a clock-bounded stream."""
import asyncio
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import httpx

from config.settings import Settings
from core.ai_manager import AIManager
from core.context_manager import ContextManager
from core.event_bus import EventBus
from core.events import EventType
from core.ipc_bridge import IPCBridge
from core.orchestrator import Orchestrator
from core.router import Route
from core.supervisor import ProcessConfig, ProcessSupervisor
from providers.base_provider import ProviderError, TextDelta
from providers.gemini_provider import GeminiProvider
from providers.ollama_provider import OllamaProvider
from tools.tool_manager import Tool, ToolManager


MESSAGE = [{'role': 'user', 'content': 'Fixture'}]


def gemini_reply(part):
    chunk = {'candidates': [{'content': {'parts': [part]}, 'finishReason': 'STOP'}]}
    return httpx.Response(200, text='data: ' + json.dumps(chunk) + '\n\n')


class ProviderRecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def test_rate_limit_remains_the_cause_when_retry_times_out(self):
        attempts = 0

        async def handle(request):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                return httpx.Response(429)
            await asyncio.sleep(.8)
            return gemini_reply({'text': 'Late'})

        _, ai = self.manager(handle, first=.4, full=1)
        with patch('core.ai_manager.random.uniform', return_value=0):
            with self.assertRaisesRegex(ProviderError, 'gemini: HTTP 429'):
                _ = [event async for event in ai.stream(MESSAGE, [])]
        self.assertEqual(attempts, 2)

    def manager(self, handle, *, ollama=None, first=.8, full=1.5):
        settings = Settings(gemini_api_key='fixture', ollama_enabled=False,
                            first_event_timeout=first, request_timeout=full)
        client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
        primary = GeminiProvider(settings, client=client)
        ai = AIManager(settings, primary=primary, fallback=ollama, specialist=primary, visual=primary)
        self.addAsyncCleanup(ai.close)
        return settings, ai

    async def test_gemini_503_and_connect_failure_retry_before_output(self):
        requests = []
        def handle(request):
            requests.append(request)
            if len(requests) == 1:
                return httpx.Response(503, headers={'Retry-After': '0'})
            if len(requests) == 2:
                raise httpx.ConnectTimeout('fixture', request=request)
            return gemini_reply({'text': 'Ok'})
        _, ai = self.manager(handle)
        with patch('core.ai_manager.random.uniform', return_value=0):
            self.assertEqual([x async for x in ai.stream(MESSAGE, [])], [('gemini', TextDelta('Ok'))])
        self.assertEqual(len(requests), 3)

    async def test_429_outside_budget_falls_back_to_real_ollama_adapter(self):
        requests = []
        fallback = OllamaProvider(Settings(ollama_model='qwen3:4b'))
        await fallback.client.aclose()
        def local(request):
            requests.append(request.url.host)
            self.assertEqual(json.loads(request.content)['response_format']['type'], 'json_schema')
            chunk = {'choices': [{'delta': {'content': '{"answer":"Local"}'}, 'finish_reason': 'stop'}]}
            return httpx.Response(200, text='data: ' + json.dumps(chunk) + '\n\ndata: [DONE]\n\n')
        fallback.client = httpx.AsyncClient(transport=httpx.MockTransport(local))
        def rate_limit(request):
            requests.append(request.url.host)
            return httpx.Response(429, headers={'Retry-After': '30'})
        _, ai = self.manager(rate_limit, ollama=fallback)
        self.assertEqual([x async for x in ai.stream(MESSAGE, [])], [('ollama', TextDelta('Local'))])
        self.assertEqual(requests, ['generativelanguage.googleapis.com', '127.0.0.1'])

    async def test_private_primary_path_attempts_once(self):
        calls = []
        def unavailable(request):
            calls.append(request)
            return httpx.Response(503)
        _, ai = self.manager(unavailable)
        with self.assertRaisesRegex(ProviderError, '503'):
            _ = [x async for x in ai.stream_primary(MESSAGE)]
        self.assertEqual(len(calls), 1)

    async def test_first_event_timeout_uses_the_remaining_budget_for_fallback(self):
        class Local:
            name = 'ollama'
            async def stream(self, messages, tools):
                yield TextDelta('Fallback')
            async def close(self):
                pass
        async def late(request):
            await asyncio.sleep(.2)
            return gemini_reply({'text': 'Late'})
        _, ai = self.manager(late, ollama=Local(), first=.04, full=.15)
        self.assertEqual([x async for x in ai.stream(MESSAGE, [])], [('ollama', TextDelta('Fallback'))])

    async def test_timeout_after_visible_delta_never_replays(self):
        class Partial(httpx.AsyncByteStream):
            async def __aiter__(self):
                yield b'data: {"candidates":[{"content":{"parts":[{"text":"Partial"}]}}]}\n\n'
                await asyncio.sleep(.2)
        class Local:
            name = 'ollama'
            async def stream(self, messages, tools):
                raise AssertionError('The partial stream cannot fall back')
                yield
            async def close(self):
                pass
        _, ai = self.manager(lambda request: httpx.Response(200, stream=Partial()),
                             ollama=Local(), first=.04, full=.09)
        received = []
        with self.assertRaisesRegex(ProviderError, 'durante lo streaming'):
            async for event in ai.stream(MESSAGE, []):
                received.append(event)
        self.assertEqual(received, [('gemini', TextDelta('Partial'))])

    async def test_retry_after_tool_result_does_not_repeat_the_action(self):
        requests = []
        def handle(request):
            requests.append(json.loads(request.content))
            if len(requests) == 1:
                return gemini_reply({'functionCall': {'id': 'tool', 'name': 'demo_action', 'args': {}}})
            if len(requests) == 2:
                return httpx.Response(503)
            return gemini_reply({'text': 'Done'})
        settings, ai = self.manager(handle)
        bus = EventBus()
        tools = ToolManager(settings, bus, ai)
        self.addAsyncCleanup(tools.close)
        calls = []
        async def action(_args, _ctx):
            calls.append('action')
            return {'ok': True}
        tools.register(Tool('demo_action', Route.ACTION, 'Fixture only', {}, [], action))
        orch = Orchestrator(bus, ai, tools, ContextManager(), settings)
        output = bus.subscribe(EventType.LLM_COMPLETED)
        with tempfile.TemporaryDirectory() as temp, patch.dict(os.environ, {'NEO_USAGE_DB': str(Path(temp) / 'usage.db')}), patch(
                'core.orchestrator.classify_intent', return_value=None), patch('core.ai_manager.random.uniform', return_value=0):
            await orch._run('one', 'fixture', 'Esegui il passaggio richiesto')
        self.assertEqual(calls, ['action'])
        self.assertEqual(len(requests), 3)
        self.assertTrue('functionResponse' in requests[-1]['contents'][-1]['parts'][0])
        self.assertEqual(output.get_nowait().payload['text'], 'Done')


class IPCFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_closed_receiver_signals_failure_and_stops(self):
        class Closed:
            def get(self, *args):
                raise EOFError
        bus = EventBus()
        bridge = IPCBridge(bus, Closed())
        errors = bus.subscribe(EventType.ERROR)
        await bridge.start()
        self.addAsyncCleanup(bridge.stop)
        event = await asyncio.wait_for(errors.get(), 1)
        self.assertEqual((event.source, event.payload), ('IPCBridge', {'stage': 'ricezione'}))
        self.assertFalse(bridge.running)


class SupervisorFailureTests(unittest.IsolatedAsyncioTestCase):
    async def test_unrecoverable_worker_exit_is_reaped_and_logged_once(self):
        class Exited:
            exitcode = 1
            joins = 0

            def is_alive(self):
                return False

            def join(self):
                self.joins += 1

        supervisor = ProcessSupervisor()
        supervisor.register(ProcessConfig('VISION', lambda: None, auto_restart=False))
        process = Exited()
        supervisor.processes['VISION'] = process
        supervisor.running = True
        iterations = 0

        async def advance(_seconds):
            nonlocal iterations
            iterations += 1
            if iterations == 3:
                supervisor.running = False

        with self.assertLogs('Supervisor', level='WARNING') as logs, patch('core.supervisor.asyncio.sleep', advance):
            await supervisor.monitor()
        self.assertEqual(process.joins, 1)
        self.assertEqual(len(logs.output), 1)
