import os

import httpx
from actions.desktop_protocol import PORT, ROOT_NAMES, read_token, token_file, validate_desktop_url
from actions.local_executor import APPLICATIONS
from core.router import Route
from tools.tool_manager import Tool, string


def desktop_tools(handler_factory):
    root = string('Cartella: documents (Documenti), desktop (Scrivania), downloads (Scaricati)', 20, enum=list(ROOT_NAMES))
    path = string('Percorso relativo alla cartella, ad esempio Università/ASD. Ometti per la cartella principale.', 400)

    def tool(name, description, properties, required):
        return Tool(name, Route.ACTION, description, properties, required, handler_factory(name))

    return [
        tool('desktop_open_app', 'Avvia un’applicazione autorizzata, su richiesta esplicita. Usa htop per aprire il monitor htop in un terminale.',
             {'application': string('ID applicazione', 30, enum=list(APPLICATIONS))}, ['application']),
        tool('desktop_list_folder', 'Elenca i nomi dei file e sottocartelle locali.',
             {'root': root, 'path': path}, ['root']),
        tool('desktop_open_folder', 'Apri la cartella nel gestore file del PC.',
             {'root': root, 'path': path}, ['root']),
        tool('desktop_write_document', 'Crea un nuovo documento .docx, .txt o .md. Se la destinazione non è indicata usa Documenti; se il formato non è indicato usa .docx.',
             {'root': root, 'path': string('Percorso relativo incluso il nome e l’estensione', 400),
              'content': string('Testo del documento, con eventuali a capo', 12000)}, ['root', 'path', 'content']),
    ]


def register_desktop_tools(tools):
    def handler_for(action):
        async def execute(args, ctx):
            url = os.getenv('NEO_DESKTOP_URL') or f'http://127.0.0.1:{os.getenv("NEO_DESKTOP_PORT", PORT)}'
            try:
                url = validate_desktop_url(url)
            except ValueError:
                return {'ok': False, 'error': 'Indirizzo dell’agente desktop non valido.'}
            try:
                token = read_token(token_file())
            except (OSError, ValueError):
                return {'ok': False, 'error': 'Agente desktop non configurato. Avvia python -m actions.desktop_agent.'}
            try:
                async with httpx.AsyncClient(trust_env=False, timeout=10) as client:
                    response = await client.post(f'{url.rstrip("/")}/v1/actions/{action}',
                                                 json=args, headers={'Authorization': f'Bearer {token}'})
                if response.status_code == 401:
                    return {'ok': False, 'error': 'Agente desktop: autenticazione non riuscita.'}
                if response.status_code != 200:
                    return {'ok': False, 'error': 'Agente desktop: richiesta non valida o servizio non disponibile.'}
                result = response.json()
                if action == 'desktop_open_app' and result.get('ok') and result.get('status') == 'launch_requested':
                    application = args['application']
                    name = {'vscode': 'VS Code', 'htop': 'htop'}.get(application, application.capitalize())
                    result['local_reply'] = f'Ho avviato {name}.'
                if action == 'desktop_list_folder' and result.get('ok') and isinstance(result.get('entries'), list):
                    entries = [''.join(c for c in item['name'] if c.isprintable()) for item in result['entries']]
                    lines = ['Contenuto della cartella:', *(f'- {name}' for name in entries)] if entries else ['La cartella è vuota.']
                    if result.get('truncated'):
                        lines.append('L’elenco è parziale.')
                    result['local_reply'] = '\n'.join(lines)
                return result
            except (httpx.HTTPError, ValueError):
                return {'ok': False, 'error': 'Agente desktop non raggiungibile o risposta non valida.'}
        return execute

    for tool in desktop_tools(handler_for):
        tools.register(tool)
