from pathlib import Path
import numpy as np

class E5Encoder:
    model_id = 'intfloat/multilingual-e5-small:onnx-fp32:v1'
    expected_dimensions = 384
    def __init__(self, path, threads=2):
        import onnxruntime as ort
        from tokenizers import Tokenizer
        path = Path(path)
        self.tokenizer = Tokenizer.from_file(str(path/'tokenizer.json'))
        self.tokenizer.enable_truncation(max_length=256)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = threads
        opts.inter_op_num_threads = 1
        self.session = ort.InferenceSession(str(path/'model.onnx'), sess_options=opts, providers=['CPUExecutionProvider'])
    def encode(self, text, query=False):
        item = self.tokenizer.encode(('query: ' if query else 'passage: ') + text)
        candidates = {'input_ids': item.ids, 'attention_mask': item.attention_mask, 'token_type_ids': item.type_ids}
        feed = {i.name: np.array([candidates[i.name]], dtype=np.int64) for i in self.session.get_inputs()}
        hidden = self.session.run(None, feed)[0]
        if hidden.ndim != 3 or hidden.shape[-1] != self.expected_dimensions:
            raise ValueError('Output E5 inatteso')
        mask = np.array(item.attention_mask, dtype=np.float32)[None,:,None]
        vector = (hidden*mask).sum(axis=1)/mask.sum(axis=1).clip(min=1)
        v = vector[0].astype(np.float32)
        return v / max(float(np.linalg.norm(v)), 1e-12)


class E5BaseRouterEncoder(E5Encoder):
    """Independent 768-dimensional encoder; never used for memory vectors."""
    model_id = 'intfloat/multilingual-e5-base:onnx-fp32:v1'
    expected_dimensions = 768
