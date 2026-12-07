"""Offline E5 routing benchmark: python -m benchmarks.benchmark_tool_router.

Uses no credentials, services, persistent stores or installed-model downloads.
The comparison assumes default thresholds, two ONNX threads and all domains.
"""
import argparse
import json
import os
from pathlib import Path
import statistics
import time
from unittest.mock import patch
from core.tool_router import classify_intent, PREFIXES
from memory.embeddings import E5Encoder, E5BaseRouterEncoder

CASES = Path(__file__).parent / 'fixtures' / 'tool_router_benchmark.json'
MODELS = Path(__file__).resolve().parents[1] / 'models' / 'embeddings'
SCHEMAS = [{'function': {'name': prefixes[0] + 'test'}} for prefixes in PREFIXES.values()]


def run(cases, encoder, tolerance):
    rows = []
    overrides = {'NEO_TOOL_ROUTER_THRESHOLD': '.68', 'NEO_TOOL_ROUTER_TOLERANCE': str(tolerance),
                 'NEO_INTENT_ROUTER_TOLERANCE': '.025'}
    with patch.dict(os.environ, overrides):
        for case in cases:
            start = time.perf_counter()
            got = classify_intent(case['text'], SCHEMAS, encoder)
            rows.append((case, got, (time.perf_counter() - start) * 1000))
    good = sum(got is not None and got == row['expected'] for row, got, _ in rows)
    wrong = sum(got is not None and got != row['expected'] for row, got, _ in rows)
    missed = sum(got is None and row['expected'] is not None for row, got, _ in rows)
    abstained = sum(got is None for _, got, _ in rows)
    return {'correct': good, 'wrong': wrong, 'abstained': abstained, 'missed_known': missed,
            'median_ms': round(statistics.median(ms for _, _, ms in rows), 2),
            'errors': [{'text': row['text'], 'expected': row['expected'], 'predicted': got}
                       for row, got, _ in rows if got is not None and got != row['expected']]}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--model', choices=('base', 'small'), default='base')
    args = parser.parse_args()
    data = json.loads(CASES.read_text())
    start = time.perf_counter()
    factory = E5BaseRouterEncoder if args.model == 'base' else E5Encoder
    encoder = factory(MODELS / ('e5-' + args.model), 2)
    load = time.perf_counter() - start
    start = time.perf_counter()
    with patch.dict(os.environ, {'NEO_TOOL_ROUTER_THRESHOLD': '.68',
                                'NEO_TOOL_ROUTER_TOLERANCE': '.06',
                                'NEO_INTENT_ROUTER_TOLERANCE': '.025'}):
        classify_intent('Riscaldamento iniziale', SCHEMAS, encoder)
    cold = time.perf_counter() - start
    out = {'model': args.model, 'model_load_s': round(load, 3), 'first_routing_s': round(cold, 3)}
    for name in ('calibration', 'control'):
        out[name] = {'known': sum(x['expected'] is not None for x in data[name]),
                     'unknown': sum(x['expected'] is None for x in data[name]),
                     'old_margin_006': run(data[name], encoder, .06),
                     'new_margin_003': run(data[name], encoder, .03)}
    print(json.dumps(out, ensure_ascii=False, indent=2))


if __name__ == '__main__': main()
