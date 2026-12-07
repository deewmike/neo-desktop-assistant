"""Streaming Sherpa backend and selectable STT session."""
from pathlib import Path
import numpy as np

RATE = 16000


class SherpaSTT:
    def __init__(self, settings):
        import sherpa_onnx
        directory = Path(settings.sherpa_model).expanduser()
        if not directory.is_absolute():
            directory = Path(__file__).resolve().parents[1] / directory
        paths = {key: str(directory / filename) for key, filename in {
            'tokens': 'tokens.txt', 'encoder': 'encoder.int8.onnx',
            'decoder': 'decoder.int8.onnx', 'joiner': 'joiner.int8.onnx',
        }.items()}
        for path in paths.values():
            if not Path(path).is_file():
                raise FileNotFoundError(f'Modello Sherpa mancante: {path}')
        self.recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
            **paths, num_threads=settings.sherpa_threads, sample_rate=RATE,
            feature_dim=80, provider='cpu', decoding_method='greedy_search')
        self.language = settings.language
        self.stream = None

    def reset(self):
        self.stream = None

    def begin(self):
        self.stream = self.recognizer.create_stream()
        self.stream.set_option('language', self.language)

    def _decode(self):
        while self.recognizer.is_ready(self.stream):
            self.recognizer.decode_stream(self.stream)

    def feed(self, pcm):
        audio = np.ascontiguousarray(pcm, dtype=np.float32) / 32768.0
        self.stream.accept_waveform(RATE, audio)
        self._decode()

    def finish(self):
        # Same trailing context as the successful standalone test.
        self.stream.accept_waveform(RATE, np.zeros(int(RATE * .8), dtype=np.float32))
        self.stream.input_finished()
        self._decode()
        return self.recognizer.get_result_all(self.stream).text.strip()


class STTSession:
    def __init__(self, settings, backend=None):
        self.streaming = settings.engine == 'sherpa'
        if backend is not None:
            self.backend = backend
        elif self.streaming:
            self.backend = SherpaSTT(settings)
        else:
            from audio.stt import WhisperSTT
            self.backend = WhisperSTT(settings)

    def reset(self):
        if self.streaming:
            self.backend.reset()

    def on_frame(self, pcm, state, was_recording, pre_roll):
        if not self.streaming:
            return
        if state == 'started':
            self.backend.begin()
            self.backend.feed(np.concatenate(pre_roll))
        elif was_recording and state != 'too_short':
            self.backend.feed(pcm)

    def finish(self, audio):
        return self.backend.finish() if self.streaming else self.backend.transcribe(audio)
