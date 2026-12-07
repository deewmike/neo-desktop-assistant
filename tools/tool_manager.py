import asyncio
import json
import re
from dataclasses import dataclass
from typing import Callable
from urllib.parse import urlsplit
import httpx
from providers.base_provider import ProviderError
from providers.gemini_provider import GeminiSearchBillingRequired
from core.events import Event, EventType
from core.diagnostics import trace
from core.router import Route
from tools.system_tools import get_current_time, get_system_status


_SENTENCE_BREAK = re.compile(r'(?<=[.!?…])\s+')
_ABBREVIATION = re.compile(r'\b(?:[a-z]|dott|sig|prof|ing|es|ecc|mr|mrs|dr)\.$', re.IGNORECASE)
_MULTIPART_RESEARCH = re.compile(r'\b(?:e|and|confront\w*|differenz\w*|approfond\w*|dettagli\w*|elenc\w*)\b', re.IGNORECASE)
_UNCERTAINTY = re.compile(
    r'^(?:tuttavia|però|however|but|yet)\b|\b(?:incert\w*|discordant\w*|uncertain\w*|'
    r'non (?:è|sono|risulta|si può)\s+(?:ancora\s+)?(?:confermat\w*|disponibil\w*|verificab\w*)|'
    r"non c['’]è (?:una )?conferma|le fonti (?:non|divergono)|sources (?:disagree|do not)|"
    r'no (?:official confirmation|information)|not (?:yet )?(?:confirmed|available|verified))\b', re.IGNORECASE)


def _brief_research_answer(text, query):
    sentences = []
    for part in _SENTENCE_BREAK.split(' '.join(text.split())):
        if sentences and _ABBREVIATION.search(sentences[-1]):
            sentences[-1] += ' ' + part
        elif part:
            sentences.append(part)
    sentences = list(dict.fromkeys(sentences))
    if (re.search(r'\bcittà\b', query, re.I) and re.search(r'\b(?:più popolosa|più popolose)\b', query, re.I)
            and not re.search(r'\b(?:quanti|numero di)\s+abitanti\b|\bquale popolazione\b', query, re.I)):
        first = sentences[0] if sentences else ''
        if (len(sentences) > 1 and not re.search(r'\d', first)
                and re.search(r'\b(?:discrepanz\w*|discord\w*|agglomerat\w*|area urban\w*)\b', text, re.I)
                and re.search(r'\b\d[\d.,’\s]{3,}\s+abitanti\b', text, re.I)):
            return first + ' Le cifre nelle fonti non sono direttamente confrontabili: il comune e l’area urbana possono avere perimetri diversi.'
    if len(sentences) <= 2 or sum(len(s.split()) for s in sentences) <= 40:
        return ' '.join(sentences)
    # Keep every requested aspect when the query explicitly asks for several or for detail.
    if query.count('?') > 1 or _MULTIPART_RESEARCH.search(query):
        return ' '.join(sentences)
    lead = 1 if len(sentences[0].split()) >= 26 else 2
    return ' '.join([*sentences[:lead], *(s for s in sentences[lead:] if _UNCERTAINTY.search(s))])


@dataclass(frozen=True)
class ToolContext:
    request_id: str
    tool_call_id: str
    session_id: str = ""
    user_text: str = ""


@dataclass
class Tool:
    name: str
    route: Route
    description: str
    properties: dict
    required: list[str]
    handler: Callable

    def schema(self):
        return {'type':'function', 'function':{'name':self.name, 'description':self.description,
            'parameters': {'type':'object','properties':self.properties, 'required':self.required,
                           'additionalProperties':False}}}

    def validate(self, arguments):
        if not isinstance(arguments, dict) or set(arguments)-set(self.properties) or not set(self.required)<=set(arguments):
            raise ValueError('Argomenti mancanti o non previsti')
        for key, value in arguments.items():
            schema = self.properties[key]
            if schema.get('type') == 'integer':
                if type(value) is not int or not schema['minimum'] <= value <= schema['maximum']:
                    raise ValueError(f'Argomento non valido: {key}')
            elif not isinstance(value, str) or not value.strip() or len(value)>schema.get('maxLength', 8000):
                raise ValueError(f'Argomento non valido: {key}')
            if 'enum' in schema and value not in schema['enum']:
                raise ValueError(f'Valore non ammesso: {key}')
        return arguments


