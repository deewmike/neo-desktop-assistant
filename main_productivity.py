"""NEO terminal UI, built for the existing Linux project."""
import asyncio
import logging
import os
import sys
import time
from uuid import uuid4

from actions.action_manager import ActionManager
from actions.local_executor import LocalExecutor, NeoExecutor
from clipboard.service import ClipboardService
from clipboard.tools import ClipboardTools
from config.audio_settings import AudioSettings
from config.memory_settings import MemorySettings
from config.settings import Settings
from config.tts_settings import TTSSettings
from config.vision_settings import VisionSettings
from core import context_manager as base_context
from core.ai_manager import AIManager
from core.diagnostics import enabled, trace
from core.event_bus import EventBus
from core.events import Event, EventType
from core.ipc_bridge import IPCBridge
from core.orchestrator import Orchestrator
from core.output_manager import OutputManager
from core.supervisor import ProcessConfig, ProcessSupervisor
from finance.manager import FinanceManager
from finance.tools import FinanceTools
from memory.cli import handle_memory
from memory.context import MemoryContext
from memory.memory_manager import MemoryManager
from productivity.home_state import HomeState
from productivity.service import Productivity
from productivity.tools import PROMPT as PRODUCTIVITY_PROMPT
from productivity.tools import register_productivity_tools
from rendering.render_manager import RenderManager
from rendering.server import LocalServer
from rendering.tools import PROMPT as RENDER_PROMPT
from rendering.tools import register_render_tools
from routines.conversation import register_routine_tools
from routines.manager import RoutineManager
from timers.manager import TimerManager
from timers.tools import register_timer_tools
from tools.desktop_tools import register_desktop_tools
from tools.memory_tools import register_memory_tools
from tools.tool_manager import ToolManager
from vision.events import VisionEventType
from workers.stt_worker import stt_worker
from workers.tts_worker import tts_worker
from workers.vision_worker import vision_worker


class PrivateProductivityContext(MemoryContext):
    private_turn = False
    calendar_turn = False

    async def prepare_messages(self, session, question):
        self.private_turn = False
        self.calendar_turn = False
        return await super().prepare_messages(session, question)

    def commit(self, session_id, question, answer):
        if self.calendar_turn:
            base_context.ContextManager.commit(self, session_id, question, answer)
        elif not self.private_turn:
            super().commit(session_id, question, answer)


def _print_completion(payload, routes):
    print()
    if payload['status'] != 'ok':
        print('Interrotta.' if payload['status'] == 'cancelled' else f"Errore: {payload.get('error')}")
    route = ' → '.join(dict.fromkeys(routes)) or '-'
    ttft = payload.get('ttft')
    latency = f'{ttft:.3f} s' if ttft is not None else 'n/d'
    usage = payload.get('usage') or {}
    def count(key):
        value = usage.get(key)
        return value if value is not None else 'n/d'

    print(
        f"[Route: {route} | Provider: {payload.get('provider') or '-'} | "
        f"Input: {count('input_tokens')} | Output: {count('output_tokens')} | "
        f"Thinking: {count('thinking_tokens')} | Cache: {count('cached_tokens')} | "
        f"Chiamate: {usage.get('calls', 0)} | TTFT: {latency} | "
        f"Totale: {payload.get('elapsed', 0):.3f} s]"
    )
    estimate = usage.get('prompt_est_local')
    if estimate:
        print(f"[Stima locale | Sistema: {estimate['system']} | Tool: {estimate['tools']} | "
              f"Memoria: {estimate['memory']} | Cronologia: {estimate['history']} | "
              f"Risultati tool: {estimate.get('tool_results', 0)} | "
              f"Richiesta: {estimate['request']} | Input stimato: {estimate['input']}]", flush=True)


