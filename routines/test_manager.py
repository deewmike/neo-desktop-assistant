import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from core.router import Route
from tools.tool_manager import Tool
from routines.manager import RoutineManager

class FakeTools:
    def __init__(self):
        self.tools={'desktop_open_app': Tool('desktop_open_app',Route.ACTION,'Apri app',{'application':{'type':'string','enum':['firefox','vscode']}},['application'],None)}
        self.calls=[]; self.gate=None; self.fail=set()
    async def execute(self,call,*args,**kwargs):
        app=json.loads(call.arguments)['application']; self.calls.append(app)
        if self.gate: await self.gate.wait()
        return {'ok':False,'error':'failed'} if app in self.fail else {'ok':True}

class RoutineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory(); self.path=Path(self.tmp.name)/'r.sqlite'; self.tools=FakeTools(); self.m=RoutineManager(self.path,self.tools)
    async def asyncTearDown(self):
        await self.m.close(); self.tmp.cleanup()
    def data(self,**changes):
        return {'name':'Studio','triggers':['inizia studio'],'actions':[{'action':'desktop_open_app','params':{'application':'firefox'}},{'action':'desktop_open_app','params':{'application':'vscode'}}],'error_policy':'stop',**changes}
    async def finish(self):
        await asyncio.gather(*(task for _,task in list(self.m.tasks.values())), return_exceptions=True)
    async def test_crud_persistence_conflicts(self):
        r=self.m.save(self.data()); self.assertEqual(RoutineManager(self.path,self.tools).get(r['id'])['name'],'Studio')
        r['name']='Lezione'; self.m.save(r,r['id']); self.assertEqual(self.m.get(r['id'])['name'],'Lezione')
        with self.assertRaises(ValueError): self.m.save(self.data(name='Altro'))
        copy=self.m.duplicate(r['id']); self.assertNotEqual(copy['id'],r['id'])
        self.m.delete(r['id']); self.assertIsNone(self.m.get(r['id']))
    async def test_match_and_non_activation(self):
        self.m.save(self.data())
        self.assertEqual(self.m.match('INIZIA STUDIO!')['kind'],'exact')
        self.assertEqual(self.m.match('inizia studo')['kind'],'approximate')
        for text in ['non iniziare studio','che cos’è inizia studio?','"inizia studio"']:
            self.assertEqual(self.m.match(text)['kind'],'none')
        self.m.save(self.data(name='Seconda',triggers=['inizia studia']))
        self.assertEqual(self.m.match('inizia studi')['kind'],'ambiguous')
    async def test_invalid_action(self):
        with self.assertRaises(ValueError): self.m.save(self.data(actions=[{'action':'shell','params':{}}]))
        with self.assertRaises(ValueError): self.m.save(self.data(actions=[{'action':'desktop_open_app','params':{'application':'unknown'}}]))
    async def test_order_and_stop_continue(self):
        self.tools.fail={'firefox'}; r=self.m.save(self.data()); await self.m.start(r['id']); await self.finish()
        self.assertEqual(self.tools.calls,['firefox']); self.assertEqual(self.m.executions()[0]['status'],'failed')
        self.tools.calls.clear(); r['error_policy']='continue'; self.m.save(r,r['id']); await self.m.start(r['id']); await self.finish()
        self.assertEqual(self.tools.calls,['firefox','vscode']); self.assertEqual(self.m.executions()[0]['status'],'failed')
    async def test_duplicate_cancel_and_interrupted(self):
        r=self.m.save(self.data()); self.tools.gate=asyncio.Event(); run=await self.m.start(r['id'])
        with self.assertRaises(ValueError): await self.m.start(r['id'])
        self.assertTrue(self.m.cancel(run)); await self.finish(); await asyncio.sleep(0)
        self.assertEqual(self.m.executions()[0]['status'],'cancelled')
        with self.m._connect() as db: db.execute("UPDATE executions SET status='running' WHERE id=?",(run,))
        recovered=RoutineManager(self.path,self.tools); self.assertEqual(recovered.executions()[0]['status'],'interrupted')
