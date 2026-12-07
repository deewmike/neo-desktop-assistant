import json
import time
import asyncio
from contextlib import aclosing
from datetime import datetime
from html.parser import HTMLParser
from urllib.parse import quote, urlsplit
from uuid import uuid4

import httpx

from providers.base_provider import ProviderError, TextDelta, ToolCall, ToolCalls


class GeminiSearchBillingRequired(ProviderError):
    """Google Search grounding requires billing on the project."""
from core.usage_monitor import prompt_estimates, record
from core.prompt_format import compact_json


def _web_url(value):
    if not isinstance(value, str) or any(c.isspace() or not c.isprintable() for c in value):
        return False
    try:
        url = urlsplit(value)
        return url.scheme in {'http', 'https'} and bool(url.hostname) and url.username is None
    except ValueError:
        return False


class _SearchSuggestions(HTMLParser):
    """Keep the links and labels supplied by Google for text-only output."""

    def __init__(self):
        super().__init__()
        self.links = {}
        self.href = None
        self.label = []

    def handle_starttag(self, tag, attrs):
        if tag == 'a':
            self.href = dict(attrs).get('href')
            self.label = []

    def handle_data(self, data):
        if self.href:
            self.label.append(data)

    def handle_endtag(self, tag):
        if tag == 'a':
            if _web_url(self.href):
                self.links.setdefault(self.href, ' '.join(''.join(self.label).split()) or 'Google Search')
            self.href = None


