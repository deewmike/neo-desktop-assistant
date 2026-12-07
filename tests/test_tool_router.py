import os
import unittest
from unittest.mock import patch
import numpy as np
from core.tool_router import classify_intent, select_tool_schemas
from memory.embeddings import E5Encoder, E5BaseRouterEncoder


class ToolRouterTests(unittest.TestCase):
    def setUp(self):
        self.schemas = [
            {'function': {'name': 'agenda_create'}},
            {'function': {'name': 'desktop_open'}},
            {'function': {'name': 'timer_create'}},
        ]
        self.encoder = object()

    def classify(self, scores, env=None):
        # Domains available in this fixture: conversation, basic, calendar, desktop.
        with patch.dict(os.environ, env or {}, clear=True), patch(
                'core.tool_router.score_domains', return_value=np.array(scores)):
            return classify_intent('Una richiesta', self.schemas, self.encoder)

    def test_selects_clear_match_with_calibrated_margin(self):
        self.assertEqual(self.classify([.79, .78, .85, .81]), 'calendar')

    def test_ambiguous_match_keeps_full_catalog(self):
        self.assertIsNone(self.classify([.79, .78, .85, .83]))
        self.assertEqual(select_tool_schemas(self.schemas, None), self.schemas)

    def test_user_can_request_stricter_margin(self):
        self.assertIsNone(self.classify([.79, .78, .85, .81],
                                        {'NEO_TOOL_ROUTER_TOLERANCE': '.06'}))

    def test_normalizes_only_the_end_of_each_query_before_scoring(self):
        cases = {
            '  Avvia VS Code !  ': 'avvia vs code',
            'CHE IMPEGNI HO ALLE 8.30?!': 'che impegni ho alle 8.30',
            'Apri notes.md。': 'apri notes.md',
            'Spiegami v3.2…': 'spiegami v3.2',
        }
        with patch.dict(os.environ, {}, clear=True), patch(
                'core.tool_router.score_domains', return_value=np.array([.79, .78, .85, .81])) as score:
            for question, query in cases.items():
                self.assertEqual(classify_intent(question, self.schemas, self.encoder), 'calendar')
                self.assertEqual(score.call_args.args[0], query)
            self.assertIsNone(classify_intent('?!…', self.schemas, self.encoder))
            self.assertEqual(score.call_count, len(cases))

    def test_dispatcher_loads_its_own_model_not_memory_model(self):
        env = {'NEO_MEMORY_MODEL_DIR': '/example/memory-small', 'NEO_MEMORY_THREADS': '9'}
        scores = np.array([.79, .78, .85, .81])
        with patch.dict(os.environ, env, clear=True), patch(
                'core.tool_router._load_encoder', return_value=self.encoder) as load, patch(
                'core.tool_router.score_domains', return_value=scores):
            self.assertEqual(classify_intent('Una richiesta', self.schemas), 'calendar')
        self.assertEqual(load.call_args.args[0].name, 'e5-base')
        self.assertEqual(load.call_args.args[1], 2)

    def test_missing_router_model_falls_back_to_full_catalog(self):
        with patch.dict(os.environ, {}, clear=True), patch(
                'core.tool_router._load_encoder', side_effect=FileNotFoundError), self.assertLogs(
                'core.tool_router', level='WARNING'):
            intent = classify_intent('Una richiesta', self.schemas)
        self.assertIsNone(intent)
        self.assertEqual(select_tool_schemas(self.schemas, intent), self.schemas)

    def test_encoder_dimensions_are_separate(self):
        class Tokenizer:
            def encode(self, text):
                class Item:
                    ids = [1, 2]
                    attention_mask = [1, 1]
                    type_ids = [0, 0]
                return Item()
        class Session:
            def __init__(self, dimensions): self.dimensions = dimensions
            def get_inputs(self):
                class Input: name = 'input_ids'
                return [Input()]
            def run(self, *args):
                return [np.ones((1, 2, self.dimensions), dtype=np.float32)]
        for factory, dimension in ((E5Encoder, 384), (E5BaseRouterEncoder, 768)):
            encoder = factory.__new__(factory)
            encoder.tokenizer, encoder.session = Tokenizer(), Session(dimension)
            self.assertEqual(encoder.encode('prova').shape, (dimension,))
            encoder.session = Session(768 if dimension == 384 else 384)
            with self.assertRaises(ValueError):
                encoder.encode('prova')
        self.assertNotEqual(E5Encoder.model_id, E5BaseRouterEncoder.model_id)

    def test_unrelated_tools_remain_available(self):
        self.assertEqual([x['function']['name'] for x in select_tool_schemas(self.schemas, 'calendar')],
                         ['agenda_create', 'timer_create'])


if __name__ == '__main__':
    unittest.main()
