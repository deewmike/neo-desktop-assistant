import asyncio
import json
from pathlib import Path
import time

from actions.local_executor import APPLICATIONS
from vision.events import VisionEventType
from vision.gesture_filter import GESTURES


def load_bindings(path):
    raw = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(raw,dict): raise ValueError('Il JSON deve essere un oggetto')
    for gesture, binding in raw.items():
        if gesture not in GESTURES or not isinstance(binding,dict): raise ValueError(f'Gesto non valido: {gesture}')
        if set(binding) != {'enabled','action','target','parameters'}: raise ValueError(f'Campi non validi: {gesture}')
        if type(binding['enabled']) is not bool or not isinstance(binding['parameters'],dict): raise ValueError(f'Valori non validi: {gesture}')
        action,target,p = binding['action'],binding['target'],binding['parameters']
        if target == 'neo' and action in ('activate_microphone','interrupt','noop') and not p: continue
        if target == 'local' and action == 'open_application' and set(p)=={'application'} and isinstance(p['application'],str) and p['application'] in APPLICATIONS: continue
        raise ValueError(f'Azione/target non supportati: {gesture}')
    return raw


class ActionManager:
    def __init__(self,bus,path,executors):
        self.bus,self.path,self.executors = bus,path,executors
        self.bindings = load_bindings(path)
        self.enabled = False
        self.presence = 'UNKNOWN'
        self.task = None
        self.armed_at = float('inf')

    def arm(self): self.enabled = True; self.armed_at = time.time()
    def disarm(self): self.enabled = False
    def reload(self):
        self.disarm()
        new = load_bindings(self.path)
        self.bindings = new

    async def start(self):
        from core.events import EventType
        self.subscription = self.bus.subscribe(EventType.GESTURE_DETECTED, VisionEventType.PRESENCE_CHANGED, EventType.WORKER_STOPPED)
        self.task = asyncio.create_task(self.run())

    async def run(self):
        from core.events import Event, EventType
        while True:
            event = await self.subscription.get()
            if event.source != 'VISION': continue
            if event.type == VisionEventType.PRESENCE_CHANGED:
                self.presence = event.payload['state']
                if self.presence != 'PRESENT': self.disarm()
                continue
            if event.type == EventType.WORKER_STOPPED:
                self.presence = 'UNKNOWN'; self.disarm(); continue
            if not (self.enabled and self.presence == 'PRESENT' and event.payload.get('confirmed') is True): continue
            if event.timestamp < self.armed_at or time.time()-event.timestamp > 1: continue
            gesture = event.payload.get('gesture')
            binding = self.bindings.get(gesture)
            if not binding or not binding['enabled']: continue
            result = {'gesture':gesture,'action':binding['action'],'target':binding['target']}
            try:
                details = await asyncio.wait_for(self.executors[binding['target']].execute(binding['action'],binding['parameters']),timeout=3)
                result.update(ok=True,details=details)
            except Exception as exc:
                result.update(ok=False,error=str(exc) or type(exc).__name__)
            await self.bus.publish(Event(VisionEventType.ACTION_RESULT,'ActionManager',result))

    async def stop(self):
        self.disarm()
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task,return_exceptions=True)
            self.bus.unsubscribe(self.subscription)
            self.task = None
