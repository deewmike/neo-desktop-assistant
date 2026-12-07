from pathlib import Path
import inspect
import numpy as np


class WakeWord:
    """Detect the configured wake model or a directory of ONNX models."""
    def __init__(self, path, threshold, min_matches=1):
        from openwakeword.model import Model
        path = Path(path).expanduser().resolve()
        paths = sorted(path.glob('*.onnx')) if path.is_dir() else [path]
        if not paths or any(not p.is_file() or p.suffix.lower() not in {'.onnx', '.tflite'} for p in paths):
            raise ValueError('NEO_WAKE_MODEL deve indicare un modello ONNX/TFLite o una cartella con modelli ONNX')
        if len({p.suffix.lower() for p in paths}) != 1:
            raise ValueError('I modelli wake word devono avere lo stesso formato')
        if not 1 <= min_matches <= len(paths):
            raise ValueError('NEO_WAKE_MIN_MATCHES supera il numero di modelli disponibili')
        # openWakeWord 0.4 and 0.6 use different constructor names.
        params = inspect.signature(Model).parameters
        keyword = 'wakeword_models' if 'wakeword_models' in params else 'wakeword_model_paths'
        kwargs = {keyword: [str(p) for p in paths]}
        if 'inference_framework' in params:
            kwargs['inference_framework'] = 'onnx' if paths[0].suffix.lower() == '.onnx' else 'tflite'
        self.model = Model(**kwargs)
        self.threshold = threshold
        self.min_matches = min_matches
        self.pending = np.empty(0, dtype=np.int16)

    def reset(self):
        self.pending = np.empty(0, dtype=np.int16)
        self.model.reset()
        # Some openWakeWord versions suppress their first five predictions
        # after reset. Warm that buffer on silence, not the next wake phrase.
        silence = np.zeros(1280, dtype=np.int16)
        for _ in range(5):
            self.model.predict(silence)

    def detect(self, pcm):
        self.pending = np.concatenate((self.pending, pcm))
        while len(self.pending) >= 1280:
            block, self.pending = self.pending[:1280], self.pending[1280:]
            scores = self.model.predict(block)
            if sum(float(score) >= self.threshold for score in scores.values()) >= self.min_matches:
                self.reset()
                return True
        return False
