import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch
import numpy as np
from audio.wake_word import WakeWord

class FakeLegacy:
    def __init__(self, wakeword_model_paths): self.paths=wakeword_model_paths; self.resets=0; self.scores={}
    def predict(self, pcm): return self.scores
    def reset(self): self.resets+=1

class FakeModern:
    def __init__(self, wakeword_models, inference_framework='onnx'): self.paths=wakeword_models; self.framework=inference_framework; self.resets=0; self.scores={}
    def predict(self, pcm): return self.scores
    def reset(self): self.resets+=1

class WakeTests(unittest.TestCase):
 def run_model(self, cls):
  with tempfile.TemporaryDirectory() as d:
   for name in ('ww1.onnx','ww2.onnx','ww3.onnx'): (Path(d)/name).touch()
   module=types.ModuleType('openwakeword.model'); module.Model=cls
   with patch.dict(sys.modules, {'openwakeword.model':module}): wake=WakeWord(d,.6,2)
   self.assertEqual(len(wake.model.paths),3)
   wake.model.scores={'ww1':.9,'ww2':.1,'ww3':.1}
   self.assertFalse(wake.detect(np.zeros(1280,dtype=np.int16)))
   wake.model.scores={'ww1':.9,'ww2':.8,'ww3':.1}
   self.assertFalse(wake.detect(np.zeros(640,dtype=np.int16)))
   self.assertTrue(wake.detect(np.zeros(640,dtype=np.int16)))
   self.assertEqual(wake.model.resets,1)
 def test_legacy(self): self.run_model(FakeLegacy)
 def test_modern(self): self.run_model(FakeModern)
 def test_invalid_quorum(self):
  with tempfile.TemporaryDirectory() as d:
   (Path(d)/'ww1.onnx').touch()
   module=types.ModuleType('openwakeword.model'); module.Model=FakeLegacy
   with patch.dict(sys.modules, {'openwakeword.model':module}):
    with self.assertRaises(ValueError): WakeWord(d,.6,2)
if __name__=='__main__': unittest.main()
