"""Project assistant events into a small, read-only stream for the Home."""

import asyncio
import json

from core.events import EventType


AUDIO_WORKERS = frozenset({'STT', 'TTS'})
MAX_HOME_CLIENTS = 16
KEEPALIVE_SECONDS = 20
ERROR_SECONDS = 1.25

WATCHED_EVENTS = (
    EventType.WORKER_READY, EventType.WORKER_STOPPED,
    EventType.WAKE_WORD, EventType.SPEECH_STARTED, EventType.SPEECH_ENDED,
    EventType.USER_REQUEST, EventType.LLM_COMPLETED,
    EventType.TOOL_STARTED, EventType.TOOL_FINISHED,
    EventType.SPEAK_STARTED, EventType.SPEAK_ENDED, EventType.SPEAK_COMPLETED,
    EventType.ERROR,
)


def _sse_state(state):
    return f'data: {json.dumps({"state": state}, separators=(",", ":"))}\n\n'


class HomeState:
    """Track only UI-relevant phases and never forward an Event's contents."""

    def __init__(self, bus):
        self._bus = bus
        self._subscription = None
        self._listener = None
        self._clients = set()
        self._ready = set()
        self._requests = set()
        self._tools = set()
        self._speaking = set()
        self._mic_request = None
        self._mic_phase = None
        self._error_expiry = None
        self.status = 'offline'

    @property
    def client_count(self):
        return len(self._clients)

    async def start(self):
        if self._listener is None:
            self._subscription = self._bus.subscribe(*WATCHED_EVENTS)
            self._listener = asyncio.create_task(self._listen())

    async def stop(self):
        if self._listener is None:
            return

        self._bus.unsubscribe(self._subscription)
        self._listener.cancel()
        await asyncio.gather(self._listener, return_exceptions=True)
        self._subscription = self._listener = None
        if self._error_expiry is not None:
            self._error_expiry.cancel()
            self._error_expiry = None

        self._ready.clear()
        self._requests.clear()
        self._tools.clear()
        self._speaking.clear()
        self._clear_mic()
        self.status = 'offline'
        for queue in self._clients:
            while not queue.empty():
                queue.get_nowait()
            queue.put_nowait(('offline', True))
        self._clients.clear()

    async def stream(self):
        if self._listener is None:
            yield _sse_state('offline')
            return
        if self.client_count >= MAX_HOME_CLIENTS:
            return

        # A small buffer preserves brief transitions for fast readers and
        # bounds backlog for browsers that are suspended or disconnected.
        queue = asyncio.Queue(maxsize=8)
        self._clients.add(queue)
        try:
            last = self.status
            yield _sse_state(last)
            while True:
                try:
                    state, closed = await asyncio.wait_for(queue.get(), KEEPALIVE_SECONDS)
                except TimeoutError:
                    yield ': keepalive\n\n'
                    continue
                if state != last:
                    last = state
                    yield _sse_state(state)
                if closed:
                    return
        finally:
            self._clients.discard(queue)

    async def _listen(self):
        while True:
            event = await self._subscription.get()
            self._apply(event)
            self._publish()

    def _apply(self, event):
        kind, source, rid = event.type, event.source, event.request_id
        if kind == EventType.WORKER_READY and source in AUDIO_WORKERS:
            self._ready.add(source)
        elif kind == EventType.WORKER_STOPPED:
            self._ready.discard(source)
            if source == 'STT':
                self._clear_mic()
            elif source == 'TTS':
                self._speaking.clear()
        elif kind in (EventType.WAKE_WORD, EventType.SPEECH_STARTED) and source == 'STT' and rid:
            self._mic_request, self._mic_phase = rid, 'listening'
        elif kind == EventType.SPEECH_ENDED and source == 'STT' and rid == self._mic_request:
            if event.payload.get('status') == 'transcribing' and rid:
                self._mic_phase = 'processing'
            else:
                self._clear_mic()
        elif kind == EventType.USER_REQUEST and rid:
            self._requests.add(rid)
            if rid == self._mic_request:
                self._clear_mic()
        elif kind == EventType.LLM_COMPLETED:
            self._requests.discard(rid)
            if event.payload.get('status') == 'error':
                self._show_error()
        elif kind in (EventType.TOOL_STARTED, EventType.TOOL_FINISHED):
            self._track_tool(event, rid)
        elif kind == EventType.SPEAK_STARTED and source == 'TTS':
            self._speaking.add(rid)
        elif kind in (EventType.SPEAK_ENDED, EventType.SPEAK_COMPLETED) and source == 'TTS':
            self._speaking.discard(rid)
        elif kind == EventType.ERROR and source in {'STT', 'TTS', 'Orchestrator'}:
            if source == 'STT' and rid == self._mic_request:
                self._clear_mic()
            self._show_error()

    def _track_tool(self, event, rid):
        tool_id = event.payload.get('tool_call_id')
        if not isinstance(tool_id, str) or not tool_id:
            return
        key = (rid, tool_id)
        if event.type == EventType.TOOL_STARTED:
            self._tools.add(key)
        else:
            self._tools.discard(key)

    def _clear_mic(self):
        self._mic_request = self._mic_phase = None

    def _show_error(self):
        if self._error_expiry is None:
            self._error_expiry = asyncio.get_running_loop().call_later(ERROR_SECONDS, self._clear_error)

    def _clear_error(self):
        self._error_expiry = None
        self._publish()

    def _current_state(self):
        if self._error_expiry is not None:
            return 'error'
        if self._speaking:
            return 'speaking'
        if self._tools:
            return 'executing'
        if self._requests:
            return 'processing'
        if self._mic_phase is not None:
            return self._mic_phase
        return 'standby' if self._ready == AUDIO_WORKERS else 'offline'

    def _publish(self):
        state = self._current_state()
        if state == self.status:
            return
        self.status = state
        for queue in self._clients:
            if queue.full():
                queue.get_nowait()
            queue.put_nowait((state, False))
