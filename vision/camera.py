import threading
import time


class LatestFrame:
    """One immutable-by-convention frame reference, no backlog."""
    def __init__(self):
        self.condition = threading.Condition()
        self.item = None
        self.sequence = 0

    def publish(self, frame):
        with self.condition:
            self.sequence += 1
            self.item = (self.sequence, time.monotonic(), frame)
            self.condition.notify_all()

    def get(self, after=0, timeout=.2):
        with self.condition:
            self.condition.wait_for(lambda: self.item is not None and self.item[0] > after, timeout)
            if self.item is not None and self.item[0] > after:
                return self.item
            return None


def capture_frames(settings, frames, stop):
    import cv2
    cap = cv2.VideoCapture(settings.camera)
    try:
        if not cap.isOpened():
            raise RuntimeError(f'Webcam {settings.camera} non disponibile')
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, settings.width)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, settings.height)
        cap.set(cv2.CAP_PROP_FPS, settings.camera_fps)
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        interval = 1 / settings.camera_fps
        drain = cap.get(cv2.CAP_PROP_FPS) > settings.camera_fps + 1
        next_frame = 0.0
        failures = 0
        while not stop.is_set():
            start = time.monotonic()
            if drain:
                # Some cameras ignore the requested FPS. Keep consuming driver
                # buffers and decode only the frames used by NEO.
                ok = cap.grab()
                if ok and time.monotonic() < next_frame:
                    failures = 0
                    continue
                if ok:
                    ok, frame = cap.retrieve()
            else:
                ok, frame = cap.read()
            if not ok:
                failures += 1
                if failures >= 15:
                    raise RuntimeError('Webcam: acquisizione interrotta')
                stop.wait(.1); continue
            failures = 0
            # Mirroring is display-only, inference sees the original image.
            frames.publish(frame)
            if drain:
                next_frame = time.monotonic() + interval
            else:
                stop.wait(max(0, interval - (time.monotonic() - start)))
    finally:
        cap.release()
