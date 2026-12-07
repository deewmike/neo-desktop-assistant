import asyncio, tempfile, unittest
from pathlib import Path
from productivity.store import Store
from timers.manager import TimerManager
class Tests(unittest.IsolatedAsyncioTestCase):
 async def test_persistence_pause_expiry_and_no_duplicate(self):
  with tempfile.TemporaryDirectory() as d:
   wall=[1000.]; mono=[10.]
   s=Store(Path(d)/'data.db'); m=TimerManager(s,wall=lambda:wall[0],monotonic=lambda:mono[0])
   t=m.create(20,'pasta','Controlla la pasta'); mono[0]+=5
   self.assertAlmostEqual(m.get(t['id'])['remaining'],15)
   m.change(t['id'],'pause'); mono[0]+=100; self.assertEqual(m.get(t['id'])['remaining'],15)
   m.change(t['id'],'resume'); wall[0]+=16
   recovered=TimerManager(s,wall=lambda:wall[0],monotonic=lambda:mono[0]); recovered._expire(t['id']); recovered._expire(t['id'])
   self.assertEqual(len(s.notifications()),1); self.assertEqual(recovered.get(t['id'])['status'],'expired')
   recovered.change(t['id'],'snooze',5); self.assertEqual(recovered.get(t['id'])['status'],'running')
if __name__=='__main__': unittest.main()
