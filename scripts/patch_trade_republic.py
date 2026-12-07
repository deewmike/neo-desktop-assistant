"""Apply the small NEO-specific delta to a clean, pinned upstream checkout."""
import re
import shutil
import subprocess
import sys
from pathlib import Path

PIN = 'f1c208539350525d368afad4e520e65693edc82c'


def patch(root):
    root = Path(root)
    head = subprocess.check_output(['git', '-C', str(root), 'rev-parse', 'HEAD'], text=True).strip()
    if head != PIN or subprocess.check_output(['git', '-C', str(root), 'status', '--porcelain']):
        raise SystemExit('Expected a clean checkout of ' + PIN)
    pkg = root / 'trade_republic_uapi'
    cli = (pkg / 'cli.py').read_text()
    cli = re.sub(r'def run_background_server\(port: int\):.*?\n\ndef main\(',
                 'def run_background_server(port: int):\n    start_api_server(port)\n\ndef main(',
                 cli, count=1, flags=re.S)
    start = cli.index('                    console.print(', cli.index('api_key = secrets.token_urlsafe'))
    end = cli.index('                    srv_env', start)
    cli = cli[:start] + ('                    fd = os.open("data/api.key.new", '
                         'os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)\n'
                         '                    with os.fdopen(fd, "w") as key_file:\n'
                         '                        key_file.write(api_key + "\\n")\n'
                         '                    os.replace("data/api.key.new", "data/api.key")\n') + cli[end:]
    start = cli.index('                    local_ip = get_local_ip()')
    end = cli.index('                    with open(server_log_path', start)
    cli = cli[:start] + '                    console.print(f"Read-only API: http://127.0.0.1:{port}")\n\n' + cli[end:]
    start = cli.index('                    time.sleep(2)', cli.index('subprocess.Popen'))
    end = cli.index('                    sys.exit(0)', start)
    cli = cli[:start] + cli[end:]
    cli = cli.replace('def run():\n    ensure_chromium_installed()\n', 'def run():\n')
    cli = cli.replace('            console.print_exception()', '            console.print("Trade Republic login failed.")')
    cli = cli.replace('f"[bold white]Error during capture or decoding: {e}[/bold white]\\n"',
                      '"[bold white]Trade Republic login failed.[/bold white]\\n"')
    cli = cli.replace('from trade_republic_uapi.api_server import start_api_server',
                      'from trade_republic_uapi.api_server import start_api_server\n'
                      'from trade_republic_uapi.fetch import decode_cookie')
    cli = cli.replace('                    _ = context.storage_state(path=auth_path)',
                      '                    state = context.storage_state()\n'
                      '                    claims = next((c["value"] for c in state["cookies"] '
                      'if c["name"] == "tr_claims"), "")\n'
                      '                    if not claims or float(decode_cookie(claims).get("exp", 0)) <= time.time():\n'
                      '                        console.print("Trade Republic session not confirmed.")\n'
                      '                        return\n'
                      '                    _ = context.storage_state(path=auth_path)')
    (pkg / 'cli.py').write_text(cli)

    api = (pkg / 'api_server.py').read_text()
    start = api.index('            for categories in account_portfolio["categories"]:')
    end = api.index('            result[account["securitiesAccountNumber"]]', start)
    # Position metadata about dividends/analysts refers to the instrument, not the user.
    # Dropping these extra requests also removes a serial upstream call per position.
    api = api[:start] + api[end:]
    api = api.replace('def start_api_server(port: int):\n    uvicorn.run(app, host="0.0.0.0", port=port, log_level="warning")',
                      'from .finance_guard import attach\n\nattach(app, verify_api_key)\n\n'
                      'def start_api_server(port: int):\n'
                      '    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning", access_log=False)')
    (pkg / 'api_server.py').write_text(api)

    fetch = (pkg / 'fetch.py').read_text()
    fetch = fetch.replace('import base64\n', 'import asyncio\nimport base64\n')
    fetch = fetch.replace('import httpx\n', 'import httpx\nfrom fastapi import HTTPException\n')
    fetch = fetch.replace('with httpx.Client(cookies=cookies, headers=headers) as client:',
                          'with httpx.Client(cookies=cookies, headers=headers, trust_env=False, timeout=8) as client:')
    fetch = fetch.replace('            print(f" Échec ({response.status_code}) : {response.text}")',
                          '            if response.status_code in {401, 403, 429}:\n'
                          '                raise HTTPException(429 if response.status_code == 429 else 410)')
    fetch = fetch.replace('async def call_tr_ws_api(', 'async def _call_tr_ws_api(')
    fetch = fetch.replace('        additional_headers=headers,', '        additional_headers=headers,\n        proxy=None,')
    fetch += '''
\nasync def call_tr_ws_api(command, id):
    try:
        async with asyncio.timeout(8):
            return await _call_tr_ws_api(command, id)
    except websockets.exceptions.InvalidStatus as exc:
        code = exc.response.status_code
        if code in {401, 403, 429}:
            raise HTTPException(429 if code == 429 else 410) from None
        raise HTTPException(502) from None
'''
    (pkg / 'fetch.py').write_text(fetch)
    shutil.copyfile(Path(__file__).resolve().parents[1] / 'finance' / 'sidecar_guard.py',
                    pkg / 'finance_guard.py')


if __name__ == '__main__':
    patch(sys.argv[1])
