import json, tempfile, unittest
from pathlib import Path
import httpx
from config.settings import Settings
from core.usage_monitor import begin, finish, aggregates
from providers.gemini_provider import GeminiProvider
from providers.base_provider import ProviderError

class UsageTests(unittest.IsolatedAsyncioTestCase):
 async def test_real_metadata_once_per_call_and_aggregation(self):
  chunks=[{'candidates':[{'content':{'parts':[{'text':'Ciao'}]}}], 'usageMetadata':{'promptTokenCount':100}},
          {'candidates':[{'finishReason':'STOP'}], 'usageMetadata':{'promptTokenCount':100,'candidatesTokenCount':7,'thoughtsTokenCount':4,'cachedContentTokenCount':30,'totalTokenCount':111}}]
  async def handler(request): return httpx.Response(200,text=''.join('data: '+json.dumps(c)+'\n\n' for c in chunks))
  client=httpx.AsyncClient(transport=httpx.MockTransport(handler)); p=GeminiProvider(Settings(gemini_api_key='synthetic'),client=client)
  token=begin('r','session'); events=[event async for event in p.stream([{'role':'user','content':'hello'}])]
  with tempfile.TemporaryDirectory() as d:
   path=str(Path(d)/'usage.db'); report=finish(token,'FAST',path)
   self.assertEqual(report['calls'],1); self.assertEqual(report['input_tokens'],100); self.assertEqual(report['thinking_tokens'],4)
   self.assertEqual(aggregates(path)[0]['total_tokens'],111)
  await p.close()
 async def test_missing_usage_is_unknown_and_errors_recorded(self):
  client=httpx.AsyncClient(transport=httpx.MockTransport(lambda req:httpx.Response(429)))
  p=GeminiProvider(Settings(gemini_api_key='synthetic'),client=client); token=begin('r','s')
  with self.assertRaises(ProviderError):
   async for event in p.stream([{'role':'user','content':'x'}]): pass
  with tempfile.TemporaryDirectory() as d:
   report=finish(token,db_path=str(Path(d)/'usage.db')); self.assertEqual(report['calls'],1); self.assertIsNone(report['input_tokens'])
  await p.close()
if __name__=='__main__': unittest.main()
