"""Measure synthetic Gemini request bodies, offline by default."""
import argparse
import asyncio
import json
import os
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

import httpx
from tokenizers import Tokenizer

from clipboard.tools import ClipboardTools
from config.settings import Settings
from core import context_manager
from core.tool_dispatcher import compact_dispatcher
from core.visual_routing import PROMPT as VISUAL, visual_schemas
from memory.context import MemoryContext
from productivity.tools import PROMPT as AGENDA, register_productivity_tools
from providers.base_provider import ToolCall
from providers.gemini_provider import GeminiProvider
from rendering.tools import PROMPT as RENDER, register_render_tools
from routines.conversation import register_routine_tools
from timers.tools import register_timer_tools
from tools.desktop_tools import register_desktop_tools
from tools.memory_tools import register_memory_tools
from tools.tool_manager import ToolManager


def wire(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))


class SyntheticMemory:
    s = SimpleNamespace(enabled=True, cloud_context=True)

    async def context(self, *args):
        return [{'content': 'Studio algoritmi in Python.', 'category': 'project'},
                {'content': 'Preferisco esempi concreti e spiegazioni brevi.', 'category': 'preference'}]


async def cases(provider):
    manager = ToolManager(Settings(), None, None)
    register_desktop_tools(manager)
    register_render_tools(manager, None, 8765)
    register_timer_tools(manager, None)
    register_routine_tools(manager, None)
    register_productivity_tools(manager, SimpleNamespace(cloud_mail=True), SimpleNamespace())
    memory = SyntheticMemory()
    register_memory_tools(manager, memory)
    context_manager.SYSTEM_PROMPT += '\n' + RENDER + '\n' + AGENDA
    context = MemoryContext(10, memory)
    context.sessions['fixture'].append(('Mi spieghi un ciclo?', 'Esempio:\n```python\nfor x in [1, 2]:\n    print(x)\n```'))
    standard = await context.prepare_messages('fixture', 'Puoi aiutarmi con una cosa?')
    full = [compact_dispatcher(manager.schemas())]
    docs = [compact_dispatcher([s for s in manager.schemas()
                                if s['function']['name'].startswith('desktop_')])]
    action = standard + [
        {'role': 'assistant', 'content': None, 'tool_calls': [
            ToolCall('f1', 'dispatch', '{"action":"desktop_list_folder","arguments":"{}"}').as_message()]},
        {'role': 'tool', 'tool_call_id': 'f1', 'content': '{"ok": true, "entries": ["appunti.py", "prova.txt"]}'},
    ]
    visual = [{'role': 'system', 'content': VISUAL}, {'role': 'user', 'content': 'Mostrami un cane in 3D'}]
    clip = ClipboardTools(SimpleNamespace(zone=__import__('zoneinfo').ZoneInfo('Europe/Rome')), context)
    clip.register(manager)
    clip_messages = clip.messages('Spiegami quello che ho copiato')
    clip_tools = clip.schemas(manager.schemas(), clip_messages[-1]['content'])
    await manager.close()
    return {name: provider._body(messages, tools) for name, messages, tools in (
        ('chat_con_contesto', standard, []), ('dispatcher_completo', standard, full),
        ('desktop_filtrato', standard, docs), ('dopo_tool', action, full),
        ('visuale', visual, visual_schemas(manager)), ('clipboard', clip_messages, clip_tools))}


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tokenizer', type=Path, default=Path('models/embeddings/e5-small/tokenizer.json'))
    parser.add_argument('--baseline', type=Path, help='Compare with the JSON output of a previous run')
    parser.add_argument('--provider-count', action='store_true', help='Use Gemini countTokens with synthetic data only')
    parser.add_argument('--model', default=os.getenv('GEMINI_MODEL', Settings.gemini_model))
    args = parser.parse_args()
    tokenizer = Tokenizer.from_file(str(args.tokenizer))
    tokenizer.no_truncation()
    key = os.getenv('GEMINI_API_KEY') or os.getenv('GOOGLE_API_KEY')
    if args.provider_count and not key:
        parser.error('Imposta GEMINI_API_KEY o GOOGLE_API_KEY nell’ambiente del processo.')
    provider = GeminiProvider(Settings(gemini_model=args.model))
    try:
        prompts = await cases(provider)
    finally:
        await provider.close()
    baseline = json.loads(args.baseline.read_text()) if args.baseline else {}
    reports = {}
    async with httpx.AsyncClient(trust_env=False, timeout=15) as client:
        for name, body in prompts.items():
            text = wire({k: v for k, v in body.items() if k != 'generationConfig'})
            row = {'payload_bytes': len(text.encode()), 'proxy_e5_tokens': len(tokenizer.encode(text, add_special_tokens=False).ids)}
            if args.provider_count:
                model = args.model.removeprefix('models/')
                url = f'https://generativelanguage.googleapis.com/v1beta/models/{quote(model, safe="")}:countTokens'
                response = await client.post(url, headers={'x-goog-api-key': key},
                                             json={'generateContentRequest': {'model': f'models/{model}', **body}})
                if not response.is_success:
                    raise SystemExit(f'Gemini countTokens: HTTP {response.status_code}')
                row['gemini_count_tokens'] = response.json()['totalTokens']
            previous = baseline.get(name, {})
            if previous:
                row['saved'] = {field: previous[field] - value for field, value in row.items()
                                if field in previous}
            reports[name] = row
    print(json.dumps(reports, indent=2))


if __name__ == '__main__':
    asyncio.run(main())
