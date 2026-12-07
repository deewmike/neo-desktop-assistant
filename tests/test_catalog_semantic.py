import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

import numpy as np

from rendering.catalog import Catalog
from rendering.show_model_tool import select_model


class FakeEncoder:
    model_id = 'test-e5'
    passages = []

    def __init__(self, path, threads):
        pass

    def encode(self, text, query=False):
        vector = np.zeros(384, dtype=np.float32)
        if not query:
            self.passages.append(text)
        vector[0 if 'Sofa' in text or text == 'seduta imbottita' else 1 if 'Chair' in text else 2] = 1
        return vector


class CatalogSemanticTests(unittest.TestCase):
    def test_local_search_and_incremental_cache(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            db = root / 'catalog.sqlite3'
            for file in ('model.onnx', 'tokenizer.json', 'sofa.glb', 'chair.glb'):
                (root / file).touch()

            def write_catalog(*models):
                (root / 'catalog.json').write_text(json.dumps(models))

            sofa = dict(id='sofa', name='Sofa', file='sofa.glb')
            chair = dict(id='chair', name='Chair', file='chair.glb')
            write_catalog(sofa, chair)
            FakeEncoder.passages.clear()
            with patch.dict('os.environ', {'NEO_MEMORY_MODEL_DIR': str(root)}), patch(
                'memory.embeddings.E5Encoder', FakeEncoder
            ):
                catalog = Catalog(root, semantic_db=db)
                self.assertEqual(select_model(catalog, 'divano')['id'], 'sofa')
                self.assertFalse(db.exists())
                self.assertEqual(select_model(catalog, 'seduta imbottita')['id'], 'sofa')
                self.assertEqual(len(FakeEncoder.passages), 2)
                catalog = Catalog(root, semantic_db=db)
                self.assertEqual(catalog.search('seduta imbottita')[0]['id'], 'sofa')
                self.assertEqual(len(FakeEncoder.passages), 2)

                write_catalog(dict(sofa, description='Modern'))
                catalog.reload()
                self.assertIsNone(select_model(catalog, 'astronave invisibile'))
                self.assertEqual(len(FakeEncoder.passages), 3)
                with sqlite3.connect(db) as conn:
                    self.assertEqual(conn.execute('SELECT COUNT(*) FROM catalog_vectors').fetchone()[0], 1)

    def test_kenney_suburban_alias_is_scoped_to_buildings(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            pack = root / 'kenney/packs/city-kit-suburban'
            pack.mkdir(parents=True)
            models = []
            for ident, name in [('building-type-a', 'Building Type A'), ('fence', 'Fence')]:
                (pack / f'{ident}.glb').touch()
                models.append(dict(id=ident, name=name, file=f'{ident}.glb'))
            (pack / 'catalog.json').write_text(json.dumps(models))
            catalog = Catalog(root)
            for query in ('house', 'casa'):
                self.assertEqual([x['id'] for x in catalog.search(query)], ['building-type-a'])
