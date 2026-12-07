import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import AsyncMock, patch
from xml.etree import ElementTree
from zipfile import ZipFile

import httpx
from actions.desktop_agent import DesktopActions, ensure_token, make_app
from actions.desktop_protocol import read_token
from actions.local_executor import LocalExecutor
from config.settings import Settings
from providers.base_provider import ToolCall
from tools.desktop_tools import register_desktop_tools
from tools.tool_manager import ToolManager


class DesktopTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.secret = self.root / '.token'
        token = ensure_token(self.secret)
        self.assertEqual(token, ensure_token(self.secret))
        self.assertEqual(token, read_token(self.secret))
        self.launcher = AsyncMock()
        self.launcher.execute.return_value = {'status': 'launch_requested'}
        actions = DesktopActions({'documents': self.root}, self.launcher)
        self.transport = httpx.ASGITransport(app=make_app(token, actions))
        self.headers = {'Authorization': f'Bearer {token}'}
        self.client = httpx.AsyncClient(transport=self.transport, base_url='http://127.0.0.1')
        self.addAsyncCleanup(self.client.aclose)

    async def request(self, action, **args):
        return await self.client.post(f'/v1/actions/{action}', json=args, headers=self.headers)

    async def test_auth_and_app_allowlist(self):
        response = await self.client.post('/v1/actions/desktop_open_app', json={'application': 'chrome'})
        self.assertEqual(response.status_code, 401)
        denied = await self.request('desktop_open_app', application='sh')
        self.assertEqual(denied.status_code, 400)
        self.launcher.execute.assert_not_awaited()
        allowed = await self.request('desktop_open_app', application='chrome')
        self.assertTrue(allowed.json()['ok'])
        self.launcher.execute.assert_awaited_once_with('open_application', {'application': 'chrome'})

    async def test_htop_uses_a_fixed_command_in_the_terminal(self):
        response = await self.request('desktop_open_app', application='htop')
        self.assertTrue(response.json()['ok'])
        self.launcher.execute.assert_awaited_once_with('open_application', {'application': 'htop'})
        with patch('actions.local_executor.shutil.which', side_effect=lambda name: f'/usr/bin/{name}'), patch(
            'actions.local_executor.asyncio.create_subprocess_exec'
        ) as launch:
            await LocalExecutor().execute('open_application', {'application': 'htop'})
        self.assertEqual(launch.call_args.args, ('/usr/bin/x-terminal-emulator', '-e', '/usr/bin/htop'))

    async def test_folder_scope_and_launch(self):
        (self.root / 'Studio').mkdir()
        (self.root / 'rimando').symlink_to(self.root.parent, target_is_directory=True)
        listing = await self.request('desktop_list_folder', root='documents')
        self.assertEqual(listing.json()['entries'], [{'name': 'Studio', 'kind': 'folder'}])
        for path in ('../', '/tmp', 'rimando', '.token'):
            denied = await self.request('desktop_list_folder', root='documents', path=path)
            self.assertFalse(denied.json()['ok'])
        process = AsyncMock()
        with patch('actions.desktop_agent.asyncio.create_subprocess_exec', return_value=process) as launch:
            result = await self.request('desktop_open_folder', root='documents', path='Studio')
        self.assertTrue(result.json()['ok'])
        self.assertEqual(launch.call_args.args, ('xdg-open', str(self.root / 'Studio')))

    async def test_documents_and_no_overwrite(self):
        for path in ('Appunti.txt', 'Appunti.md', 'Appunti.docx'):
            created = await self.request('desktop_write_document', root='documents', path=path, content='A & B\nSeconda riga')
            self.assertTrue(created.json()['ok'], created.text)
            duplicate = await self.request('desktop_write_document', root='documents', path=path, content='Sostituito')
            self.assertFalse(duplicate.json()['ok'])
        self.assertEqual((self.root / 'Appunti.txt').read_text(), 'A & B\nSeconda riga')
        with ZipFile(self.root / 'Appunti.docx') as package:
            tree = ElementTree.fromstring(package.read('word/document.xml'))
            self.assertEqual([node.text for node in tree.findall('.//{*}t')], ['A & B', 'Seconda riga'])

    async def test_registered_tool_calls_agent(self):
        manager = ToolManager(Settings(), None, None)
        self.addAsyncCleanup(manager.close)
        register_desktop_tools(manager)
        real_client = httpx.AsyncClient

        def local_client(**kwargs):
            return real_client(transport=self.transport, **kwargs)

        call = ToolCall('1', 'desktop_list_folder', json.dumps({'root': 'documents'}))
        with patch.dict('os.environ', {'NEO_DESKTOP_TOKEN_FILE': str(self.secret),
                                       'NEO_DESKTOP_URL': 'http://127.0.0.1:8766'}), patch(
            'tools.desktop_tools.httpx.AsyncClient', side_effect=local_client
        ):
            result = await manager.execute(call, 'test')
        self.assertTrue(result['ok'])
