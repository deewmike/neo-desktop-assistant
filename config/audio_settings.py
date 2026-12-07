import os
from pathlib import Path
from dataclasses import dataclass


@dataclass(frozen=True)
class AudioSettings:
    device: int | str | None = None
    model: str = 'base'
    language: str = 'it'
    threads: int = 4
    vad_threshold: float = 0.5
    silence_seconds: float = 0.55
    wait_seconds: float = 6.0
    wake_wait_seconds: float = 12.0
    wake_pause_seconds: float = 0.5
    max_seconds: float = 25.0
    wake_model: str = ''
    wake_threshold: float = 0.6
    wake_min_matches: int = 1
    engine: str = 'sherpa'
    sherpa_model: str = 'models/sherpa-onnx-nemotron-3.5-asr-streaming-0.6b-560ms-int8-2026-06-11'
    sherpa_threads: int = 4

    @classmethod
    def from_env(cls):
        device = os.getenv('NEO_MIC_DEVICE', '').strip()
        default_wake = Path(__file__).resolve().parents[1] / 'wakeword_models'
        default_model = str(default_wake) if default_wake.is_dir() and any(default_wake.glob('*.onnx')) else ''
        wake_model = os.getenv('NEO_WAKE_MODEL', default_model).strip()
        # Agreement of two models reduces accidental triggers when using the supplied set.
        default_matches = '2' if wake_model == default_model and default_model and len(list(default_wake.glob('*.onnx'))) >= 2 else '1'
        settings = cls(
            device=int(device) if device.isdecimal() else device or None,
            model=os.getenv('NEO_WHISPER_MODEL', 'base'),
            language=os.getenv('NEO_WHISPER_LANGUAGE', 'it'),
            threads=int(os.getenv('NEO_WHISPER_THREADS', '4')),
            vad_threshold=float(os.getenv('NEO_VAD_THRESHOLD', '0.5')),
            silence_seconds=float(os.getenv('NEO_VAD_SILENCE', '0.55')),
            wake_wait_seconds=float(os.getenv('NEO_WAKE_WAIT_SECONDS', '12')),
            wake_pause_seconds=float(os.getenv('NEO_WAKE_PAUSE_SECONDS', '0.5')),
            wake_model=wake_model,
            wake_min_matches=int(os.getenv('NEO_WAKE_MIN_MATCHES', default_matches)),
            wake_threshold=float(os.getenv('NEO_WAKE_THRESHOLD', '0.6')),
            engine=os.getenv('NEO_STT_ENGINE', 'sherpa').strip().lower(),
            sherpa_model=os.getenv('NEO_SHERPA_MODEL', cls.sherpa_model),
            sherpa_threads=int(os.getenv('NEO_SHERPA_THREADS', '4')),
        )
        if not 0 <= settings.wake_pause_seconds <= 3 or not 1 <= settings.wake_wait_seconds <= 60 or settings.wake_min_matches < 1 or settings.threads < 1 or settings.silence_seconds <= 0 or not 0 < settings.vad_threshold < 1 or not 0 < settings.wake_threshold < 1:
            raise ValueError('Configurazione audio non valida')
        if settings.engine not in {'sherpa', 'whisper'} or settings.sherpa_threads < 1:
            raise ValueError('NEO_STT_ENGINE deve essere sherpa o whisper; thread positivi')
        return settings
