import asyncio
import json
from pathlib import Path
import tempfile
import unittest
from vision.camera import LatestFrame
from vision.gesture_filter import GestureFilter
from vision.presence_manager import PresenceManager
from vision.events import VisionEventType
from actions.action_manager import ActionManager, load_bindings
from actions.local_executor import NeoExecutor, LocalExecutor


class Filters(unittest.TestCase):
    def test_hold_once_and_release(self):
        f=GestureFilter()
        for t in (0,.1,.2,.3): self.assertFalse(f.update(t,'Open_Palm',.95,True).confirmed)
        self.assertTrue(f.update(.41,'Open_Palm',.95,True).confirmed)
        self.assertFalse(f.update(.6,'Closed_Fist',.95,True).confirmed)
        for t in (.7,.8,.9,1.): f.update(t,'None',0,False)
        for t in (1.5,1.8,2.): result=f.update(t,'Closed_Fist',.95,True)
        self.assertTrue(result.confirmed)
    def test_confidence_and_gap(self):
        f=GestureFilter()
        f.update(0,'Victory',.95,True)
        self.assertFalse(f.update(.4,'Victory',.5,True).confirmed)
        self.assertFalse(f.update(1,'Victory',.95,True).confirmed)
        self.assertFalse(f.update(2,'Victory',.95,True).confirmed)
    def test_switch_hand_resets_candidate(self):
        f=GestureFilter()
        f.update(0,'Victory',.99,True,'Left')
        self.assertFalse(f.update(.4,'Victory',.99,True,'Right').confirmed)
    def test_presence_debounce(self):
        p=PresenceManager(1,2)
        for t in (0,.5): self.assertIsNone(p.update(t,True))
        self.assertEqual(p.update(1,True),'PRESENT')
        for t in (1.5,2,2.5,3): self.assertIsNone(p.update(t,False))
        self.assertEqual(p.update(3.5,False),'ABSENT')
    def test_latest_frame(self):
        f=LatestFrame(); f.publish('old'); f.publish('new')
        self.assertEqual(f.get()[2],'new'); self.assertIsNone(f.get(2,.001))
    def test_json(self):
        self.assertTrue(load_bindings('config/gesture_actions.json')['Open_Palm']['enabled'])
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'invalid.json'
            p.write_text(json.dumps({'Victory':{'enabled':True,'action':'open_application','target':'local','parameters':{'application':'sh -c ls'}}}))
            with self.assertRaises(ValueError): load_bindings(p)


class Actions(unittest.IsolatedAsyncioTestCase):
    async def test_gesture_flow(self):
        from core.event_bus import EventBus
        from core.events import Event, EventType
        bus=EventBus(); called=[]
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        bindings=Path(tmp.name)/'bindings.json'
        bindings.write_text(json.dumps({'Open_Palm': {'enabled': True, 'action': 'activate_microphone', 'target': 'neo', 'parameters': {}}}))
        mgr=ActionManager(bus,bindings,{'neo':NeoExecutor(called.append)})
        results=bus.subscribe(VisionEventType.ACTION_RESULT)
        await mgr.start()
        async def gesture():
            await bus.publish(Event(EventType.GESTURE_DETECTED,'VISION',{'gesture':'Open_Palm','confirmed':True}))
            await asyncio.sleep(.01)
        try:
            await gesture(); self.assertEqual(called,[])
            await bus.publish(Event(VisionEventType.PRESENCE_CHANGED,'VISION',{'state':'PRESENT'}))
            await asyncio.sleep(.01); mgr.arm()
            await gesture()
            self.assertEqual(called,['/mic'])
            result=await asyncio.wait_for(results.get(),1); self.assertTrue(result.payload['ok'])
            await bus.publish(Event(VisionEventType.PRESENCE_CHANGED,'VISION',{'state':'ABSENT'}))
            await asyncio.sleep(.01); await gesture()
            self.assertEqual(called,['/mic']); self.assertFalse(mgr.enabled)
        finally:
            await mgr.stop(); bus.close()
    async def test_reject_arbitrary_commands(self):
        with self.assertRaises(ValueError): await LocalExecutor().execute('open_application',{'application':'bash'})
    async def test_internal_interrupt(self):
        called=[]; await NeoExecutor(called.append).execute('interrupt',{})
        self.assertEqual(called,['/stop'])
