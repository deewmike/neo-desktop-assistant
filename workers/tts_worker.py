import time
from queue import Empty
from core.events import Event, EventType
from audio.tts import PiperTTS


def tts_worker(stop_event, control, outgoing, cancel_audio, settings, engine_factory=PiperTTS):
    """One CLI turn at a time; ordered phrases followed by an end marker."""
    def emit(kind, payload=None, rid=None):
        outgoing.put(Event(kind, 'TTS', payload or {}, rid))

    def cancelled():
        return stop_event.is_set() or cancel_audio.is_set()

    failed = set()
    played = {}
    try:
        engine = engine_factory(settings)
        emit(EventType.WORKER_READY, {'model':settings.model})
        while not stop_event.is_set():
            try:
                event = control.get(timeout=0.1)
            except Empty:
                continue
            if not isinstance(event, Event) or event.type != EventType.SPEAK_REQUEST:
                continue
            rid = event.request_id
            if event.payload.get('final'):
                status = 'error' if rid in failed else ('cancelled' if cancelled() else event.payload.get('status', 'ok'))
                emit(EventType.SPEAK_COMPLETED, {'status':status, **played.get(rid, {})}, rid)
                failed.discard(rid)
                played.pop(rid, None)
                continue
            if cancelled() or rid in failed:
                continue
            text = event.payload.get('text','')
            if not text.strip():
                continue
            speaking = False

            def first_audio(seconds):
                nonlocal speaking
                if rid not in played:
                    played[rid] = {'first_audio_seconds':seconds, 'first_audio_timestamp':time.time()}
                if not speaking:
                    speaking = True
                    emit(EventType.SPEAK_STARTED, rid=rid)

            try:
                if event.payload.get('chime') and hasattr(engine, 'chime'):
                    engine.chime(cancelled)
                engine.speak(text, cancelled, first_audio)
            except Exception as exc:
                failed.add(rid)
                emit(EventType.ERROR, {'error':f'Riproduzione TTS: {exc}'}, rid)
            finally:
                if speaking:
                    emit(EventType.SPEAK_ENDED, rid=rid)
    except Exception as exc:
        emit(EventType.ERROR, {'error':f'Avvio TTS: {exc}'})
        raise
    finally:
        emit(EventType.WORKER_STOPPED)
