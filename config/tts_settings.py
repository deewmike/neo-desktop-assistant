import os
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class TTSSettings:
    model: str = 'models/tts/it_IT-riccardo-x_low.onnx'
    device: int | str | None = None
    length_scale: float = 1.0
    volume: float = 1.0
    warmup: bool = True

    @classmethod
    def from_env(cls):
        device = os.getenv('NEO_TTS_DEVICE', '').strip()
        model = os.getenv('NEO_TTS_MODEL', cls.model)
        result = cls(model=str(Path(model).expanduser().resolve()),
                     device=int(device) if device.isdecimal() else device or None,
                     length_scale=float(os.getenv('NEO_TTS_LENGTH_SCALE', '1.0')),
                     volume=float(os.getenv('NEO_TTS_VOLUME', '1.0')),
                     warmup=os.getenv('NEO_TTS_WARMUP', 'true').lower() in {'true','1','yes','on'})
        if not 0.5 <= result.length_scale <= 2 or not 0 <= result.volume <= 2:
            raise ValueError('NEO_TTS_LENGTH_SCALE: 0.5–2; NEO_TTS_VOLUME: 0–2')
        return result
