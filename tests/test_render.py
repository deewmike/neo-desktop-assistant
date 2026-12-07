import json, tempfile, unittest
from unittest.mock import patch
from pathlib import Path
from fastapi.testclient import TestClient
from rendering.render_manager import RenderManager
from rendering.catalog import Catalog
from rendering.server import make_app
from rendering.download_library import files_for,safe_relative,validate_gltf

class RenderTests(unittest.TestCase):
    def setUp(self): self.m=RenderManager()
    def scene(self): return {'kind':'3d','objects':[{'id':'one','geometry':'box','color':'#ff0000'}]}
    def test_create_edit(self):
        self.m.apply(self.scene());self.m.edit('update','one',{'color':'#0000ff'});self.assertEqual(self.m.revision,2);self.assertEqual(self.m.document.objects[0].color,'#0000ff')
    def test_invalid_is_atomic(self):
        self.m.apply(self.scene());before=self.m.snapshot()
        with self.assertRaises(ValueError):self.m.edit('update','one',{'size':[0,2,2]})
        self.assertEqual(self.m.snapshot(),before)
    def test_unknown_asset(self):
        with self.assertRaises(ValueError): self.m.apply({'kind':'3d','objects':[{'id':'a','geometry':'asset','asset_id':'../../evil'}]})
    def test_catalog(self):
        self.assertGreaterEqual(len(self.m.catalog.items),11);self.assertEqual(self.m.catalog.search('ingranaggio')[0]['id'],'gear')
        self.m.apply({'kind':'3d','objects':[{'id':'m','geometry':'asset','asset_id':'motor_dc'}]});self.assertTrue(self.m.snapshot()['document']['objects'][0]['asset_url'].endswith('.glb'))
    def test_remove_and_clear(self):
        self.m.apply(self.scene());self.m.edit('add',changes={'id':'two','geometry':'sphere'});self.m.edit('remove','one');self.m.edit('clear');self.assertEqual(self.m.document.kind,'empty')
    def test_chart(self):
        self.m.apply({'kind':'chart','series':[{'name':'f','x':[1,2],'y':[1,4]}]})
        with self.assertRaises(ValueError):self.m.apply({'kind':'chart','series':[{'name':'f','x':[1],'y':[1,4]}]})
    def test_diagram_and_formula(self):
        self.m.apply({'kind':'diagram','source':'flowchart TD\nA --> B'});self.m.apply({'kind':'formula','source':'x^2'})
        with self.assertRaises(ValueError):self.m.apply({'kind':'diagram','source':'%%{init: {}}%%'})
    def test_manifest(self):
        f={'url':'https://dl.polyhaven.org/a.gltf','size':20,'include':{'textures/a.jpg':{'url':'https://dl.polyhaven.org/a.jpg','size':10}}};self.assertEqual(len(files_for(f)),2)
        for bad in ['../bad','https://bad','/bad']:
            with self.assertRaises(ValueError):safe_relative(bad)
        with self.assertRaises(ValueError):files_for({'url':'https://evil.example/a.gltf','size':10})
    def test_gltf_local_dependencies(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/'a.gltf';p.write_text(json.dumps({'buffers':[{'uri':'https://evil.example/a.bin'}]}))
            with self.assertRaises(ValueError):validate_gltf(p)
    def test_productivity_port_config(self):
        with tempfile.TemporaryDirectory() as d, patch.dict('os.environ', {'NEO_PRODUCTIVITY_PORT':'9990'}):
            client = TestClient(make_app(self.m, Path(d)), base_url='http://127.0.0.1:8765')
            self.assertEqual(client.get('/api/config').json()['productivity_port'], 9990)

    def test_http_and_ws(self):
        with tempfile.TemporaryDirectory() as d:
            app=make_app(self.m,Path(d));client=TestClient(app,base_url='http://127.0.0.1:8765')
            self.assertEqual(client.get('/api/state').json()['revision'],0);self.assertEqual(client.get('/api/catalog?q=esp32').status_code,200)
            with client.websocket_connect('ws://127.0.0.1:8765/ws',headers={'origin':'http://127.0.0.1:8765'}) as ws:
                self.assertEqual(ws.receive_json()['revision'],0);self.m.apply(self.scene());self.assertEqual(ws.receive_json()['revision'],1)
if __name__=='__main__':unittest.main()
