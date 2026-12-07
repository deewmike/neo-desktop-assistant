import json
import unittest
from unittest.mock import AsyncMock
from core.ai_manager import AIManager
from core.orchestrator import Orchestrator
from core.events import EventType
from config.settings import Settings
from providers.base_provider import ToolCalls, TextDelta, ProviderError
from rendering.tools import register_render_tools
from rendering.show_scene_tool import show_scene,parse_objects
from tools.tool_manager import ToolManager
from tests import test_show_model_fastpath as v2
from tests.test_show_model_fastpath import AI, call

class SceneTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        await v2.FastPathTests.asyncSetUp(self)
        self.manager.catalog.items['house'] = {'id':'house','name':'House','tags':[],'description':'','file':'house.glb','license':'CC0','source':'test'}

    async def visual_turn(self,question,scripts):
        ai=AI(scripts)
        ai.visual_requests=[]
        async def visual_stream(messages,schemas,preferred=None):
            ai.visual_requests.append((list(messages),list(schemas)))
            async for event in ai.stream(messages,schemas,preferred): yield event
        ai.stream_visual=visual_stream
        tools=ToolManager(self.settings,self.bus,ai); self.addAsyncCleanup(tools.close)
        register_render_tools(tools,self.manager,8765)
        orch=Orchestrator(self.bus,ai,tools,self.context,self.settings)
        await orch._run('r1','test',question)
        return ai,[e.payload for e in self.bus.events if e.type==EventType.LLM_COMPLETED][-1]

    async def test_scene_single_call_filter(self):
        c=call('show_scene',{'objects':json.dumps([{'query':'house'},{'query':'tree'}])})
        ai,result=await self.visual_turn('mostrami un albero con una casa in 3d',[[ToolCalls((c,))]])
        self.assertEqual(len(ai.requests),1); self.assertEqual(len(ai.visual_requests),1)
        messages,schemas=ai.requests[0]
        self.assertEqual(len(messages),2)
        self.assertEqual({s['function']['name'] for s in schemas},{'show_model','show_scene','render_visual','search_models','render_state','edit_visual'})
        self.assertEqual(result['status'],'ok'); self.assertIn('2 oggetti',result['text'])
        self.assertEqual([o.asset_id for o in self.manager.document.objects],['house','fir'])
        self.assertNotEqual(self.manager.document.objects[0].position,self.manager.document.objects[1].position)
        self.assertEqual(self.context.commits[0][-1],result['text'])
        self.manager.open_browser.assert_awaited_once()

    async def test_missing_atomic(self):
        await show_scene(self.manager,8765,'[{"query":"house"}]')
        prev=self.manager.snapshot()
        result=await show_scene(self.manager,8765,'[{"query":"house"},{"query":"elephant"}]')
        self.assertFalse(result['ok']); self.assertEqual(result['missing'],['elephant']); self.assertEqual(prev,self.manager.snapshot())

    async def test_copies_and_spin(self):
        result=await show_scene(self.manager,8765,'[{"query":"sofa","count":5,"spin":true}]')
        self.assertTrue(result['ok']); objs=self.manager.document.objects
        self.assertEqual(len(objs),5); self.assertEqual(len({o.position for o in objs}),5)
        self.assertTrue(all(o.spin==.6 for o in objs))

    def test_validate(self):
        for bad in ['{}','[]','[{"query":"sofa","count":true}]','[{"query":"sofa","size":NaN}]','[{"query":"sofa","count":25}]','[{"query":"sofa","spin":"yes"}]']:
            with self.subTest(bad=bad), self.assertRaises(ValueError): parse_objects(bad)

    async def test_mixed_full_tools(self):
        ai,result=await self.visual_turn('mostrami una casa in 3d e leggi le email',[[TextDelta('Risposta.')]])
        self.assertEqual(result['status'],'ok'); self.assertEqual(len(ai.visual_requests),0)
        self.assertIn('get_current_time',{s['function']['name'] for s in ai.requests[0][1]})

    async def test_procedural_filtered(self):
        c=call('render_visual',{'kind':'3d','description':'{"objects":[{"id":"cube","geometry":"box","color":"#ff0000"}]}'})
        ai,result=await self.visual_turn('genera un cubo rosso',[[ToolCalls((c,))],[TextDelta('Cubo pronto.')]])
        self.assertEqual(result['status'],'ok'); self.assertEqual(len(ai.visual_requests),2)
        self.assertEqual(self.manager.document.objects[0].geometry,'box')

    async def test_unadvertised_tool_not_executed(self):
        c=call('get_current_time',{'timezone':'Europe/Rome'})
        ai,result=await self.visual_turn('mostrami un divano in 3d',[[ToolCalls((c,))],[TextDelta('Non disponibile.')]])
        payload=next(e.payload['result'] for e in self.bus.events if e.type==EventType.TOOL_RESULT)
        self.assertFalse(payload['ok']); self.assertIn('non disponibile',payload['error'])

class FakeProvider:
    def __init__(self,name,script): self.name=name;self.script=script;self.calls=0
    async def stream(self,messages,tools):
        self.calls+=1
        for x in self.script:
            if isinstance(x,Exception): raise x
            yield x
    async def close(self): pass

class ProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_default_model_separate(self):
        ai=AIManager(Settings(gemini_model='gemini-3.8-flash',ollama_enabled=False))
        self.addAsyncCleanup(ai.close)
        self.assertEqual(ai.primary.model,'gemini-3.8-flash')
        self.assertEqual(ai.visual.model,'gemini-3.8-flash')
        self.assertIsNot(ai.visual, ai.primary)
        self.assertEqual(ai.visual.max_tokens,1536)

    async def test_429_fallback_and_general_untouched(self):
        p=FakeProvider('groq',[TextDelta('General')]); v=FakeProvider('groq',[ProviderError('429',retryable=True)]); f=FakeProvider('ollama',[TextDelta('Local')])
        ai=AIManager(Settings(),primary=p,visual=v,fallback=f,specialist=p)
        self.addAsyncCleanup(ai.close)
        result=[x async for x in ai.stream_visual([],[])]
        self.assertEqual(result[0][0],'ollama'); self.assertGreater(ai.visual_offline_until,0); self.assertEqual(ai.offline_until,0)
        result=[x async for x in ai.stream([],[])]
        self.assertEqual(result[0][1].text,'General'); self.assertEqual(p.calls,1)