async def main():
    logging.basicConfig(level=logging.WARNING, format='%(levelname)s:%(name)s:%(message)s')
    settings = Settings.from_env()
    if os.getenv('NEO_ROUTING_DEBUG', '').lower() in {'1', 'true', 'yes', 'on'}:
        logging.getLogger('NEO.Debug').setLevel(logging.DEBUG)
    vision_settings = VisionSettings.from_env()

    bus = EventBus()
    ai = AIManager(settings)
    tools = ToolManager(settings, bus, ai)
    register_desktop_tools(tools)

    renderer = RenderManager()
    render_port = int(os.getenv('NEO_RENDER_PORT', '8765'))
    render_server = LocalServer(renderer, render_port)
    register_render_tools(tools, renderer, render_port)

    memory = MemoryManager(MemorySettings.from_env())
    context = PrivateProductivityContext(settings.history_turns, memory)
    routines = RoutineManager(os.getenv("NEO_ROUTINES_DB", "data/routines.sqlite3"), tools)
    home_state = HomeState(bus)
    productivity = Productivity(routines, home_state=home_state)

    try:
        clipboard = ClipboardService.from_env()
    except (ValueError, KeyError, TypeError, OSError) as exc:
        logging.getLogger('Clipboard').warning('Configurazione non valida (%s)', type(exc).__name__)
        clipboard = None
    clipboard_tools = ClipboardTools(clipboard, context) if clipboard else None
    if clipboard_tools:
        productivity.clipboard = clipboard
        clipboard_tools.register(tools)

    try:
        finance = FinanceManager.from_env()
    except (ValueError, KeyError, TypeError, OSError) as exc:
        logging.getLogger('Finance').warning('Configurazione non valida (%s)', type(exc).__name__)
        finance = None
    finance_tools = FinanceTools(finance, productivity.open) if finance else None
    if finance_tools:
        productivity.finance = finance
        finance_tools.register(tools)

    timers = TimerManager(productivity.store)
    productivity.timers = timers
    timer_drafts = register_timer_tools(tools, timers)
    routines.register_tool("timer_create")
    timers.bind_actions(tools, routines)
    register_productivity_tools(tools, productivity, context)
    register_memory_tools(tools, memory)
    routine_drafts = register_routine_tools(tools, routines)

    orchestrator = Orchestrator(bus, ai, tools, context, settings, use_dispatcher=True)
    orchestrator.tool_instructions = (
        (('show_model', 'show_scene', 'render_', 'search_models', 'edit_visual'), RENDER_PROMPT),
        (('agenda_', 'email_'), PRODUCTIVITY_PROMPT),
    )
    orchestrator.timers = timers
    orchestrator.clipboard = clipboard_tools
    orchestrator.finance = finance_tools
    orchestrator.timer_drafts = timer_drafts
    orchestrator.routines = routines
    orchestrator.routine_drafts = routine_drafts
    output = OutputManager(bus, tts_enabled=True)

    supervisor = ProcessSupervisor()
    incoming = supervisor.ctx.Queue()
    control = supervisor.ctx.Queue()
    tts_control = supervisor.ctx.Queue()
    cancel_audio = supervisor.ctx.Event()
    bridge = IPCBridge(bus, incoming)
    supervisor.register(ProcessConfig(
        'STT', stt_worker, (control, incoming, AudioSettings.from_env()), max_restarts=2,
    ))
    bridge.register_worker('TTS', tts_control, [EventType.SPEAK_REQUEST])
    supervisor.register(ProcessConfig(
        'TTS', tts_worker, (tts_control, incoming, cancel_audio, TTSSettings.from_env()), auto_restart=False,
    ))
    supervisor.register(ProcessConfig(
        'VISION', vision_worker, (incoming, vision_settings), auto_restart=False,
    ))

    # Hold the mic while the TTS model loads (also prevents early wake-word turns).
    control.put_nowait('busy')
    events = bus.subscribe(
        EventType.SPEAK_COMPLETED, EventType.LLM_TOKEN, EventType.LLM_COMPLETED, EventType.ROUTE_SELECTED,
        EventType.USER_REQUEST, EventType.WORKER_READY, EventType.WORKER_STOPPED,
        EventType.WAKE_WORD, EventType.WAKE_READY, EventType.SPEECH_STARTED, EventType.SPEECH_ENDED,
        EventType.ERROR, EventType.GESTURE_DETECTED, VisionEventType.PRESENCE_CHANGED,
        VisionEventType.ACTION_RESULT,
    )
    lines = asyncio.Queue()
    actions = ActionManager(bus, vision_settings.bindings, {
        'neo': NeoExecutor(lines.put_nowait), 'local': LocalExecutor()
    })
    loop = asyncio.get_running_loop()
    fd = sys.stdin.fileno()

    tts_ready = mic_ready = False
    mic_active = transcribing = False
    active = None
    llm_done = tts_done = False
    turn_started = None
    routes = []
    notification_id = None
    last_notification_attempt = 0.0

    async def notify(row):
        nonlocal active, llm_done, tts_done, turn_started, routes
        nonlocal notification_id, last_notification_attempt
        if active or mic_active or transcribing or not tts_ready or not mic_ready or not lines.empty():
            return
        if time.monotonic() - last_notification_attempt < 10:
            return
        last_notification_attempt = time.monotonic()
        if not await asyncio.to_thread(productivity.store.claim_voice, row['id']):
            return
        if active or mic_active or transcribing or not lines.empty():
            await asyncio.to_thread(productivity.store.retry_voice, row['id'])
            return
        notification_id = row['id']
        active = 'notification-' + str(uuid4())
        memory.busy = 1
        llm_done, tts_done = True, False
        turn_started = time.time()
        routes = []
        control.put_nowait('busy')
        cancel_audio.clear()
        print('\n[AGENDA] '+row['text'], flush=True)
        await bus.publish(Event(EventType.SPEAK_REQUEST,'Productivity',{'text':row['text'], 'chime': row['id'].startswith('timer-')},active))
        await bus.publish(Event(EventType.SPEAK_REQUEST,'Productivity',{'final':True,'status':'ok'},active))

    def read_line():
        line = sys.stdin.readline()
        lines.put_nowait(line if line else None)
        if not line:
            loop.remove_reader(fd)

    def finish_if_ready():
        nonlocal active
        if active and llm_done and tts_done:
            active = None
            memory.busy = 0
            control.put_nowait('idle')
            print('\nTu: ', end='', flush=True)

    def display_vision(event):
        payload = event.payload
        if event.type == EventType.WORKER_READY:
            print('\n[VISION] Pronto. /gestures on per abilitare le azioni.', flush=True)
        elif event.type == EventType.GESTURE_DETECTED:
            if enabled():
                trace('vision.gesture', confidence=round(payload['confidence'], 3))
        elif event.type == VisionEventType.PRESENCE_CHANGED:
            if enabled():
                trace('vision.presence', state=payload['state'])
        elif event.type == EventType.ERROR:
            print(f"\n[VISION] {payload.get('error')}", flush=True)
        elif event.type == EventType.WORKER_STOPPED:
            print('\n[VISION] Worker terminato.', flush=True)

    async def display_tts(event):
        nonlocal tts_ready, tts_done, notification_id
        payload = event.payload
        if event.type == EventType.WORKER_READY:
            tts_ready = True
            print('\n[TTS] Pronto.', flush=True)
            if mic_ready and not active:
                control.put_nowait('idle')
        elif event.type == EventType.ERROR:
            print(f"\n[TTS] {payload.get('error')}", flush=True)
        elif event.type == EventType.WORKER_STOPPED:
            tts_ready = False
            print('\n[TTS] Processo terminato. Riavvia NEO.', flush=True)
            lines.put_nowait(None)
        elif event.type == EventType.SPEAK_COMPLETED and active and event.request_id == active:
            tts_done = True
            if notification_id is not None:
                if payload.get('status') == 'error':
                    await asyncio.to_thread(productivity.store.retry_voice, notification_id)
                notification_id = None
            first = payload.get('first_audio_seconds')
            stamp = payload.get('first_audio_timestamp')
            if first is not None and stamp is not None and turn_started is not None:
                print(f"\n[TTS: {payload['status']} | prima sintesi: {first:.3f} s | richiesta -> primo buffer audio: {max(0,stamp-turn_started):.3f} s]", flush=True)
            else:
                print(f"\n[TTS: {payload.get('status')}]", flush=True)
            finish_if_ready()

    def display_stt(event):
        nonlocal mic_ready, mic_active, transcribing
        nonlocal active, turn_started, routes, llm_done, tts_done
        payload = event.payload
        if event.type == EventType.WORKER_READY:
            mic_ready = True
            if tts_ready and not active:
                control.put_nowait('idle')
            print('\n[MIC] Pronto. /mic per parlare' + (' oppure di Hi Neo, poi attendi e parla.' if payload.get('wake_enabled') else '.'))
        elif event.type == EventType.WORKER_STOPPED:
            mic_ready = mic_active = transcribing = False
        elif event.type == EventType.WAKE_READY:
            print('\n[MIC] Wake word pronta.', flush=True)
        elif event.type == EventType.WAKE_WORD:
            mic_active = not bool(active)
            print('\n[MIC] Parla ora...', flush=True)
        elif event.type == EventType.SPEECH_STARTED:
            print('[MIC] Registrazione...', flush=True)
        elif event.type == EventType.SPEECH_ENDED:
            status = payload.get('status')
            if status == 'transcribing':
                transcribing = True
                print('[MIC] Trascrizione...', flush=True)
            else:
                mic_active = transcribing = False
                if status == 'empty':
                    seconds = payload.get('audio_seconds', '?')
                    rms = payload.get('audio_rms', '?')
                    print(f'[MIC] Nessuna parola riconosciuta (audio: {seconds} s; livello RMS: {rms}). Riprova con /mic.', flush=True)
                elif status != 'cancelled':
                    print(f'[MIC] {status}. Riprova con /mic.', flush=True)
        elif event.type == EventType.ERROR:
            mic_active = transcribing = False
            print(f"[MIC] {payload.get('error')}", flush=True)
        elif event.type == EventType.USER_REQUEST:
            mic_active = transcribing = False
            if not active:
                active = event.request_id
                memory.busy = 1
                llm_done = tts_done = False
                turn_started = event.timestamp
                cancel_audio.clear()
                routes = []
                print(f"Tu (voce): {payload['text']} [STT: {payload['stt_seconds']:.3f} s]", flush=True)
                print('NEO: ', end='', flush=True)

    def display_turn(event):
        nonlocal llm_done
        if active is None or event.request_id != active:
            return

        payload = event.payload
        if event.type == EventType.LLM_TOKEN:
            print(payload['text'], end='', flush=True)
        elif event.type == EventType.ROUTE_SELECTED:
            routes.append(payload['route'])
        elif event.type == EventType.LLM_COMPLETED:
            _print_completion(payload, routes)
            llm_done = True
            if payload['status'] != 'ok':
                cancel_audio.set()
            finish_if_ready()

    async def display_events():
        while True:
            event = await events.get()
            if event.source == 'VISION':
                display_vision(event)
            elif event.type == VisionEventType.ACTION_RESULT:
                payload = event.payload
                detail = payload.get('details') if payload['ok'] else payload.get('error')
                print(f"\n[ACTION] {payload['gesture']} -> {payload['action']}: {detail}", flush=True)
            elif event.source == 'TTS':
                await display_tts(event)
            elif event.source == 'STT':
                display_stt(event)
            elif event.source == 'IPCBridge' and event.type == EventType.ERROR:
                cancel_audio.set()
                print('\n[IPC] Canale dei worker non disponibile. Riavvia NEO.', flush=True)
                lines.put_nowait(None)
            else:
                display_turn(event)

    async def watch_workers():
        vision_failed = False
        # TTS is deliberately not auto-restarted: stale queued speech must not play.
        while True:
            await asyncio.sleep(0.5)
            status = supervisor.get_status()
            if not status.get('VISION', {}).get('alive', False) and not vision_failed:
                vision_failed = True
                actions.disarm()
                actions.presence = 'UNKNOWN'
                print('\n[VISION] Worker non operativo; azioni disabilitate.', flush=True)
            if not status.get('TTS', {}).get('alive', False):
                print('\n[TTS] Worker non operativo. Controlla il log e riavvia.', flush=True)
                lines.put_nowait(None)
                return

    async def read_commands():
        nonlocal active, llm_done, tts_done, turn_started, mic_active, routes

        print('NEO RENDER | /mic, /stop, /reset, /mem, /clipboard, /finance, /gestures on|off|list|reload, exit')
        print('[MIC] Caricamento modelli...')
        print('Tu: ', end='', flush=True)
        while True:
            line = await lines.get()
            if line is None or line.strip().lower() in {'exit', '/exit'}:
                break
            text = line.strip()
            if not text:
                if not active:
                    print('Tu: ', end='', flush=True)
                continue
            if text == '/agenda':
                await productivity.open('calendar')
                continue
            if text == '/clipboard':
                if clipboard is None:
                    print('[CLIPBOARD] Controlla la configurazione.', flush=True)
                    continue
                result = await productivity.open('clipboard')
                if not result['browser_requested']:
                    print('[CLIPBOARD] Non sono riuscito ad aprire il browser.', flush=True)
                continue
            if text == '/finance':
                if finance is None:
                    print('[FINANCE] Modulo disabilitato o configurazione non valida.', flush=True)
                elif not (await productivity.open('finance'))['browser_requested']:
                    print('[FINANCE] Non sono riuscito ad aprire il browser.', flush=True)
                continue
            if text == '/mail':
                await productivity.open('mail')
                continue
            if text == '/gestures on':
                if actions.presence != 'PRESENT':
                    print('[VISION] Attendi lo stato PRESENT prima di abilitare i gesti.')
                else:
                    actions.arm()
                    print('[VISION] Azioni abilitate. Abbassa la mano prima di un nuovo gesto.')
                continue
            if text == '/gestures off':
                actions.disarm()
                print('[VISION] Azioni disabilitate; riconoscimento ancora attivo.')
                continue
            if text == '/gestures list':
                print(f'[VISION] Azioni: {actions.enabled}; presenza: {actions.presence}')
                for name, binding in actions.bindings.items():
                    print(name, binding)
                continue
            if text == '/gestures reload':
                try:
                    actions.reload()
                    print('[VISION] JSON ricaricato. Riabilita con /gestures on.')
                except (ValueError, OSError) as exc:
                    print(f'[VISION] JSON non valido: {exc}. Azioni disabilitate.')
                continue
            if text == '/mic':
                if not mic_ready or not tts_ready:
                    print('[AUDIO] Attendi il caricamento di STT e TTS.')
                elif active or mic_active:
                    print('[MIC] Attendi o usa /stop.')
                else:
                    mic_active = True
                    control.put_nowait('arm')
                continue
            if text == '/stop':
                if transcribing:
                    print('[MIC] Trascrizione locale in corso: attendi il risultato.')
                    continue
                if mic_active:
                    control.put_nowait('cancel')
                    mic_active = False
                    print('[MIC] Registrazione annullata.\nTu: ', end='', flush=True)
                    continue
                if active:
                    cancel_audio.set()
                    await bus.publish(Event(EventType.INTERRUPT,'CLI',{},active))
                    print('\n[STOP] Interruzione richiesta.', flush=True)
                else:
                    print('Nessuna richiesta attiva.\nTu: ',end='',flush=True)
                continue
            if active or mic_active:
                print('\nNEO sta rispondendo: attendi oppure usa /stop.', flush=True)
                continue
            if await handle_memory(text, memory, context):
                print('Tu: ',end='',flush=True)
                continue
            if text in {'/reset','reset'}:
                context.reset('cli')
                if clipboard_tools:
                    clipboard_tools.reset('cli')
                print('Contesto azzerato.\nTu: ',end='',flush=True)
                continue
            if not (tts_ready and mic_ready):
                print('[AUDIO] Attendi il caricamento di STT e TTS.', flush=True)
                continue
            active = str(uuid4())
            memory.busy = 1
            llm_done = tts_done = False
            turn_started = time.time()
            cancel_audio.clear()
            control.put_nowait('busy')
            routes = []
            print('NEO: ',end='',flush=True)
            await bus.publish(Event(EventType.USER_REQUEST,'CLI',{'text':text,'session_id':'cli'},active))

    reader_added = False
    display_task = watch_task = monitor_task = None
    try:
        await render_server.start()
        await timers.start()
        await home_state.start()
        await productivity.start(notify)
        if clipboard:
            await clipboard.start()
        print(f"[PRODUCTIVITY] http://127.0.0.1:{productivity.port}/", flush=True)
        print(f"[RENDER] http://127.0.0.1:{render_port}/", flush=True)
        await memory.start()
        await bridge.start()
        await orchestrator.start()
        await output.start()
        await actions.start()
        display_task = asyncio.create_task(display_events())
        supervisor.start_all()
        monitor_task = asyncio.create_task(supervisor.monitor())
        watch_task = asyncio.create_task(watch_workers())
        loop.add_reader(fd, read_line)  # Linux/Unix terminal
        reader_added = True
        await read_commands()
    finally:
        await timers.close()
        await home_state.stop()
        await productivity.stop()
        if finance:
            await finance.close()
        if clipboard:
            await clipboard.close()
        if reader_added:
            loop.remove_reader(fd)
        cancel_audio.set()
        await actions.stop()
        if watch_task:
            watch_task.cancel()
            await asyncio.gather(watch_task, return_exceptions=True)
        supervisor.running = False
        if monitor_task:
            monitor_task.cancel()
            await asyncio.gather(monitor_task, return_exceptions=True)
        await asyncio.to_thread(supervisor.shutdown)
        await bridge.stop()
        await orchestrator.stop()
        await routines.close()
        await output.stop()
        if display_task:
            display_task.cancel()
            await asyncio.gather(display_task, return_exceptions=True)
        for q in (control, tts_control, incoming):
            q.cancel_join_thread()
            q.close()
        memory.busy = 0
        await memory.close()
        await render_server.stop()
        await tools.close()
        await ai.close()
        bus.close()
        print('\nNEO OFFLINE')


if __name__ == '__main__':
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
