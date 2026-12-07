from dataclasses import dataclass
import os
from pathlib import Path


@dataclass(frozen=True)
class VisionSettings:
    camera: int | str = 0
    width: int = 640
    height: int = 480
    camera_fps: int = 30
    hand_fps: int = 15
    face_fps: int = 5
    preview: bool = True
    confidence: float = .80
    hold: float = .40
    release: float = .25
    cooldown: float = 1.5
    present_delay: float = 1.0
    absent_delay: float = 5.0
    gesture_model: str = 'models/vision/gesture_recognizer.task'
    face_model: str = 'models/vision/blaze_face_short_range.tflite'
    bindings: str = 'config/gesture_actions.json'

    @classmethod
    def from_env(cls):
        from dotenv import load_dotenv
        load_dotenv()
        camera = os.getenv('NEO_CAMERA_DEVICE', '0')
        v = cls(camera=int(camera) if camera.isdecimal() else camera,
                preview=os.getenv('NEO_VISION_PREVIEW', 'true').lower() in {'true','1','yes'},
                hand_fps=int(os.getenv('NEO_HAND_FPS', '15')),
                face_fps=int(os.getenv('NEO_FACE_FPS', '5')),
                confidence=float(os.getenv('NEO_GESTURE_CONFIDENCE', '.80')),
                hold=float(os.getenv('NEO_GESTURE_HOLD', '.40')),
                release=float(os.getenv('NEO_GESTURE_RELEASE', '.25')),
                cooldown=float(os.getenv('NEO_GESTURE_COOLDOWN', '1.5')),
                present_delay=float(os.getenv('NEO_PRESENT_DELAY', '1')),
                absent_delay=float(os.getenv('NEO_ABSENT_DELAY', '5')),
                bindings=os.getenv('NEO_GESTURE_BINDINGS', cls.bindings))
        if not (0 < v.confidence <= 1 and 1 <= v.hand_fps <= 30 and 1 <= v.face_fps <= 30 and all(0 < n <= 120 for n in (v.hold,v.release,v.cooldown,v.present_delay,v.absent_delay))):
            raise ValueError('Configurazione vision non valida')
        return v

    def check_models(self):
        for path in (self.gesture_model, self.face_model):
            if not Path(path).is_file():
                raise FileNotFoundError(f'{path}: esegui python -m vision.download_models')
