import sys
import threading
import types
import unittest
from queue import Queue
from unittest.mock import patch
import numpy as np
from core.events import EventType
from workers.stt_worker import stt_worker


class WakeTurnTests(unittest.TestCase):
    def test_one_detection_arms_only_one_request(self):
        stop = threading.Event()
        control = Queue()
        events = []
        pcm = np.zeros(512, dtype=np.int16)

        class Frames:
            count = 0
            def get(self, timeout):
                self.count += 1
                if self.count > 60:
                    stop.set()
                return pcm

        class Microphone:
            def __init__(self, device):
                self.frames = Frames()
                self.overrun = threading.Event()
            def __enter__(self): return self
            def __exit__(self, *args): pass
            def clear(self): pass

        class Vad:
            def reset(self): pass
            def probability(self, pcm): return 0

        class Wake:
            def __init__(self, *args): self.detected = False
            def detect(self, pcm):
                if self.detected: return False
                self.detected = True
                return True
            def reset(self): pass

        class Pipeline:
            def __init__(self, settings, vad): self.reset()
            def reset(self):
                self.state = 'idle'
                self.frames = []
            def arm(self, wait_seconds=None): self.state = 'waiting'
            def feed(self, pcm):
                self.state = 'idle'
                return 'finished', pcm

        class STT:
            def __init__(self, settings): pass
            def reset(self): pass
            def on_frame(self, *args): pass
            def finish(self, audio): return 'che ore sono'

        class Outgoing:
            def put(self, event):
                events.append(event)
                if event.type == EventType.USER_REQUEST:
                    control.put('idle')

        modules = {}
        for name, cls in [('audio.microphone', Microphone), ('audio.vad', Vad),
                          ('audio.wake_word', Wake), ('audio.audio_pipeline', Pipeline),
                          ('audio.sherpa_stt', STT)]:
            module = types.ModuleType(name)
            setattr(module, {'audio.microphone':'Microphone', 'audio.vad':'Silero',
                    'audio.wake_word':'WakeWord', 'audio.audio_pipeline':'AudioPipeline',
                    'audio.sherpa_stt':'STTSession'}[name], cls)
            modules[name] = module
        settings = types.SimpleNamespace(device=None, engine='sherpa', wake_model='model',
            wake_threshold=.6, wake_min_matches=1, vad_threshold=.5,
            wake_pause_seconds=.032, wake_wait_seconds=12)
        with patch.dict(sys.modules, modules):
            stt_worker(stop, control, Outgoing(), settings)
        requests = [event for event in events if event.type == EventType.USER_REQUEST]
        self.assertEqual(len(requests), 1)
        self.assertTrue(requests[0].request_id)
        self.assertEqual(len([event for event in events if event.type == EventType.WAKE_WORD]), 1)

if __name__ == '__main__': unittest.main()
