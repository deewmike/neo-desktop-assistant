import asyncio
import json
import unittest
from unittest.mock import patch

from config.settings import Settings
from core.event_bus import EventBus
from core.events import Event, EventType
from core.router import Route
from productivity.home_state import HomeState
from providers.base_provider import ToolCall
from tools.tool_manager import Tool, ToolManager


class HomeStateTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bus = EventBus()
        self.home = HomeState(self.bus)
        await self.home.start()
        self.addAsyncCleanup(self.home.stop)
        self.stream = self.home.stream()
        self.addAsyncCleanup(self.stream.aclose)
        await self.expect('offline')

    async def send(self, kind, source, rid=None, **payload):
        await self.bus.publish(Event(kind, source, payload, rid))

    async def expect(self, state, stream=None):
        frame = await asyncio.wait_for(anext(stream or self.stream), .5)
        self.assertTrue(frame.startswith('data: '))
        self.assertEqual(json.loads(frame.removeprefix('data: ')), {'state': state})

    async def ready(self):
        await self.send(EventType.WORKER_READY, 'STT')
        await self.send(EventType.WORKER_READY, 'TTS')
        await self.expect('standby')

    async def test_real_voice_tool_and_speech_phases(self):
        await self.ready()
        await self.send(EventType.WAKE_WORD, 'STT', 'private-id')
        await self.expect('listening')
        await self.send(EventType.SPEECH_STARTED, 'STT', 'private-id')
        await self.send(EventType.SPEECH_ENDED, 'STT', 'private-id', status='transcribing')
        await self.expect('processing')
        await self.send(EventType.USER_REQUEST, 'STT', 'private-id', text='private transcript')
        await self.send(EventType.TOOL_REQUEST, 'Orchestrator', 'private-id', name='not yet invoked')
        await asyncio.sleep(0)
        self.assertEqual(self.home.status, 'processing')

        # Rapid completions should remain visible to subscribers with room in their queue.
        await self.send(EventType.TOOL_STARTED, 'ToolManager', 'private-id', tool_call_id='private-call')
        await self.send(EventType.TOOL_FINISHED, 'ToolManager', 'private-id', tool_call_id='private-call')
        await self.expect('executing')
        await self.expect('processing')
        await self.send(EventType.SPEAK_REQUEST, 'OutputManager', 'private-id', text='queued audio')
        await asyncio.sleep(0)
        self.assertEqual(self.home.status, 'processing')
        await self.send(EventType.SPEAK_STARTED, 'TTS', 'private-id')
        await self.expect('speaking')
        await self.send(EventType.LLM_COMPLETED, 'Orchestrator', 'private-id', status='ok', text='private reply')
        await self.send(EventType.SPEAK_ENDED, 'TTS', 'private-id')
        await self.expect('standby')
        await self.send(EventType.SPEAK_COMPLETED, 'TTS', 'private-id', status='ok')

    async def test_cancellation_and_error_recover_from_actual_events(self):
        await self.ready()
        await self.send(EventType.SPEECH_STARTED, 'STT', 'capture')
        await self.expect('listening')
        await self.send(EventType.SPEECH_ENDED, 'STT', 'capture', status='cancelled')
        await self.expect('standby')
        await self.send(EventType.USER_REQUEST, 'CLI', 'turn')
        await self.expect('processing')
        with patch('productivity.home_state.ERROR_SECONDS', .01):
            await self.send(EventType.ERROR, 'Orchestrator', 'turn', error='payload remains private')
            await self.send(EventType.LLM_COMPLETED, 'Orchestrator', 'turn', status='error')
            await self.expect('error')
            await self.expect('standby')
        await self.send(EventType.WORKER_STOPPED, 'TTS')
        await self.expect('offline')

    async def test_overlapping_tools_remain_executing_until_the_last_finishes(self):
        await self.ready()
        await self.send(EventType.TOOL_STARTED, 'ToolManager', 'timer', tool_call_id='same')
        await self.send(EventType.TOOL_STARTED, 'ToolManager', 'routine', tool_call_id='same')
        await self.expect('executing')
        await self.send(EventType.TOOL_FINISHED, 'ToolManager', 'timer', tool_call_id='same')
        await asyncio.sleep(0)
        self.assertEqual(self.home.status, 'executing')
        await self.send(EventType.TOOL_FINISHED, 'ToolManager', 'routine', tool_call_id='same')
        await self.expect('standby')

    async def test_validated_tool_invocation_is_tracked_until_cancellation(self):
        await self.ready()
        registry = ToolManager(Settings(), self.bus, None)
        self.addAsyncCleanup(registry.close)
        finished = asyncio.Event()

        async def handler(arguments, context):
            await finished.wait()

        registry.register(Tool('sample', Route.ACTION, 'Sample', {}, [], handler))
        call = ToolCall('sample-call', 'sample', '{}')
        request = asyncio.create_task(registry.execute(call, 'sample-request'))
        try:
            await self.expect('executing')
        finally:
            request.cancel()
            await asyncio.gather(request, return_exceptions=True)
        await self.expect('standby')

    async def test_notification_audio_uses_playback_events(self):
        await self.ready()
        await self.send(EventType.SPEAK_REQUEST, 'Productivity', 'reminder', text='private reminder')
        await asyncio.sleep(0)
        self.assertEqual(self.home.status, 'standby')
        await self.send(EventType.SPEAK_STARTED, 'TTS', 'reminder')
        await self.expect('speaking')
        await self.send(EventType.SPEAK_ENDED, 'TTS', 'reminder')
        await self.expect('standby')

    async def test_disconnect_releases_waiting_client(self):
        reader = asyncio.create_task(anext(self.stream))
        await asyncio.sleep(0)
        reader.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await reader
        self.assertEqual(self.home.client_count, 0)
        self.assertEqual(self.home.status, 'offline')

    async def test_keepalive_client_limit_and_offline_cleanup(self):
        await self.ready()
        with patch('productivity.home_state.KEEPALIVE_SECONDS', .01):
            self.assertEqual(await anext(self.stream), ': keepalive\n\n')
        with patch('productivity.home_state.MAX_HOME_CLIENTS', 2):
            other = self.home.stream()
            await self.expect('standby', other)
            with self.assertRaises(StopAsyncIteration):
                await anext(self.home.stream())
            await other.aclose()
            self.assertEqual(self.home.client_count, 1)
        await self.home.stop()
        await self.expect('offline')
        with self.assertRaises(StopAsyncIteration):
            await anext(self.stream)
        self.assertEqual(self.home.client_count, 0)