def string(description, max_length=4000, **extra):
    return {'type':'string', 'description':description, 'maxLength':max_length, **extra}


class ToolManager:
    def __init__(self, settings, bus, ai):
        self.settings, self.bus, self.ai = settings, bus, ai
        self.tools = {}
        self.http = httpx.AsyncClient(timeout=15)
        self.register(Tool('get_current_time', Route.ACTION, 'Ora reale in una città tramite fuso IANA.',
            {'timezone':string('Fuso IANA, ad esempio Europe/Rome o America/New_York', 128)}, ['timezone'],
            lambda args, ctx: get_current_time(**args)))
        self.register(Tool('get_system_status', Route.ACTION, 'Informazioni di sistema locali, CPU, memoria e disco.',
            {}, [], lambda args, ctx: get_system_status()))
        self.register(Tool('delegate_deep', Route.DEEP, 'Delega una domanda complessa a uno specialista. Includi il contesto necessario.',
            {'question':string('Domanda completa e contesto rilevante', 8000)}, ['question'], self._deep))
        self.register(Tool('search_web', Route.RESEARCH, 'Ricerca online di informazioni aggiornate.',
            {'query':string('Query di ricerca', 500)}, ['query'], self._search))
        self.register(Tool('render_visual', Route.VISUAL, 'Richiedi un grafico, diagramma o scena 3D al renderer.',
            {'kind':string('Tipo di visualizzazione', 20, enum=['chart','diagram','3d']),
             'description':string('Descrizione dichiarativa, non codice')}, ['kind','description'], self._render))
        self.register(Tool('inspect_camera', Route.VISION, 'Richiedi analisi della webcam.',
            {'question':string('Cosa analizzare', 1000)}, ['question'], self._vision))

    def register(self, tool):
        if tool.name in self.tools:
            raise ValueError(f'Tool duplicato: {tool.name}')
        self.tools[tool.name] = tool

    def schemas(self):
        return [tool.schema() for tool in self.tools.values()]

    def route_for(self, name):
        return self.tools[name].route if name in self.tools else None

    async def execute(self, call, request_id, *, session_id="", user_text="", direct_research=False, research_provider=None):
        tool = self.tools.get(call.name)
        if tool is None:
            trace('tool.validation', request_id=request_id, tool='unregistered', valid=False)
            return {'ok':False,'error':'Strumento non registrato'}
        try:
            if len(call.arguments) > 16000:
                raise ValueError('Argomenti troppo lunghi')
            args = tool.validate(json.loads(call.arguments or '{}'))
        except (ValueError, TypeError):
            trace('tool.validation', request_id=request_id, tool=tool.name, valid=False)
            return {'ok':False,'error':'Argomenti dello strumento non validi'}
        trace('tool.validation', request_id=request_id, tool=tool.name, valid=True)
        activity = {'tool_call_id': call.id}
        if self.bus is not None and not getattr(self.bus, 'closed', False):
            await self.bus.publish(Event(EventType.TOOL_STARTED, 'ToolManager', activity, request_id))
        try:
            async with asyncio.timeout(45):
                if call.name == 'search_web' and (direct_research or research_provider):
                    result = await self.research_answer(args['query'], provider=research_provider)
                    return {'ok': True, 'grounded': not direct_research and research_provider == 'gemini', **result}
                return await tool.handler(args, ToolContext(request_id, call.id, session_id, user_text))
        except ProviderError as exc:
            if direct_research and call.name == 'search_web':
                return {'ok':False,'error':str(exc)}
            return {'ok':False,'error':'Strumento non riuscito (ProviderError)'}
        except Exception as exc:
            # Cancellation propagates; no arbitrary exception contents/credentials in model context.
            return {'ok':False,'error':f'Strumento non riuscito ({type(exc).__name__})'}
        finally:
            if self.bus is not None and not getattr(self.bus, 'closed', False):
                await self.bus.publish(Event(EventType.TOOL_FINISHED, 'ToolManager', activity, request_id))

    async def _deep(self, args, ctx):
        return {'ok':True, 'answer':await self.ai.deep_answer(args['question'])}

    @property
    def research_provider(self):
        return self.settings.web_search_provider

    async def research_answer(self, query, *, provider=None):
        provider = provider or self.research_provider
        if provider == 'gemini':
            search = getattr(self.ai.primary, 'search', None)
            if search is None:
                raise ProviderError('Ricerca integrata di Gemini indisponibile')
            try:
                return await search(query)
            except GeminiSearchBillingRequired:
                result = await self.research_answer(query, provider='tavily')
                return {**result, 'research_provider': 'tavily'}
        try:
            result = await self._search({'query': query}, None, include_answer=True, provider='tavily')
        except httpx.HTTPStatusError as exc:
            raise ProviderError(f'Tavily: HTTP {exc.response.status_code}') from None
        except (httpx.RequestError, ValueError):
            raise ProviderError('Tavily: ricerca non riuscita') from None
        if not result['ok']:
            raise ProviderError(result['error'])
        sources = {}
        for item in result['results']:
            url = item['url'].strip()
            try:
                parsed = urlsplit(url)
                valid_url = parsed.scheme in {'http', 'https'} and bool(parsed.hostname) and parsed.username is None
            except ValueError:
                valid_url = False
            if valid_url and all(c.isprintable() and not c.isspace() for c in url):
                sources.setdefault(url, ' '.join(item['title'].split()) or 'Fonte')
        reply = _brief_research_answer(result['answer'], query)
        if not reply:
            reply = 'Risultati della ricerca.' if sources else 'Non ho trovato risultati per questa ricerca.'
        return {'local_reply': reply, 'sources': [f'- {title}: {url}' for url, title in sources.items()]}

    async def _search(self, args, ctx, *, include_answer=False, provider=None):
        if (provider or self.research_provider) == 'gemini':
            try:
                result = await self.research_answer(args['query'])
            except ProviderError as exc:
                return {'ok': False, 'error': str(exc)}
            return {'ok': True, 'grounded': True, **result}
        if not self.settings.tavily_api_key:
            return {'ok':False,'error':'Ricerca web non configurata (TAVILY_API_KEY mancante)'}
        payload = {'query': args['query'], 'max_results': 4, 'search_depth': 'basic'}
        if include_answer:
            payload['include_answer'] = 'basic'
            payload['language'] = 'it'
            localized_query = f"{args['query']} — Rispondi in italiano."
            if len(localized_query) <= 500:
                payload['query'] = localized_query
        response = await self.http.post('https://api.tavily.com/search',
            headers={'Authorization':f'Bearer {self.settings.tavily_api_key}'},
            json=payload)
        response.raise_for_status()
        data = response.json()
        result = {'ok':True,'results':[{'title':str(r.get('title',''))[:300], 'url':str(r.get('url',''))[:1000],
                'content':str(r.get('content',''))[:1200]} for r in data.get('results',[])[:4]]}
        if include_answer:
            answer = data.get('answer')
            result['answer'] = answer.strip() if isinstance(answer, str) else ''
        return result

    async def _worker_request(self, event_type, result_type, args, ctx):
        queue = self.bus.subscribe(result_type)
        try:
            await self.bus.publish(Event(event_type, 'ToolManager', {**args, 'tool_call_id':ctx.tool_call_id}, ctx.request_id))
            async with asyncio.timeout(20):
                while True:
                    event = await queue.get()
                    if event.request_id == ctx.request_id and event.payload.get('tool_call_id') == ctx.tool_call_id:
                        return dict(event.payload)
        finally:
            self.bus.unsubscribe(queue)

    async def _render(self, args, ctx):
        if not self.settings.render_enabled:
            return {'ok':False,'error':'Renderer non ancora collegato'}
        return await self._worker_request(EventType.RENDER_REQUEST, EventType.RENDER_COMPLETED, args, ctx)

    async def _vision(self, args, ctx):
        if not self.settings.vision_enabled:
            return {'ok':False,'error':'Worker webcam non ancora collegato'}
        return await self._worker_request(EventType.VISION_REQUEST, EventType.VISION_RESULT, args, ctx)

    async def close(self):
        await self.http.aclose()
