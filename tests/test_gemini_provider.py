import json
import unittest

import httpx

from config.settings import Settings
from core.tool_dispatcher import compact_dispatcher, resolve_dispatch
from providers.base_provider import ProviderError, TextDelta, ToolCalls
from providers.gemini_provider import GeminiProvider


class GeminiProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_native_search_reads_final_grounding_and_counts_a_single_request(self):
        sent = []

        def respond(request):
            sent.append(json.loads(request.content))
            chunks = [{'content': {'parts': [{'text': 'Risposta verificata.'}]}},
                      {'finishReason': 'STOP', 'groundingMetadata': {
                          'groundingChunks': [{'web': {'uri': 'https://example.com/fonte', 'title': 'Fonte'}},
                                              {'web': {'uri': 'javascript:alert(1)', 'title': 'Invalido'}}],
                          'searchEntryPoint': {'renderedContent': '<a href="https://www.google.com/search?q=prova">Prova</a>'},
                      }}]
            frames = ''.join('data: ' + json.dumps({'candidates': [c]}) + '\n\n' for c in chunks)
            return httpx.Response(200, text=frames)

        provider = GeminiProvider(Settings(gemini_api_key='fixture'), client=httpx.AsyncClient(
            transport=httpx.MockTransport(respond)))
        self.addAsyncCleanup(provider.close)
        result = await provider.search('Verifica la notizia')
        self.assertEqual(len(sent), 1)
        self.assertEqual(sent[0]['tools'], [{'google_search': {}}])
        self.assertEqual(sent[0]['contents'], [{'role': 'user', 'parts': [{'text': 'Verifica la notizia'}]}])
        self.assertEqual(result['local_reply'], 'Risposta verificata.')
        self.assertEqual(result['sources'], ['- Fonte: https://example.com/fonte', 'Ricerche suggerite da Google',
                                             '- Prova: https://www.google.com/search?q=prova'])

    async def test_native_search_rejects_text_without_sources_and_explains_billing_error(self):
        replies = iter([httpx.Response(200, text='data: {"candidates":[{"content":{"parts":[{"text":"Ipotesi"}]},"finishReason":"STOP"}]}\n\n'),
                        httpx.Response(429, json={'error': {'message': 'Enable billing for this feature'}})])
        provider = GeminiProvider(Settings(gemini_api_key='fixture'), client=httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: next(replies))))
        self.addAsyncCleanup(provider.close)
        with self.assertRaisesRegex(ProviderError, 'nessuna risposta con fonti'):
            await provider.search('Notizie')
        with self.assertRaisesRegex(ProviderError, 'HTTP 429.*fatturazione'):
            await provider.search('Notizie')

    async def test_native_tool_history_preserves_signature_and_id(self):
        requests = []
        args = {'start': '2026-12-05', 'end': '2026-12-06'}
        native_part = {
            'functionCall': {'id': 'native-id', 'name': 'dispatch',
                             'args': {'action': 'agenda_list', 'arguments': args}},
            'thoughtSignature': 'signature-from-server',
        }

        def respond(request):
            requests.append(json.loads(request.content))
            self.assertEqual(request.headers['x-goog-api-key'], 'synthetic')
            part = native_part if len(requests) == 1 else {'text': 'Agenda libera.'}
            data = {'candidates': [{'content': {'parts': [part]}, 'finishReason': 'STOP'}]}
            return httpx.Response(200, text='data: ' + json.dumps(data) + '\n\n')

        client = httpx.AsyncClient(
            headers={'x-goog-api-key': 'synthetic'}, transport=httpx.MockTransport(respond)
        )
        provider = GeminiProvider(Settings(gemini_api_key='synthetic'), client=client)
        self.addAsyncCleanup(provider.close)
        listing = {'function': {'name': 'agenda_list', 'description': 'Consulta l’agenda', 'parameters': {
            'type': 'object', 'properties': {key: {'type': 'string'} for key in args}, 'required': list(args),
        }}}
        tools = [compact_dispatcher([listing])]
        messages = [{'role': 'system', 'content': 'Sei NEO'}, {'role': 'user', 'content': 'Impegni di domani?'}]
        result = [event async for event in provider.stream(messages, tools)]
        self.assertIsInstance(result[0], ToolCalls)
        event = result[0]
        call = resolve_dispatch(event.calls[0], {'agenda_list'})
        self.assertEqual((call.name, json.loads(call.arguments)), ('agenda_list', args))
        messages.extend([
            {'role': 'assistant', 'content': None, 'tool_calls': [event.calls[0].as_message()],
             '_gemini_parts': event.gemini_parts},
            {'role': 'tool', 'tool_call_id': event.calls[0].id, 'content': '{"items":[]}'},
        ])
        self.assertEqual([event async for event in provider.stream(messages, tools)], [TextDelta('Agenda libera.')])
        declaration = requests[0]['tools'][0]['functionDeclarations'][0]
        self.assertEqual(declaration['name'], 'dispatch')
        self.assertEqual(declaration['parametersJsonSchema']['properties']['arguments']['type'], 'object')
        self.assertEqual(requests[1]['contents'][-2]['parts'], [native_part])
        self.assertEqual(requests[1]['contents'][-1]['parts'], [
            {'functionResponse': {'id': 'native-id', 'name': 'dispatch', 'response': {'items': []}}}
        ])
