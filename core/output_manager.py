import asyncio
import re
from textwrap import wrap
from core.events import Event, EventType
from audio.text_normalizer import normalize_for_speech


class OutputManager:
    """Stream complete phrases to TTS, then send a per-turn end marker."""
    def __init__(self, bus, *, tts_enabled=False):
        self.bus, self.tts_enabled = bus, tts_enabled
        self.buffers = {}
        self.task = None

    async def start(self):
        if self.task is None and self.tts_enabled:
            self.queue = self.bus.subscribe(EventType.LLM_TOKEN, EventType.LLM_COMPLETED, EventType.INTERRUPT)
            self.task = asyncio.create_task(self._run())

    async def _speak(self, rid, text):
        text = normalize_for_speech(text)
        if text:
            await self.bus.publish(Event(EventType.SPEAK_REQUEST, 'OutputManager', {'text':text}, rid))

    async def _run(self):
        cancelled = set()
        while True:
            event = await self.queue.get()
            rid = event.request_id
            if event.type == EventType.INTERRUPT:
                # CLI can interrupt playback after generation has already finished.
                if rid in self.buffers:
                    self.buffers.pop(rid, None)
                    cancelled.add(rid)
            elif event.type == EventType.LLM_TOKEN and rid not in cancelled:
                speech = event.payload.get('speech_text', event.payload.get('text', ''))
                if event.payload.get('speech_verbatim'):
                    await self._speak(rid, self.buffers.pop(rid, ''))
                    # Clipboard text is read as-is, so code and URLs stay in
                    # the utterance. Keep chunks bounded for local synthesis.
                    for part in wrap(' '.join(speech.split()), width=240):
                        await self.bus.publish(Event(EventType.SPEAK_REQUEST, 'OutputManager', {'text': part}, rid))
                    self.buffers[rid] = ''
                    continue
                text = self.buffers.get(rid, '') + speech
                while True:
                    match = re.search(r'[.!?;](?:\s|\n)', text)
                    cut = match.end() if match else (text.rfind(' ',0,240)+1 if len(text)>240 else 0)
                    # Do not split fenced code blocks into spoken fragments.
                    if cut and text[:cut].count('```') % 2:
                        end = text.find('```', text.find('```')+3)
                        cut = end+3 if end>=0 else 0
                    if not cut:
                        break
                    await self._speak(rid, text[:cut])
                    text = text[cut:]
                self.buffers[rid] = text
            elif event.type == EventType.LLM_COMPLETED:
                rest = self.buffers.pop(rid, '')
                status = event.payload.get('status', 'error')
                if rid in cancelled:
                    status = 'cancelled'
                if status == 'ok':
                    await self._speak(rid, rest)
                await self.bus.publish(Event(EventType.SPEAK_REQUEST, 'OutputManager', {'final':True,'status':status}, rid))
                cancelled.discard(rid)

    async def stop(self):
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
            self.bus.unsubscribe(self.queue)
            self.task = None
        self.buffers.clear()
