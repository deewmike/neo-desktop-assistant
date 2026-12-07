import asyncio
import logging
import os
import random
from dataclasses import replace
import time
from contextlib import aclosing
from providers.base_provider import ProviderError, TextDelta
from providers.gemini_provider import GeminiProvider
from providers.ollama_provider import OllamaProvider
from config.prompts import DEEP_PROMPT
from core.prompt_format import compact_instructions
from core.diagnostics import trace


class AIManager:
    def __init__(self, settings, primary=None, fallback=None, specialist=None, visual=None):
        self.settings = settings
        self.primary = primary or GeminiProvider(settings)
        self.fallback = fallback if fallback is not None else (OllamaProvider(settings) if settings.ollama_enabled else None)
        self.specialist = specialist or GeminiProvider(settings, model=settings.gemini_deep_model)
        # A separate, lightweight provider avoids changing the user's general model.
        visual_model = os.getenv('NEO_VISUAL_GEMINI_MODEL', settings.gemini_model)
        visual_tokens = max(256, min(4096, int(os.getenv('NEO_VISUAL_MAX_TOKENS','1536'))))
        self.visual = visual or (primary if primary is not None else GeminiProvider(
            replace(settings,max_tokens=visual_tokens), model=visual_model))
        self.visual_offline_until = 0.0
        self.offline_until = 0.0
        self.logger = logging.getLogger('AIManager')

    async def stream(self, messages, tools, *, preferred=None):
        async with aclosing(self._stream(messages,tools,preferred,self.primary,'offline_until')) as stream:
            async for event in stream:
                yield event

    async def stream_primary(self, messages, tools=()):
        """Stream a single primary-provider round without provider fallback."""
        async with aclosing(self._stream(messages, tools, None, self.primary, 'offline_until',
                                         allow_fallback=False)) as stream:
            async for event in stream:
                yield event

    async def stream_visual(self, messages, tools, *, preferred=None):
        async with aclosing(self._stream(messages,tools,preferred,self.visual,'visual_offline_until')) as stream:
            async for event in stream:
                yield event

    async def _stream(self, messages, tools, preferred, primary, cooldown, *, allow_fallback=True):
        """Share a deadline and only retry or fall back before a usable event."""
        local = self.fallback if allow_fallback else None
        if local and (preferred == local.name or time.monotonic() < getattr(self, cooldown)):
            candidates = [local, primary]
        else:
            candidates = [primary] + ([local] if local else [])
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self.settings.request_timeout
        for index, provider in enumerate(candidates):
            first_deadline = min(deadline, loop.time() + self.settings.first_event_timeout) if provider is primary else deadline
            attempt = 0
            started = loop.time()
            rate_limit = None
            while True:
                delivered = False
                error_stage = 'first_event'
                trace('provider.start', provider=provider.name, attempt=attempt + 1,
                      first_budget_ms=round(max(0, first_deadline-loop.time()) * 1000))
                try:
                    async with aclosing(provider.stream(messages, tools)) as iterator:
                        async with asyncio.timeout_at(first_deadline):
                            first = await anext(iterator)
                        delivered = True
                        trace('provider.first_event', provider=provider.name,
                              elapsed_ms=round((loop.time()-started) * 1000, 1))
                        if provider is primary:
                            setattr(self, cooldown, 0.0)
                        yield provider.name, first
                        error_stage = 'stream'
                        while True:
                            try:
                                async with asyncio.timeout_at(deadline):
                                    event = await anext(iterator)
                            except StopAsyncIteration:
                                return
                            yield provider.name, event
                except (TimeoutError, ProviderError, StopAsyncIteration) as exc:
                    if isinstance(exc, ProviderError) and exc.status_code == 429:
                        rate_limit = exc
                    elif isinstance(exc, TimeoutError) and not delivered and rate_limit is not None:
                        trace('provider.retry_expired', provider=provider.name, status=429)
                    trace('provider.failure', provider=provider.name, stage=error_stage,
                          category=type(exc).__name__, elapsed_ms=round((loop.time()-started) * 1000, 1))
                    transient = not isinstance(exc, ProviderError) or exc.retryable
                    # Private single-call paths also keep their single-attempt contract.
                    if (allow_fallback and not delivered and attempt < 2 and isinstance(exc, ProviderError)
                            and exc.retry_same and provider.name != 'groq'):
                        delay = max(exc.retry_after or 0, .15 * 2**attempt + random.uniform(0, .1))
                        if loop.time() + delay + .15 < first_deadline:
                            trace('provider.retry', provider=provider.name, delay_ms=round(delay * 1000))
                            await asyncio.sleep(delay)
                            attempt += 1
                            continue
                    if delivered or not transient or index == len(candidates)-1 or loop.time() >= deadline:
                        if isinstance(exc, ProviderError):
                            raise
                        if isinstance(exc, TimeoutError) and not delivered and rate_limit is not None:
                            raise rate_limit from exc
                        if isinstance(exc, StopAsyncIteration):
                            raise ProviderError(f'{provider.name}: risposta vuota') from exc
                        if error_stage == 'stream':
                            raise ProviderError(f'{provider.name}: tempo di attesa scaduto durante lo streaming') from exc
                        raise ProviderError(f'{provider.name}: tempo di attesa scaduto') from exc
                    if provider is primary:
                        setattr(self, cooldown, time.monotonic() + 30)
                    fallback = candidates[index+1].name
                    trace('provider.fallback', provider=provider.name, target=fallback)
                    self.logger.warning('%s non disponibile; fallback a %s', provider.name, fallback)
                    break

    async def deep_answer(self, question):
        messages = [{'role':'system','content':compact_instructions(DEEP_PROMPT)}, {'role':'user','content':question}]
        parts = []
        async with aclosing(self.specialist.stream(messages, [])) as stream:
            async for event in stream:
                if isinstance(event, TextDelta):
                    parts.append(event.text)
        if not parts:
            raise ProviderError('Specialista: risposta vuota')
        return ''.join(parts)

    async def close(self):
        seen = set()
        for provider in (self.primary, self.fallback, self.specialist, self.visual):
            if provider is not None and id(provider) not in seen:
                seen.add(id(provider))
                await provider.close()
