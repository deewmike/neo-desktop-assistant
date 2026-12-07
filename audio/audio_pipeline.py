"""Pure state machine: 512 sample mono PCM frames at 16 kHz."""
from collections import deque
import math
import numpy as np

FRAME_SECONDS = 512 / 16000


class AudioPipeline:
    def __init__(self, settings, vad):
        self.settings, self.vad = settings, vad
        self.reset()

    def reset(self):
        self.state = 'idle'
        # Keep one second before VAD triggers, including soft initial words.
        self.pre = deque(maxlen=math.ceil(1.0 / FRAME_SECONDS))
        self.frames = []
        self.waited = self.silent = self.voiced = self.consecutive = 0
        self.vad.reset()

    def arm(self, wait_seconds=None):
        self.reset()
        self.wait_seconds = self.settings.wait_seconds if wait_seconds is None else wait_seconds
        self.state = 'waiting'

    def feed(self, pcm):
        if self.state == 'idle':
            return None, None
        voiced = self.vad.probability(pcm) >= self.settings.vad_threshold
        if self.state == 'waiting':
            self.waited += 1
            self.pre.append(pcm.copy())
            self.consecutive = self.consecutive + 1 if voiced else 0
            if self.consecutive >= 3:
                self.state = 'recording'
                self.frames = list(self.pre)
                self.voiced = self.consecutive
                return 'started', None
            if self.waited >= math.ceil(self.wait_seconds / FRAME_SECONDS):
                self.reset()
                return 'timeout', None
            return None, None
        self.frames.append(pcm.copy())
        self.voiced += int(voiced)
        self.silent = 0 if voiced else self.silent + 1
        if self.silent >= math.ceil(self.settings.silence_seconds / FRAME_SECONDS) or len(self.frames) >= math.ceil(self.settings.max_seconds / FRAME_SECONDS):
            audio = np.concatenate(self.frames) if self.voiced >= 5 else None
            self.reset()
            return ('finished', audio) if audio is not None else ('too_short', None)
        return None, None
