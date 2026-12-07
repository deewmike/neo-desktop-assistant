import asyncio, json, tempfile, unittest
from pathlib import Path
from productivity.store import Store
from routines.manager import RoutineManager
from timers.manager import TimerManager
from tools.tool_manager import Tool
from core.router import Route

class FakeTools:
 def __init__(self):
  self.calls=[]
  self.tools={'desktop_open_app':Tool('desktop_open_app',Route.ACTION,'Apri app',{'application':{'type':'string','enum':['firefox']}},['application'],None)}
 async def execute(self,call,*args,**kwargs): self.calls.append(json.loads(call.arguments)); return {'ok':True}
class TimerActionTests(unittest.IsolatedAsyncioTestCase):
 async def test_authorized_once_and_restart_interrupted(self):
  with tempfile.TemporaryDirectory() as d:
   store=Store(Path(d)/'productivity.db'); tools=FakeTools(); routines=RoutineManager(Path(d)/'routines.db',tools)
   timer=TimerManager(store); timer.bind_actions(tools,routines)
   item=timer.create(10,'pasta'); bind={'type':'action','name':'desktop_open_app','params':{'application':'firefox'}}
   with self.assertRaises(ValueError): timer.associate(item['id'],bind)
   timer.associate(item['id'],bind,confirmed=True); timer._expire(item['id']); timer._expire(item['id'])
   await timer._run_expiry_action(item['id']); await timer._run_expiry_action(item['id'])
   self.assertEqual(len(tools.calls),1); self.assertEqual(timer.get(item['id'])['action_status'],'completed')
   self.assertEqual(len(store.notifications()),1)
   with store.db() as db: db.execute("UPDATE timers SET action_status='running' WHERE id=?",(item['id'],))
   restored=TimerManager(store); restored.bind_actions(tools,routines)
   self.assertEqual(restored.get(item['id'])['action_status'],'interrupted')
   await restored._run_expiry_action(item['id']); self.assertEqual(len(tools.calls),1)
   await timer.close(); await restored.close(); await routines.close()
 async def test_disallowed_actions(self):
  with tempfile.TemporaryDirectory() as d:
   tools=FakeTools(); routines=RoutineManager(Path(d)/'r.db',tools); timer=TimerManager(Store(Path(d)/'p.db')); timer.bind_actions(tools,routines)
   item=timer.create(10)
   with self.assertRaises(ValueError): timer.associate(item['id'],{'type':'action','name':'shell','params':{}},confirmed=True)
   with self.assertRaises(ValueError): timer.associate(item['id'],{'type':'action','name':'desktop_open_app','params':{'application':'evil'}},confirmed=True)
   await timer.close(); await routines.close()
if __name__=='__main__': unittest.main()
