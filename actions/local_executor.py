import asyncio
import shutil
from actions.base_executor import ActionExecutor

# Explicit allowlist. No shell, arbitrary command strings or user-supplied arguments.
APPLICATIONS = {
    'firefox': ('firefox',),
    'chrome': ('google-chrome',),
    'writer': ('libreoffice', '--writer'),
    'calc': ('libreoffice', '--calc'),
    'mousepad': ('mousepad',),
    'thunar': ('thunar',),
    'vscode': ('code',),
    'calculator': ('gnome-calculator',),
    'files': ('nautilus',),
    'terminal': ('x-terminal-emulator',),
    'htop': ('x-terminal-emulator', '-e', 'htop'),
}


class LocalExecutor(ActionExecutor):
    async def execute(self, action, parameters):
        if action != 'open_application' or set(parameters) != {'application'}:
            raise ValueError('Azione locale non autorizzata')
        name = parameters['application']
        if not isinstance(name,str) or name not in APPLICATIONS:
            raise ValueError('Applicazione non autorizzata')
        command = APPLICATIONS[name]
        executable = shutil.which(command[0])
        if not executable:
            raise FileNotFoundError(f'{command[0]} non installato')
        args = command[1:]
        if name == 'htop':
            monitor = shutil.which('htop')
            if not monitor:
                raise FileNotFoundError('htop non installato')
            args = ('-e', monitor)
        process = await asyncio.create_subprocess_exec(executable,*args,
            stdout=asyncio.subprocess.DEVNULL,stderr=asyncio.subprocess.DEVNULL,start_new_session=True)
        return {'application':name,'pid':process.pid,'status':'launch_requested'}


class NeoExecutor(ActionExecutor):
    def __init__(self, submit): self.submit = submit
    async def execute(self, action, parameters):
        if parameters: raise ValueError('Parametri non ammessi')
        if action == 'noop': return {'status':'noop'}
        if action not in {'activate_microphone','interrupt'}: raise ValueError('Azione NEO non autorizzata')
        self.submit('/mic' if action == 'activate_microphone' else '/stop')
        return {'status':'queued'}  # existing CLI owns the half-duplex guard and cancellation state
