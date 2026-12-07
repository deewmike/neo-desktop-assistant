import asyncio, json, tempfile, unittest
from config.settings import Settings
from core.context_manager import ContextManager
from core.event_bus import EventBus
from core.events import EventType
from core.orchestrator import Orchestrator
from core.router import Route
from routines.manager import RoutineManager
from tools.tool_manager import Tool

class Tools:
 def __init__(self):
  self.tools={'desktop_open_app':Tool('desktop_open_app',Route.ACTION,'Apri app',{'application':{'type':'string','enum':['firefox']}},['application'],None)}
  self.calls=[]
 async def execute(self,call,*a,**kw): self.calls.append(json.loads(call.arguments)); return {'ok':True}
class NoAI:
 def stream(self,*args,**kwargs): raise AssertionError('La routine esatta non deve chiamare il modello')

class RoutineIntegrationTests(unittest.IsolatedAsyncioTestCase):
 async def test_exact_runs_without_llm_and_approximate_requires_confirmation(self):
  with tempfile.TemporaryDirectory() as d:
   tools=Tools(); manager=RoutineManager(d+'/r.db',tools)
   manager.save({'name':'Studio','triggers':['inizia studio'],'actions':[{'action':'desktop_open_app','params':{'application':'firefox'}}]})
   bus=EventBus(); q=bus.subscribe(EventType.LLM_COMPLETED)
   orch=Orchestrator(bus,NoAI(),tools,ContextManager(),Settings()); orch.routines=manager
   await orch._run('one','s','inizia studio')
   event=await asyncio.wait_for(q.get(),1); self.assertEqual(event.payload['provider'],'local')
   await asyncio.gather(*(t for _,t in list(manager.tasks.values())))
   self.assertEqual(len(tools.calls),1)
   await orch._run('two','s','inizia studo')
   event=await asyncio.wait_for(q.get(),1); self.assertIn('confermo',event.payload['text'])
   self.assertEqual(len(tools.calls),1)
   await orch._run('three','s','confermo')
   await asyncio.wait_for(q.get(),1)
   await asyncio.gather(*(t for _,t in list(manager.tasks.values())))
   self.assertEqual(len(tools.calls),2)
   await manager.close(); bus.close()
if __name__=='__main__': unittest.main()