class GeminiProvider:
    name = 'gemini'

    def __init__(self, settings, *, model=None, client=None):
        self.model = model or settings.gemini_model
        self.max_tokens = settings.max_tokens
        self.configured = bool(settings.gemini_api_key)
        self.client = client or httpx.AsyncClient(
            headers={'x-goog-api-key': settings.gemini_api_key},
            timeout=httpx.Timeout(45.0, connect=5.0),
        )

    def _body(self, messages, tools):
        system, contents, call_names = [], [], {}
        for message in messages:
            role = message['role']
            text = message.get('content')
            if role == 'system':
                if text:
                    system.append({'text': text})
                continue
            if role == 'tool':
                name, native_id = call_names[message['tool_call_id']]
                payload = json.loads(text)
                response = {'name': name, 'response': payload if isinstance(payload, dict) else {'result': payload}}
                if native_id:
                    response['id'] = native_id
                part = {'functionResponse': response}
                if contents[-1]['role'] == 'user' and 'functionResponse' in contents[-1]['parts'][0]:
                    contents[-1]['parts'].append(part)
                else:
                    contents.append({'role': 'user', 'parts': [part]})
                continue
            parts = [{'text': text}] if text else []
            calls = message.get('tool_calls') or []
            if calls:
                # Preserve native parts, including thought signatures and their order.
                native_parts = message.get('_gemini_parts')
                if native_parts:
                    parts = native_parts
                    native_calls = [part['functionCall'] for part in parts if 'functionCall' in part]
                else:
                    native_calls = []
                    for call in calls:
                        function = call['function']
                        native_call = {'name': function['name'], 'args': json.loads(function['arguments'])}
                        part = {'functionCall': native_call}
                        if not native_calls and self.model.startswith('gemini-3'):
                            # Google documents this marker for history from another provider.
                            part['thoughtSignature'] = 'skip_thought_signature_validator'
                        parts.append(part)
                        native_calls.append(native_call)
                for call, native in zip(calls, native_calls, strict=True):
                    call_names[call['id']] = (native['name'], native.get('id'))
            if parts:
                contents.append({'role': 'model' if role == 'assistant' else 'user', 'parts': parts})

        body = {'contents': contents, 'generationConfig': {'maxOutputTokens': self.max_tokens}}
        if system:
            body['systemInstruction'] = {'parts': system}
        if tools:
            body['tools'] = [{'functionDeclarations': [
                {'name': fn['name'], 'description': fn['description'], 'parametersJsonSchema': fn['parameters']}
                for schema in tools for fn in (schema['function'],)
            ]}]
        return body

    async def stream(self, messages, tools=(), *, grounding=None):
        start = time.perf_counter()
        first = None
        metrics = {}
        error = None
        try:
            async with aclosing(self._stream(messages, tools, metrics, grounding=grounding)) as stream:
                async for event in stream:
                    if first is None:
                        first = time.perf_counter() - start
                    yield event
        except asyncio.CancelledError:
            error = 'cancelled'
            raise
        except Exception as exc:
            error = str(exc) if isinstance(exc, ProviderError) else type(exc).__name__
            raise
        finally:
            record({'provider': self.name, 'model': self.model, 'ttft': first,
                    'elapsed': time.perf_counter() - start, 'error': error, **metrics})

    async def search(self, query):
        """Answer one public query using only the configured model and Google Search."""
        today = datetime.now().astimezone().date().isoformat()
        messages = [
            {'role': 'system', 'content': (
                f'Data locale: {today}. Usa Google Search per verificare la domanda. '
                'Rispondi brevemente nella lingua della domanda con le informazioni supportate. '
                'Segnala incertezze e date discordanti. Lascia i link ai metadati delle fonti.')},
            {'role': 'user', 'content': query},
        ]
        grounding, parts = {}, []
        async with aclosing(self.stream(messages, grounding=grounding)) as stream:
            async for event in stream:
                if isinstance(event, TextDelta):
                    parts.append(event.text)
        sources = {}
        for chunk in grounding.get('groundingChunks', []):
            web = chunk.get('web', {})
            url = web.get('uri')
            if _web_url(url):
                title = web.get('title')
                sources.setdefault(url, ' '.join(title.split()) if isinstance(title, str) and title.strip() else 'Fonte')
        answer = ''.join(parts).strip()
        if not answer or not sources:
            raise ProviderError('Gemini Search: nessuna risposta con fonti verificabili')
        suggestions = _SearchSuggestions()
        suggestions.feed(grounding.get('searchEntryPoint', {}).get('renderedContent') or '')
        links = [f'- {title}: {url}' for url, title in sources.items()]
        if suggestions.links:
            links += ['Ricerche suggerite da Google', *(
                f'- {title}: {url}' for url, title in suggestions.links.items())]
        return {'local_reply': answer, 'sources': links}

    async def _stream(self, messages, tools, metrics, *, grounding=None):
        if not self.configured:
            raise ProviderError('Gemini: GEMINI_API_KEY non configurata', retryable=True)
        model = quote(self.model.removeprefix('models/'), safe='')
        url = f'https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent'
        body = self._body(messages, tools)
        if grounding is not None:
            body['tools'] = [{'google_search': {}}]
        metrics.update(prompt_estimates(messages, body.get('tools')))
        calls, parts = [], []
        finish = None
        delivered = False
        try:
            async with self.client.stream('POST', url, params={'alt': 'sse'},
                                          json=body) as response:
                if response.status_code >= 400:
                    if grounding is not None and response.status_code == 429:
                        await response.aread()
                        if 'billing' in response.text.casefold():
                            raise GeminiSearchBillingRequired(
                                'Gemini Search: HTTP 429. Google richiede la fatturazione per questo progetto.',
                                status_code=429)
                    raise ProviderError.from_http(self.name, response)
                async for line in response.aiter_lines():
                    if not line.startswith('data:'):
                        continue
                    chunk = json.loads(line[5:])
                    usage = chunk.get('usageMetadata')
                    if isinstance(usage, dict):
                        for source, target in (('promptTokenCount', 'input_tokens'),
                                               ('candidatesTokenCount', 'output_tokens'),
                                               ('thoughtsTokenCount', 'thinking_tokens'),
                                               ('cachedContentTokenCount', 'cached_tokens'),
                                               ('totalTokenCount', 'total_tokens')):
                            value = usage.get(source)
                            if type(value) is int and value >= 0:
                                metrics[target] = value
                    if chunk.get('error'):
                        raise ProviderError('gemini: errore nello stream', retryable=True)
                    if (chunk.get('promptFeedback') or {}).get('blockReason'):
                        raise ProviderError('gemini: richiesta bloccata dal provider')
                    for candidate in chunk.get('candidates', []):
                        finish = candidate.get('finishReason') or finish
                        if grounding is not None and isinstance(candidate.get('groundingMetadata'), dict):
                            grounding.update({key: value for key, value in candidate['groundingMetadata'].items() if value})
                        for part in (candidate.get('content') or {}).get('parts', []):
                            parts.append(part)
                            if 'functionCall' in part:
                                function = part['functionCall']
                                calls.append(ToolCall(function.get('id') or uuid4().hex,
                                                      function['name'], compact_json(function.get('args', {}))))
                            elif part.get('text') and not part.get('thought'):
                                delivered = True
                                yield TextDelta(part['text'])
        except (httpx.RequestError, ValueError, KeyError) as exc:
            connection = isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))
            raise ProviderError(f'gemini: {type(exc).__name__}', retryable=True,
                                retry_same=connection) from exc
        if finish != 'STOP':
            raise ProviderError(f'gemini: generazione {finish or "incompleta"}', retryable=finish is None)
        if calls:
            yield ToolCalls(tuple(calls), gemini_parts=parts)
        elif not delivered:
            raise ProviderError('gemini: risposta vuota', retryable=True)

    async def close(self):
        await self.client.aclose()
