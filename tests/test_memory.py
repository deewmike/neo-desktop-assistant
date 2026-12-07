import tempfile, unittest, asyncio
from pathlib import Path
from dataclasses import replace
from unittest.mock import patch
import numpy as np
from config.memory_settings import MemorySettings
from memory.memory_manager import MemoryManager
from memory.context import MemoryContext
from memory.extractor import allowed

class FakeEncoder:
    model_id='fake-test'
    def __init__(self,*args): pass
    def encode(self,text,query=False):
        text=text.lower()
        return np.array([1.,0.] if any(x in text for x in ('rover','robottino','esp32')) else [0.,1.],dtype=np.float32)

class MemoryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.s=MemorySettings(db=str(Path(self.tmp.name)/'mem.db'),cloud_context=True)
        self.m=MemoryManager(self.s,FakeEncoder); await self.m.start()
    async def asyncTearDown(self):
        await self.m.close(); self.tmp.cleanup()
    async def test_persistence(self):
        await self.m.save('Uso un rover ESP32')
        second=MemoryManager(self.s,FakeEncoder); await second.start()
        try: self.assertEqual(len(await second.list()),1)
        finally: await second.close()
    async def test_semantic(self):
        await self.m.save('Uso un rover ESP32'); await self.m.save('Mi piace il mare')
        self.assertEqual((await self.m.search('robottino'))[0]['content'],'Uso un rover ESP32')
    async def test_lexical(self):
        await self.m.save('Progetto ESP32'); self.assertTrue(await self.m.search('ESP32'))
    async def test_duplicate(self):
        a=await self.m.save('Progetto ESP32'); b=await self.m.save('progetto esp32'); self.assertEqual(a,b); self.assertEqual(len(await self.m.list()),1)
    async def test_update_delete(self):
        mid=await self.m.save('Progetto ESP32'); self.assertTrue(await self.m.update(mid,'Progetto rover'))
        self.assertTrue(await self.m.delete(mid)); self.assertEqual(await self.m.list(),[])
        self.assertIsNone(await self.m.save('Progetto rover','project','automatic',False))
    async def test_context(self):
        await self.m.save('Uso un rover ESP32'); c=MemoryContext(10,self.m)
        self.assertIn('Uso un rover', (await c.prepare_messages('cli','robottino'))[0]['content'])
        self.assertEqual(c.messages('cli','robottino')[-1]['content'],'robottino')
    async def test_cloud_opt_out(self):
        await self.m.save('Uso un rover ESP32'); self.m.s=replace(self.s,cloud_context=False)
        c=MemoryContext(10,self.m); self.assertNotIn('Uso un rover',(await c.prepare_messages('cli','robottino'))[0]['content'])
    async def test_background(self):
        self.m.s=replace(self.s,auto_save=True,archive=True)
        with patch('memory.memory_manager.extract',return_value=[('Uso un rover ESP32','project')]) as ex:
            self.m.after_turn('cli','Ho un rover','Ottimo'); await asyncio.wait_for(self.m.queue.join(),2)
            self.assertEqual(len(await self.m.list()),1); ex.assert_awaited_once()
            self.assertEqual(await self.m.run(lambda:self.m.db.db.execute('SELECT count(*) FROM conversations').fetchone()[0]),1)
    async def test_block_secret(self):
        self.assertFalse(allowed('password: 12345'))
        with self.assertRaises(ValueError): await self.m.save('password: 12345')
    async def test_token_budget(self):
        self.m.s=replace(self.s,max_tokens=64)
        await self.m.save('rover '+ 'a'*400); self.assertEqual(await self.m.search('rover'),[])
    async def test_fts_fallback(self):
        self.m.encoder=None; await self.m.save('Progetto ESP32'); self.assertTrue(await self.m.search('ESP32'))
