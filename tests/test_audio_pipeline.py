import unittest
import numpy as np
from config.audio_settings import AudioSettings
from audio.audio_pipeline import AudioPipeline

class FakeVAD:
    def reset(self): pass
    def probability(self, pcm): return float(pcm[0] != 0)

class AudioTest(unittest.TestCase):
    def setUp(self):
        self.pipeline = AudioPipeline(AudioSettings(silence_seconds=.1, wait_seconds=.2, max_seconds=1), FakeVAD())
        self.voice = np.ones(512, dtype=np.int16)
        self.quiet = np.zeros(512, dtype=np.int16)

    def test_idle(self):
        self.assertEqual(self.pipeline.feed(self.voice), (None,None))

    def test_record(self):
        self.pipeline.arm()
        for _ in range(2): self.pipeline.feed(self.quiet)
        for _ in range(3): state, _ = self.pipeline.feed(self.voice)
        self.assertEqual(state, 'started')
        for _ in range(5): self.pipeline.feed(self.voice)
        for _ in range(4): state, audio = self.pipeline.feed(self.quiet)
        self.assertEqual(state, 'finished')
        self.assertEqual(len(audio), 14*512)
        self.assertEqual(self.pipeline.state, 'idle')

    def test_timeout(self):
        self.pipeline.arm()
        for _ in range(7): state, _ = self.pipeline.feed(self.quiet)
        self.assertEqual(state, 'timeout')

    def test_wake_wait_override(self):
        self.pipeline.arm(wait_seconds=1.0)
        for _ in range(10):
            state, _ = self.pipeline.feed(self.quiet)
        self.assertIsNone(state)
        for _ in range(3):
            state, _ = self.pipeline.feed(self.voice)
        self.assertEqual(state, 'started')

    def test_too_short(self):
        self.pipeline.arm()
        for _ in range(3): self.pipeline.feed(self.voice)
        for _ in range(4): state, _ = self.pipeline.feed(self.quiet)
        self.assertEqual(state, 'too_short')

    def test_maximum(self):
        self.pipeline.arm()
        for _ in range(32): state, audio = self.pipeline.feed(self.voice)
        self.assertEqual(state, 'finished')
        self.assertEqual(len(audio), 32*512)
