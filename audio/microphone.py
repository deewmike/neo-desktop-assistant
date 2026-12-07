from queue import Queue, Full, Empty
import threading
import sounddevice as sd

RATE = 16000
BLOCK = 512


class Microphone:
    def __init__(self, device=None):
        self.frames = Queue(maxsize=64)
        self.overrun = threading.Event()
        self.stream = sd.InputStream(device=device, samplerate=RATE,
            channels=1, dtype='int16', blocksize=BLOCK, callback=self._callback)

    def _callback(self, data, frames, timing, status):
        if status.input_overflow:
            self.overrun.set()
        try:
            self.frames.put_nowait(data[:, 0].copy())
        except Full:
            self.overrun.set()

    def clear(self):
        while True:
            try:
                self.frames.get_nowait()
            except Empty:
                break
        self.overrun.clear()

    def __enter__(self):
        self.stream.start()
        return self

    def __exit__(self, *exc):
        try:
            self.stream.stop()
        finally:
            self.stream.close()
