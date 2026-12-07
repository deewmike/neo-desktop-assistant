from collections import Counter
import json
import logging

from providers.base_provider import ProviderError, ToolCall
from core.prompt_format import compact_instructions, compact_json


DISPATCH = 'dispatch'


def compact_dispatcher(schemas):
    functions = [schema['function'] for schema in schemas]
    notes = Counter(compact_instructions(spec.get('description', ''))
                    for fn in functions for spec in fn['parameters']['properties'].values())
    repeated = [note for note, count in notes.items() if count > 1 and len(note) >= 30]
    references = {note: f'@{index}' for index, note in enumerate(repeated, 1)}
    entries = []
    for function in functions:
        parameters = function['parameters']
        fields = []
        for name, spec in parameters['properties'].items():
            optional = '?' if name not in parameters['required'] else ''
            kind = '|'.join(spec['enum']) if 'enum' in spec else spec['type']
            description = compact_instructions(spec.get('description', ''))
            description = references.get(description, description)
            field = f'{name}{optional}:{kind}'
            fields.append(f'{field} ({description})' if description else field)
        description = compact_instructions(function['description'])
        entries.append(f"{function['name']}({','.join(fields)}): {description}")
    guide = ('Scegli un’azione. In arguments (oggetto) usa solo i campi e tipi elencati; {} se vuoto. '
             '?: facoltativo. |: valori ammessi. Per dialogo o chiarimenti usa testo.')
    if references:
        guide += '\nNote dei campi: ' + '; '.join(f'{ref}={note}' for note, ref in references.items())
    return {
        'type': 'function',
        'function': {
            'name': DISPATCH,
            'description': '\n'.join([guide, *entries]),
            'parameters': {
                'type': 'object',
                'properties': {
                    'action': {'type': 'string', 'enum': [fn['name'] for fn in functions]},
                    'arguments': {'type': 'object', 'additionalProperties': True},
                },
                'required': ['action', 'arguments'],
                'additionalProperties': False,
            },
        },
    }


def resolve_dispatch(call, allowed):
    """Unwrap structured arguments for the selected tool's validator."""
    try:
        if call.name != DISPATCH:
            if call.name in allowed:
                return call  # ToolManager validates the arguments before executing.
            raise ValueError('action not allowed')
        if len(call.arguments) > 40000:
            raise ValueError('invalid envelope')
        envelope = json.loads(call.arguments)
        if not isinstance(envelope, dict):
            raise ValueError('invalid envelope')
        action = envelope.get('action')
        if not isinstance(action, str) or action not in allowed:
            raise ValueError('action not allowed')
        arguments = envelope.get('arguments')
        if 'arguments' not in envelope:
            parsed = {key: value for key, value in envelope.items() if key != 'action'}
        elif isinstance(arguments, dict):
            parsed = arguments
        elif isinstance(arguments, str):
            # Older emitters returned a JSON string, sometimes in a code fence.
            cleaned = arguments.strip()
            if cleaned.startswith('```') and cleaned.endswith('```'):
                cleaned = cleaned[3:-3].strip()
                if cleaned.startswith('json'):
                    cleaned = cleaned[4:].strip()
            parsed = json.loads(cleaned or '{}')
        else:
            raise ValueError('invalid arguments')
        if not isinstance(parsed, dict):
            raise ValueError('invalid arguments')
        return ToolCall(call.id, action, compact_json(parsed))
    except (ValueError, TypeError) as exc:
        # Log only the safe failure category, never model arguments or user data.
        category = ('invalid_json' if isinstance(exc, json.JSONDecodeError) else {
            'action not allowed': 'unavailable_action', 'invalid arguments': 'invalid_arguments',
            'invalid envelope': 'invalid_envelope',
        }.get(str(exc), 'invalid_type'))
        logging.getLogger('ToolDispatcher').warning('Dispatch rifiutato: %s', category)
        raise ProviderError('Dispatcher: azione o argomenti non validi') from exc
