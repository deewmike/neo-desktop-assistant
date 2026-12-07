import unittest
import numpy as np
from audio.sherpa_stt import STTSession
from audio.audio_pipeline import AudioPipeline
from config.audio_settings import AudioSettings

class VAD:
    def reset(self): pass
    def probability(self, pcm): return float(pcm[0] != 0)

class FakeStreaming:
    def reset(self): self.frames = []
    def begin(self): self.reset()
    def feed(self, pcm): self.frames.append(pcm.copy())
    def finish(self): return 'ciao'

class FakeWhisper:
    def transcribe(self, pcm): return str(len(pcm))

class TestEngine(unittest.TestCase):
    def run_pipeline(self, engine, backend):
        settings = AudioSettings(engine=engine, silence_seconds=.1)
        pipeline = AudioPipeline(settings, VAD())
        session = STTSession(settings, backend)
        pipeline.arm()
        for index in [0,0,1,2,3,4,5,6,7,8,0,0,0,0]:
            pcm = np.full(512, index, dtype=np.int16)
            recording = pipeline.state == 'recording'
            state, audio = pipeline.feed(pcm)
            session.on_frame(pcm, state, recording, pipeline.frames)
        self.assertEqual(state, 'finished')
        return session, audio

    def test_sherpa_no_duplicate_or_missing_frame(self):
        backend = FakeStreaming()
        session, audio = self.run_pipeline('sherpa', backend)
        np.testing.assert_array_equal(np.concatenate(backend.frames), audio)
        self.assertEqual(session.finish(audio), 'ciao')
        session.reset()
        self.assertEqual(backend.frames, [])

    def test_sherpa_preserves_quiet_speech_before_vad_trigger(self):
        settings = AudioSettings(engine='sherpa', silence_seconds=.1)
        pipeline = AudioPipeline(settings, VAD())
        backend = FakeStreaming()
        session = STTSession(settings, backend)
        pipeline.arm()
        # Fake VAD does not detect these 384 ms of quiet speech, but the
        # recognizable samples must still reach the transcriber unchanged.
        quiet_speech = [np.r_[np.int16(0), np.full(511, i, dtype=np.int16)]
                        for i in range(1, 13)]
        loud_speech = [np.full(512, i, dtype=np.int16) for i in range(13, 21)]
        silence = [np.zeros(512, dtype=np.int16) for _ in range(4)]
        frames = quiet_speech + loud_speech + silence
        for pcm in frames:
            recording = pipeline.state == 'recording'
            state, audio = pipeline.feed(pcm)
            session.on_frame(pcm, state, recording, pipeline.frames)
        self.assertEqual(state, 'finished')
        np.testing.assert_array_equal(audio, np.concatenate(frames))
        np.testing.assert_array_equal(np.concatenate(backend.frames), audio)

    def test_whisper_batch(self):
        session, audio = self.run_pipeline('whisper', FakeWhisper())
        self.assertEqual(session.finish(audio), str(14*512))

if __name__ == '__main__': unittest.main()
