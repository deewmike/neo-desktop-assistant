import numpy as np


class WhisperSTT:
    def __init__(self, settings):
        from pywhispercpp.model import Model
        self.model = Model(settings.model, n_threads=settings.threads,
                           language=settings.language, print_progress=False,
                           print_realtime=False, print_timestamps=False)

    def transcribe(self, pcm):
        audio = np.ascontiguousarray(pcm, dtype=np.float32) / 32768.0
        segments = self.model.transcribe(audio)
        return ' '.join(s.text.strip() for s in segments).strip()
