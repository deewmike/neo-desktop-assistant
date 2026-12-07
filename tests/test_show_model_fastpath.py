import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock

from core.events import EventType
from core.orchestrator import Orchestrator
from core.router import Route
from providers.base_provider import ToolCall, ToolCalls, TextDelta
from rendering.catalog import Catalog
from rendering.render_manager import RenderManager
from rendering.tools import register_render_tools
from rendering.show_model_tool import select_model
from tools.tool_manager import ToolManager, Tool

class Bus:
    def __init__(self): self.events = []
    async def publish(self, event): self.events.append(event)

class AI:
    def __init__(self, scripts): self.scripts = list(scripts); self.requests = []
    async def stream(self, messages, schemas, preferred=None):
        self.requests.append((list(messages), list(schemas)))
        for item in self.scripts.pop(0): yield 'groq', item

class Context:
    def __init__(self): self.commits = []
    async def prepare_messages(self, session, question):
        return [{'role':'user','content':question}]
    def commit(self, *args): self.commits.append(args)

def call(name, args, cid='call-1'):
    return ToolCall(cid, name, json.dumps(args))

class FastPathTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temp = tempfile.TemporaryDirectory(); self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        entries = []
        for ident, name, tags in [('sofa','Sofa',['furniture']), ('chair','Chair',['furniture','sofa']), ('sofa_double','Sofa Double',['furniture']), ('fir','Fir Tree',['nature'])]:
            file = ident+'.glb'; (root/file).write_bytes(b'test placeholder, not a renderable GLB')
            entries.append(dict(id=ident,name=name,tags=tags,file=file,license='CC0',source='test'))
        (root/'catalog.json').write_text(json.dumps(entries))
        self.manager = RenderManager(Catalog(root)); self.manager.open_browser = AsyncMock()
        self.bus = Bus(); self.context = Context()
        self.settings = SimpleNamespace(request_timeout=5,max_tool_rounds=3)

    async def run_turn(self, scripts, question='Test'):
        ai = AI(scripts); tools = ToolManager(self.settings, self.bus, ai)
        self.addAsyncCleanup(tools.close)
        register_render_tools(tools,self.manager,8765)
        orch = Orchestrator(self.bus,ai,tools,self.context,self.settings)
        await orch._run('r1','test',question)
        completed = [e.payload for e in self.bus.events if e.type==EventType.LLM_COMPLETED][-1]
        return ai,completed

    async def test_native_formula_and_explained_chart_use_only_the_rounds_needed(self):
        formula = call('render_visual', {'kind': 'formula', 'description': '{"source":"E=mc^2"}'})
        ai, result = await self.run_turn([[ToolCalls((formula,))]], 'Visualizza la formula E=mc^2.')
        self.assertIn('Formula pronta', result['text'])
        self.assertEqual(len(ai.requests), 1)
        self.assertEqual(self.manager.document.source, 'E=mc^2')
        chart = call('render_visual', {'kind': 'chart', 'description': '{"chart_type":"bar","series":[{"name":"AB","x":["A","B"],"y":[2,4]}]}'})
        ai, result = await self.run_turn([[ToolCalls((chart,))], [TextDelta('B vale il doppio di A.')]],
                                         'Crea un grafico a barre con A uguale a 2 e B uguale a 4 e poi spiegami che cosa mostra.')
        self.assertEqual(len(ai.requests), 2)
        self.assertEqual(ai.requests[1][1], [])
        self.assertEqual(self.manager.document.series[0].y, [2, 4])
        self.assertIn('doppio', result['text'])

    def test_select_names_over_category_tags(self):
        self.assertEqual(select_model(self.manager.catalog,'divano')['id'],'sofa')
        self.assertEqual(select_model(self.manager.catalog,'albero di abete')['id'],'fir')
        self.assertEqual(select_model(self.manager.catalog,'double sofa')['id'],'sofa_double')
        self.assertIsNone(select_model(self.manager.catalog,'elephant'))
        self.assertIsNone(select_model(self.manager.catalog,'furniture'))

    async def test_one_call_and_completion(self):
        ai,result=await self.run_turn([[ToolCalls((call('show_model',{'query':'sofa','spin':'yes'}),))]])
        self.assertEqual(len(ai.requests),1); self.assertEqual(result['status'],'ok')
        self.assertEqual(self.manager.snapshot()['document']['objects'][0]['asset_url'],'/models/sofa.glb')
        self.assertEqual(self.manager.document.objects[0].spin,0.6)
        self.assertEqual(self.manager.revision,1)
        self.manager.open_browser.assert_awaited_once_with(8765)
        self.assertEqual(self.context.commits[0][-1],result['text'])
        self.assertTrue(any(e.type==EventType.LLM_TOKEN and e.payload['text']==result['text'] for e in self.bus.events))
        self.assertTrue(any(e.type==EventType.ROUTE_SELECTED and e.payload['route']=='VISUAL' for e in self.bus.events))

    async def test_missing_model_one_call_no_scene_change(self):
        ai,result=await self.run_turn([[ToolCalls((call('show_model',{'query':'elephant'}),))]])
        self.assertEqual(len(ai.requests),1); self.assertEqual(result['status'],'ok')
        self.assertIn('Non ho trovato',result['text']); self.assertEqual(self.manager.revision,0)
        self.manager.open_browser.assert_not_awaited()

    async def test_invalid_args_one_call(self):
        ai,result=await self.run_turn([[ToolCalls((call('show_model',{'query':'sofa','spin':True}),))]])
        self.assertEqual(len(ai.requests),1); self.assertEqual(result['status'],'ok')
        self.assertIn('Non sono riuscita',result['text']); self.assertEqual(self.manager.revision,0)

    async def test_procedural_render_unchanged(self):
        args={'kind':'3d','description':json.dumps({'title':'Cubo rosso','objects':[{'id':'cube','geometry':'box','color':'#ff0000'}]})}
        ai,result=await self.run_turn([[ToolCalls((call('render_visual',args),))],[TextDelta('Cubo pronto.')]])
        self.assertEqual(len(ai.requests),2); self.assertEqual(result['text'],'Cubo pronto.')
        self.assertEqual(self.manager.document.objects[0].geometry,'box')

    async def test_multiple_calls_not_short_circuited(self):
        ai,result=await self.run_turn([[ToolCalls((call('show_model',{'query':'sofa'}),call('render_state',{},'call-2')))],[TextDelta('Scena pronta.')]])
        self.assertEqual(len(ai.requests),2); self.assertEqual(result['text'],'Scena pronta.')
        self.assertEqual(sum(e.type==EventType.TOOL_RESULT for e in self.bus.events),2)

if __name__=='__main__': unittest.main()
