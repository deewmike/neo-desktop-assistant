import asyncio
import multiprocessing as mp
from queue import Empty
import unittest
from core.events import Event, EventType
from core.event_bus import EventBus
from core.output_manager import OutputManager
from audio.text_normalizer import normalize_for_speech
from config.tts_settings import TTSSettings
from workers.tts_worker import tts_worker


class FakePiper:
    def __init__(self, settings):
        pass

    def speak(self, text, cancelled, first_audio):
        if text == 'errore':
            raise RuntimeError('simulato')
        if not cancelled():
            first_audio(0.01)
            return True
        return False


class OutputTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.bus = EventBus()
        self.queue = self.bus.subscribe(EventType.SPEAK_REQUEST)
        self.output = OutputManager(self.bus, tts_enabled=True)
        await self.output.start()
        self.addAsyncCleanup(self.output.stop)

    async def emit(self, kind, **payload):
        await self.bus.publish(Event(kind, 'test', payload, 'r'))

    async def take(self):
        return (await asyncio.wait_for(self.queue.get(), 2)).payload

    async def test_stream_before_completion(self):
        await self.emit(EventType.LLM_TOKEN, text='**Ciao.** Come ')
        # The punctuation splitter may wait until more text or completion.
        await self.emit(EventType.LLM_TOKEN, text='stai? ')
        self.assertIn('Ciao.', (await self.take())['text'])
        await self.emit(EventType.LLM_COMPLETED, status='ok')
        self.assertTrue((await self.take())['final'])

    async def test_residual_and_marker(self):
        await self.emit(EventType.LLM_TOKEN, text='Ciao')
        await self.emit(EventType.LLM_COMPLETED, status='ok')
        self.assertEqual((await self.take())['text'], 'Ciao')
        self.assertEqual(await self.take(), {'final':True,'status':'ok'})

    async def test_research_reads_answer_only_and_completes(self):
        await self.emit(EventType.LLM_TOKEN, text='Risposta.\n- Fonte: https://example.com', speech_text='Risposta.')
        await self.emit(EventType.LLM_COMPLETED, status='ok')
        self.assertEqual((await self.take())['text'], 'Risposta.')
        self.assertEqual(await self.take(), {'final':True,'status':'ok'})

    async def test_cancel(self):
        await self.emit(EventType.LLM_TOKEN, text='Parziale')
        await self.emit(EventType.INTERRUPT)
        await self.emit(EventType.LLM_COMPLETED, status='cancelled')
        self.assertEqual(await self.take(), {'final':True,'status':'cancelled'})

    async def test_code(self):
        await self.emit(EventType.LLM_TOKEN, text='```python\nprint(1); ')
        await self.emit(EventType.LLM_TOKEN, text='print(2)\n``` ')
        await self.emit(EventType.LLM_COMPLETED, status='ok')
        self.assertNotIn('print', (await self.take())['text'])
        self.assertTrue((await self.take())['final'])


class WorkerTests(unittest.TestCase):
    def test_worker_ipc_turns(self):
        ctx = mp.get_context('spawn')
        stop, cancel = ctx.Event(), ctx.Event()
        control, outgoing = ctx.Queue(), ctx.Queue()
        worker = ctx.Process(target=tts_worker, args=(stop,control,outgoing,cancel,TTSSettings(),FakePiper))
        worker.start()
        try:
            self.assertEqual(outgoing.get(timeout=5).type, EventType.WORKER_READY)
            def send(rid, **payload):
                control.put(Event(EventType.SPEAK_REQUEST,'test',payload,rid))
            send('one', text='Ciao')
            send('one', text='Come va?')
            send('one', final=True,status='ok')
            for phase in (EventType.SPEAK_STARTED, EventType.SPEAK_ENDED) * 2:
                activity = outgoing.get(timeout=5)
                self.assertEqual((activity.type, activity.request_id, activity.payload), (phase, 'one', {}))
            event=outgoing.get(timeout=5)
            self.assertEqual(event.type,EventType.SPEAK_COMPLETED)
            self.assertEqual(event.request_id,'one')
            self.assertEqual(event.payload['status'],'ok')
            self.assertIn('first_audio_seconds',event.payload)
            cancel.set()
            send('two', text='Non parlare')
            send('two', final=True,status='ok')
            event=outgoing.get(timeout=5)
            self.assertEqual(event.payload['status'],'cancelled')
            self.assertNotIn('first_audio_seconds',event.payload)
            cancel.clear()
            send('three', text='errore')
            send('three', final=True,status='ok')
            self.assertEqual(outgoing.get(timeout=5).type,EventType.ERROR)
            self.assertEqual(outgoing.get(timeout=5).payload['status'],'error')
            send('four', text='Riprendo')
            send('four', final=True,status='ok')
            self.assertEqual(outgoing.get(timeout=5).type, EventType.SPEAK_STARTED)
            self.assertEqual(outgoing.get(timeout=5).type, EventType.SPEAK_ENDED)
            self.assertEqual(outgoing.get(timeout=5).payload['status'],'ok')
        finally:
            stop.set()
            worker.join(5)
            if worker.is_alive():
                worker.terminate(); worker.join(2)
            for queue in (control,outgoing):
                queue.close(); queue.join_thread()
        self.assertEqual(worker.exitcode,0)

    def test_normalize(self):
        self.assertEqual(normalize_for_speech('**Ciao** [mondo](https://example.com)'), 'Ciao mondo')


if __name__ == '__main__':
    unittest.main()
