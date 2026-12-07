from dataclasses import dataclass
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Protocol, AsyncIterator, Any
import json
import httpx
from contextlib import aclosing
import time

from core.usage_monitor import prompt_estimates, record


@dataclass(frozen=True)
class TextDelta:
    text: str


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    arguments: str

    def as_message(self):
        return {'id': self.id, 'type': 'function', 'function': {
            'name': self.name, 'arguments': self.arguments}}


@dataclass(frozen=True)
class ToolCalls:
    calls: tuple[ToolCall, ...]
    gemini_parts: list[dict] | None = None


class ProviderError(RuntimeError):
    def __init__(self, message, *, retryable=False, retry_after=None, retry_same=False, status_code=None):
        super().__init__(message)
        self.retryable = retryable
        self.retry_after = retry_after
        self.retry_same = retry_same
        self.status_code = status_code

    @classmethod
    def from_http(cls, provider, response):
        code = response.status_code
        return cls(f'{provider}: HTTP {code}', retryable=code in {404, 408, 429} or code >= 500,
                   retry_same=code in {429, 502, 503, 504},
                   status_code=code,
                   retry_after=parse_retry_after(response.headers.get('retry-after')) if code in {429, 503} else None)


def parse_retry_after(header):
    if not header or len(header) > 80:
        return None
    header = header.strip()
    if header.isascii() and header.isdecimal():
        return int(header) if len(header) <= 9 else 10**9
    try:
        until = parsedate_to_datetime(header)
        if until.tzinfo is None:
            until = until.replace(tzinfo=timezone.utc)
        return max(0, (until - datetime.now(timezone.utc)).total_seconds())
    except (ValueError, TypeError, OverflowError):
        return None


class Provider(Protocol):
    name: str
    def stream(self, messages: list[dict], tools: list[dict]) -> AsyncIterator[TextDelta | ToolCalls]: ...
    async def close(self): ...


class OpenAICompatibleProvider:
    """Persistent HTTP client; supports streamed text and fragmented tool calls."""
    def __init__(self, name, url, model, *, api_key='', extra=None, max_tokens=2048,
                 client=None):
        self.name, self.url, self.model = name, url.rstrip('/'), model
        self.extra = extra or {}
        self.max_tokens = max_tokens
        headers = {'Authorization': f'Bearer {api_key}'} if api_key else {}
        self.client = client or httpx.AsyncClient(headers=headers,
            timeout=httpx.Timeout(45.0, connect=5.0), trust_env=(name != 'ollama'))

    async def stream(self, messages, tools=(), *, request_options=None):
        start = time.perf_counter()
        first = None
        metrics = {}
        error = None
        try:
            async with aclosing(self._stream(messages, tools, request_options, metrics)) as stream:
                async for event in stream:
                    if first is None:
                        first = time.perf_counter() - start
                    yield event
        except Exception as exc:
            error = str(exc) if isinstance(exc, ProviderError) else type(exc).__name__
            raise
        finally:
            record({'provider': self.name, 'model': self.model, 'ttft': first,
                    'elapsed': time.perf_counter() - start, 'error': error, **metrics})

    async def _stream(self, messages, tools, request_options, metrics):
        messages = [{key: value for key, value in message.items() if key != '_gemini_parts'}
                    if '_gemini_parts' in message else message for message in messages]
        body = {'model': self.model, 'messages': messages, 'stream': True,
                ('max_completion_tokens' if self.name == 'groq' else 'max_tokens'): self.max_tokens, **self.extra, **(request_options or {})}
        if tools:
            body['tools'] = list(tools)
            if self.name != 'ollama':
                body['tool_choice'] = 'auto'
        schema = body.get('response_format', {}).get('json_schema', {}).get('schema', {})
        metrics.update(prompt_estimates(messages, body.get('tools') or schema.get('anyOf')))
        pending: dict[int, dict[str, Any]] = {}
        finish = None
        done = False
        try:
            async with self.client.stream('POST', self.url + '/chat/completions', json=body) as response:
                if response.status_code >= 400:
                    # No response bodies or credentials in logs.
                    code = response.status_code
                    # NEO_429_DIAGNOSTICS_V1
                    if self.name == 'groq' and code == 429:
                        import logging
                        keys = ('retry-after', 'x-ratelimit-limit-requests',
                                'x-ratelimit-remaining-requests', 'x-ratelimit-reset-requests',
                                'x-ratelimit-limit-tokens', 'x-ratelimit-remaining-tokens',
                                'x-ratelimit-reset-tokens')
                        # Only known rate-limit headers, never authorization or response bodies.
                        limits = {key: response.headers[key][:80] for key in keys if key in response.headers}
                        logging.getLogger('GroqRateLimit').warning(
                            'HTTP 429 model=%s rate_limit=%s', self.model, limits)
                    raise ProviderError.from_http(self.name, response)
                async for line in response.aiter_lines():
                    if not line.startswith('data:'):
                        continue
                    data = line[5:].strip()
                    if data == '[DONE]':
                        done = True
                        break
                    chunk = json.loads(data)
                    if chunk.get('error'):
                        raise ProviderError(f'{self.name}: errore nello stream', retryable=True)
                    usage = chunk.get('usage') or (chunk.get('x_groq') or {}).get('usage')
                    if isinstance(usage, dict):
                        for source, target in (('prompt_tokens', 'input_tokens'),
                                               ('completion_tokens', 'output_tokens'),
                                               ('total_tokens', 'total_tokens')):
                            value = usage.get(source)
                            if type(value) is int and value >= 0:
                                metrics[target] = value
                    choices = chunk.get('choices') or []
                    if not choices:
                        continue
                    choice = choices[0]
                    delta = choice.get('delta') or {}
                    if delta.get('content'):
                        yield TextDelta(delta['content'])
                    # Reasoning fields are intentionally not exposed to the user.
                    for part in delta.get('tool_calls') or []:
                        item = pending.setdefault(part.get('index', 0), {'id':'', 'name':'', 'arguments':''})
                        item['id'] += part.get('id') or ''
                        fn = part.get('function') or {}
                        item['name'] += fn.get('name') or ''
                        item['arguments'] += fn.get('arguments') or ''
                    finish = choice.get('finish_reason') or finish
        except (httpx.RequestError, json.JSONDecodeError) as exc:
            connection = isinstance(exc, (httpx.ConnectError, httpx.ConnectTimeout))
            raise ProviderError(f'{self.name}: {type(exc).__name__}', retryable=True,
                                retry_same=connection) from exc
        if finish == 'length':
            raise ProviderError(f'{self.name}: limite di generazione raggiunto')
        if finish == 'content_filter':
            raise ProviderError(f'{self.name}: generazione interrotta dal provider')
        if not done and finish is None:
            raise ProviderError(f'{self.name}: stream incompleto', retryable=True)
        if pending:
            if finish != 'tool_calls':
                raise ProviderError(f'{self.name}: tool call incompleta', retryable=True)
            if any(not x['id'] or not x['name'] for x in pending.values()):
                raise ProviderError(f'{self.name}: tool call non valida')
            yield ToolCalls(tuple(ToolCall(**pending[i]) for i in sorted(pending)))
        elif finish == 'tool_calls':
            raise ProviderError(f'{self.name}: tool call mancante')

    async def close(self):
        await self.client.aclose()
