from pathlib import Path
from contextlib import closing
import time


class PiperTTS:
    """One preloaded voice; direct PCM playback, no temporary WAV files."""
    def __init__(self, settings):
        from piper import PiperVoice, SynthesisConfig
        import sounddevice as sd
        model = Path(settings.model)
        if not model.is_file() or not Path(str(model)+'.json').is_file():
            raise FileNotFoundError(f'Voce mancante: {model} e relativo .onnx.json')
        self.voice = PiperVoice.load(str(model), use_cuda=False)
        self.config = SynthesisConfig(length_scale=settings.length_scale, volume=settings.volume)
        self.sd = sd
        self.device = settings.device
        sd.check_output_settings(device=self.device, channels=1, dtype='int16', samplerate=self.voice.config.sample_rate)
        if settings.warmup:
            for _ in self.voice.synthesize('Ciao.', syn_config=self.config):
                pass

    def chime(self, cancelled):
        """Play a brief tone on the same output device before a notification."""
        if cancelled(): return
        import numpy as np
        rate = 22050
        t = np.arange(int(rate * .16), dtype=np.float32) / rate
        envelope = np.minimum(1, np.minimum(t / .02, (.16 - t) / .04))
        pcm = (np.sin(2 * np.pi * 660 * t) * envelope * 5000).astype(np.int16)
        with self.sd.RawOutputStream(samplerate=rate, channels=1, dtype='int16', device=self.device) as stream:
            if not cancelled(): stream.write(pcm.tobytes())

    def speak(self, text, cancelled, first_audio):
        """Return False if cancelled. Poll cancellation between PCM writes.
        An in-flight ONNX inference itself cannot be preempted here.
        """
        if cancelled():
            return False
        start = time.perf_counter()
        stream = None
        fmt = None
        success = False
        try:
            with closing(self.voice.synthesize(text, syn_config=self.config)) as chunks:
                for chunk in chunks:
                    if cancelled():
                        return False
                    spec = (chunk.sample_rate, chunk.sample_channels, chunk.sample_width)
                    if spec[2] != 2:
                        raise ValueError('Piper non ha restituito PCM int16')
                    if stream is None:
                        fmt = spec
                        stream = self.sd.RawOutputStream(samplerate=spec[0], channels=spec[1], dtype='int16', device=self.device, latency='low')
                        stream.start()
                        first_audio(time.perf_counter()-start)
                    elif fmt != spec:
                        raise ValueError('Formato audio cambiato durante la frase')
                    data = chunk.audio_int16_bytes
                    step = max(1, int(spec[0]*0.02))*spec[1]*spec[2]
                    for i in range(0,len(data),step):
                        if cancelled():
                            return False
                        stream.write(data[i:i+step])
            success = not cancelled()
            return success
        finally:
            if stream is not None:
                try:
                    if success and not cancelled():
                        stream.stop()
                    else:
                        stream.abort()
                finally:
                    stream.close()
