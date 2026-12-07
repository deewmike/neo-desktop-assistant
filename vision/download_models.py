from pathlib import Path
from urllib.request import urlretrieve

MODELS = {
    'gesture_recognizer.task': 'https://storage.googleapis.com/mediapipe-models/gesture_recognizer/gesture_recognizer/float16/1/gesture_recognizer.task',
    'blaze_face_short_range.tflite': 'https://storage.googleapis.com/mediapipe-models/face_detector/blaze_face_short_range/float16/1/blaze_face_short_range.tflite',
}


def main():
    folder = Path('models/vision'); folder.mkdir(parents=True, exist_ok=True)
    for name, url in MODELS.items():
        dest = folder / name
        if dest.exists():
            print('Gia presente:', dest); continue
        temp = dest.with_suffix(dest.suffix + '.part')
        print('Download:', name, flush=True)
        try:
            urlretrieve(url, temp)
            temp.replace(dest)
        finally:
            temp.unlink(missing_ok=True)


if __name__ == '__main__':
    main()
