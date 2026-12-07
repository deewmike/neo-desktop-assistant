from queue import Empty
from uuid import uuid4
import time
import math
from core.events import Event, EventType


def stt_worker(stop_event, control, outgoing, settings):
    def emit(kind, payload=None, rid=None):
        outgoing.put(Event(kind, 'STT', payload or {}, rid))

    try:
        from audio.microphone import Microphone
        from audio.vad import Silero
        from audio.sherpa_stt import STTSession
        from audio.wake_word import WakeWord
        from audio.audio_pipeline import AudioPipeline
        vad = Silero()
        stt = STTSession(settings)
        wake = None
        if settings.wake_model:
            try:
                wake = WakeWord(settings.wake_model, settings.wake_threshold, settings.wake_min_matches)
            except Exception as exc:
                # Preserve manual /mic if optional wake-word files cannot load.
                emit(EventType.ERROR, {'error':f'Wake word non disponibile ({type(exc).__name__}); usa /mic.'})
        pipeline = AudioPipeline(settings, vad)
        rid = None
        busy = False
        wake_pause_frames = 0
        wake_quiet_frames = 0
        wake_gate_frames = 0
        wake_cooldown_until = 0.0
        with Microphone(settings.device) as mic:
            emit(EventType.WORKER_READY, {'wake_enabled': bool(wake), 'engine': settings.engine})
            while not stop_event.is_set():
                try:
                    while True:
                        command = control.get_nowait()
                        if command == 'busy':
                            wake_pause_frames = 0
                            wake_gate_frames = 0
                            busy = True
                            stt.reset()
                            pipeline.reset()
                            rid = None
                        elif command == 'idle':
                            busy = False
                            mic.clear()
                            if wake:
                                wake.reset()
                                emit(EventType.WAKE_READY, {'wake_enabled':True})
                        elif command == 'arm' and not busy:
                            wake_pause_frames = 0
                            wake_gate_frames = 0
                            mic.clear()
                            stt.reset()
                            pipeline.arm()
                            rid = str(uuid4())
                            emit(EventType.WAKE_WORD, {'mode':'manual'}, rid)
                        elif command == 'cancel':
                            if rid is not None:
                                emit(EventType.SPEECH_ENDED, {'status': 'cancelled'}, rid)
                            wake_pause_frames = 0
                            wake_gate_frames = 0
                            stt.reset()
                            pipeline.reset()
                            rid = None
                            mic.clear()
                            if wake: wake.reset()
                except Empty:
                    pass
                if mic.overrun.is_set():
                    wake_gate_frames = wake_pause_frames = 0
                    mic.clear()
                    if pipeline.state != 'idle':
                        emit(EventType.ERROR, {'error':'Buffer microfono in overflow: riprova'}, rid)
                    stt.reset()
                    pipeline.reset()
                    rid = None
                    if wake: wake.reset()
                try:
                    pcm = mic.frames.get(timeout=0.1)
                except Empty:
                    continue
                if busy:
                    continue
                if pipeline.state == 'idle':
                    if wake_gate_frames:
                        wake_gate_frames -= 1
                        wake_pause_frames = max(0, wake_pause_frames - 1)
                        silent = vad.probability(pcm) < settings.vad_threshold
                        wake_quiet_frames = wake_quiet_frames + 1 if silent else 0
                        # Wait for the end of the wake phrase. Cap the wait so
                        # background noise does not prevent activation forever.
                        if (wake_pause_frames == 0 and wake_quiet_frames >= math.ceil(.35 * 16000 / 512)) or wake_gate_frames == 0:
                            # This gate belongs to one wake detection only. Leaving
                            # frames here would arm again after the turn, without a
                            # request ID, so speech and terminal output diverge.
                            wake_gate_frames = 0
                            pipeline.arm(wait_seconds=settings.wake_wait_seconds)
                            emit(EventType.WAKE_WORD, {'mode':'wake'}, rid)
                    elif wake and time.monotonic() >= wake_cooldown_until and wake.detect(pcm):
                        rid = str(uuid4())
                        stt.reset()
                        vad.reset()
                        wake_quiet_frames = 0
                        wake_pause_frames = max(1, math.ceil(settings.wake_pause_seconds * 16000 / 512))
                        wake_gate_frames = max(wake_pause_frames, math.ceil(3 * 16000 / 512))
                    continue
                was_recording = pipeline.state == 'recording'
                state, audio = pipeline.feed(pcm)
                try:
                    # At speech start, feed pre-roll exactly once; thereafter
                    # feed each arriving frame, including the final frame.
                    stt.on_frame(pcm, state, was_recording, pipeline.frames)
                except Exception as exc:
                    emit(EventType.ERROR, {'error':f'Streaming STT: {exc}'}, rid)
                    stt.reset()
                    pipeline.reset()
                    rid = None
                    mic.clear()
                    if wake: wake.reset()
                    continue
                if state == 'started':
                    emit(EventType.SPEECH_STARTED, rid=rid)
                elif state in ('timeout','too_short'):
                    wake_cooldown_until = time.monotonic() + 2.0
                    stt.reset()
                    emit(EventType.SPEECH_ENDED, {'status':state}, rid)
                    rid = None
                    if wake: wake.reset()
                elif state == 'finished':
                    emit(EventType.SPEECH_ENDED, {'status':'transcribing'}, rid)
                    start = time.perf_counter()
                    try:
                        text = stt.finish(audio)
                        if text and not stop_event.is_set():
                            busy = True
                            emit(EventType.USER_REQUEST, {'text':text, 'session_id':'cli', 'stt_seconds':time.perf_counter()-start, 'stt_engine':settings.engine}, rid)
                        else:
                            wake_cooldown_until = time.monotonic() + 2.0
                            import numpy as np
                            level = np.asarray(audio, dtype=np.float32) / 32768.0
                            rms = float(np.sqrt(np.mean(level * level))) if level.size else 0.0
                            emit(EventType.SPEECH_ENDED, {'status':'empty', 'audio_seconds':round(len(level)/16000, 2), 'audio_rms':round(rms, 5)}, rid)
                    except Exception as exc:
                        emit(EventType.ERROR, {'error':f'Trascrizione: {exc}'}, rid)
                    finally:
                        stt.reset()
                        mic.clear()
                        if wake: wake.reset()
                        rid = None
    except Exception as exc:
        emit(EventType.ERROR, {'error':f'Avvio audio fallito: {exc}'})
        raise
    finally:
        emit(EventType.WORKER_STOPPED)
