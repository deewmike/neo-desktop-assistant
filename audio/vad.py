import numpy as np


class Silero:
    def __init__(self):
        import torch
        from silero_vad import load_silero_vad
        self.torch = torch
        torch.set_num_threads(1)
        self.model = load_silero_vad()
        self.model.eval()

    def reset(self):
        self.model.reset_states()

    def probability(self, pcm):
        audio = self.torch.from_numpy(pcm.astype(np.float32) / 32768.0)
        with self.torch.inference_mode():
            return float(self.model(audio, 16000).item())
