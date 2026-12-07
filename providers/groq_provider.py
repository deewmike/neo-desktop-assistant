import asyncio
from contextlib import aclosing

from config.settings import Settings
from providers.base_provider import OpenAICompatibleProvider, ProviderError


class GroqProvider(OpenAICompatibleProvider):
    def __init__(self, settings=None, *, model=None, reasoning_effort=None):
        settings = settings or Settings.from_env()
        model = model or settings.groq_model
        extra = {}
        if model.startswith('openai/gpt-oss-'):
            extra['reasoning_effort'] = reasoning_effort or settings.groq_reasoning_effort
        super().__init__('groq', 'https://api.groq.com/openai/v1', model,
                         api_key=settings.groq_api_key, extra=extra,
                         max_tokens=settings.max_tokens)
        self.configured = bool(settings.groq_api_key)
        self.retry_budget = settings.first_event_timeout

    async def stream(self, messages, tools=()):
        if not self.configured:
            raise ProviderError('Groq: chiave API non configurata', retryable=True)
        deadline = asyncio.get_running_loop().time() + self.retry_budget
        for attempt in range(2):
            delivered = False
            try:
                async with aclosing(super().stream(messages, tools)) as response:
                    async for event in response:
                        delivered = True
                        yield event
            except ProviderError as exc:
                delay = exc.retry_after
                if (attempt or delivered or delay is None
                        or asyncio.get_running_loop().time() + delay >= deadline):
                    raise
                await asyncio.sleep(delay)
            if delivered:
                return
        raise ProviderError('groq: risposta senza testo o chiamate a strumenti dopo due tentativi',
                            retryable=True)
