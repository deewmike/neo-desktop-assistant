import json
from uuid import uuid4

from config.settings import Settings
from core.prompt_format import compact_json
from providers.base_provider import OpenAICompatibleProvider, ProviderError, TextDelta, ToolCall, ToolCalls


class OllamaProvider(OpenAICompatibleProvider):
    def __init__(self, settings=None):
        settings = settings or Settings.from_env()
        super().__init__('ollama', settings.ollama_url.rstrip('/') + '/v1',
                         settings.ollama_model, max_tokens=settings.max_tokens)

    async def stream(self, messages, tools=()):
        if self.model != 'qwen3:4b':
            async for event in super().stream(messages, tools):
                yield event
            return

        variants = [{'type': 'object', 'properties': {'answer': {'type': 'string'}},
                     'required': ['answer'], 'additionalProperties': False}]
        for tool in tools:
            fn = tool['function']
            variants.append({'type': 'object', 'properties': {
                'name': {'const': fn['name']}, 'arguments': fn['parameters']},
                'required': ['name', 'arguments'], 'additionalProperties': False})
        schema = {'anyOf': variants} if tools else variants[0]
        options = {'reasoning_effort': 'none', 'temperature': 0,
                   'response_format': {'type': 'json_schema', 'json_schema': {
                       'name': 'neo_response', 'schema': schema}}}
        instruction = 'Rispondi in italiano nel campo answer oppure scegli una funzione autorizzata con name e arguments.'
        if tools:
            instruction += '\n' + '\n'.join(t['function']['name'] + ': ' + t['function']['description'] for t in tools)
        history = [dict(m) for m in messages]
        if history and history[0]['role'] == 'system':
            history[0]['content'] += '\n' + instruction
        else:
            history.insert(0, {'role': 'system', 'content': instruction})
        parts = []
        async for event in super().stream(history, (), request_options=options):
            parts.append(event.text)
        try:
            result = json.loads(''.join(parts))
        except ValueError as exc:
            raise ProviderError('ollama: risposta strutturata incompleta', retryable=True) from exc
        if isinstance(result, dict) and set(result) == {'answer'} and isinstance(result['answer'], str) and result['answer'].strip():
            yield TextDelta(result['answer'])
        elif isinstance(result, dict) and result.get('name') in {t['function']['name'] for t in tools} and isinstance(result.get('arguments'), dict):
            yield ToolCalls((ToolCall(uuid4().hex, result['name'], compact_json(result['arguments'])),))
        else:
            raise ProviderError('ollama: risposta strutturata non valida', retryable=True)
