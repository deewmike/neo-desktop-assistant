"""Timer tools expose deterministic operations to the orchestrator and routines."""
import json
import math
import re
import time
from core.router import Route
from tools.tool_manager import Tool, string

PROMPT = '''Per timer e promemoria relativi usa gli strumenti timer. Converti la durata in secondi. Se il timer è ambiguo elenca quelli attivi e chiedi quale; non inventare ID. Usa timer_clear solo su richiesta esplicita di annullare tutti i timer. Chiedi i dati mancanti. Quando chiami uno strumento, aspetta l'esito prima di scrivere una conferma.'''

BINDING_PROMPT = '''Per associare una routine o un’azione alla scadenza, prima crea o identifica il timer e recupera le azioni registrate o la routine. Usa timer_prepare_action con binding JSON (routine: {"type":"routine","id":"..."}; azione: {"type":"action","name":"...","params":{...}}). Descrivi l’associazione e chiedi di dire Confermo; solo nel turno successivo usa timer_confirm_action. Non avviare subito l’azione richiesta per dopo.'''


def _duration(seconds):
    hours, seconds = divmod(int(seconds), 3600)
    minutes, seconds = divmod(seconds, 60)
    parts = [f'{value} {singular if value == 1 else plural}' for value, singular, plural in (
        (hours, 'ora', 'ore'), (minutes, 'minuto', 'minuti'), (seconds, 'secondo', 'secondi'),
    ) if value]
    return ' e '.join(parts)


def timer_read_query(question):
    text = ' '.join(question.casefold().strip(' .!?').split())
    if re.fullmatch(r'(?:(?:quali|che) (?:sono i )?timer (?:sono )?attivi|(?:elenca|mostrami|dimmi) (?:i )?timer attivi)', text):
        return ''
    named = re.fullmatch(r'(?:quanto manca|quanto tempo manca|quanto tempo resta) al (?:mio )?timer(?:(?: di)? ([\w -]{1,60}))?', text)
    if named and not (named[1] and re.search(r'\b(?:e|poi|anche)\s+(?:apri|chiudi|aggiungi|pausa|annulla|imposta|modifica|mostra)\b', named[1])):
        return named[1] or '*'
    return None


def _timer_listing(items, selector):
    active = [timer for timer in items if timer['status'] in {'running', 'paused'}]
    if selector not in {'', '*'}:
        active = [timer for timer in active if timer['name'].casefold() == selector]
    if not active:
        return 'Non risultano timer attivi' + (f' con nome «{selector}».' if selector not in {'', '*'} else '.')
    if selector and len(active) > 1:
        return 'Quale timer intendi? ' + ', '.join(f"«{timer['name']}»" for timer in active) + '.'
    lines = []
    for timer in active:
        seconds = max(0, math.ceil(timer['remaining']))
        duration = _duration(seconds) or 'zero secondi'
        state = ' (in pausa)' if timer['status'] == 'paused' else ''
        lines.append(f"{timer['name']}{state}: {duration} rimanenti.")
    return '\n'.join(lines)


def register_timer_tools(tools, manager):
    drafts = {}
    def seconds(): return {'type':'integer','minimum':1,'maximum':31536000,'description':'Durata in secondi'}
    async def create(a, ctx):
        timer = manager.create(a['seconds'], a.get('name', ''), a.get('message', ''))
        label = 'Promemoria' if timer['message'] else 'Timer'
        name = f" «{timer['name']}»" if timer['name'] != 'Timer' else ''
        reply = f"{label}{name} impostato per {_duration(timer['duration'])}."
        if timer['message']:
            reply += f" Ti ricorderò: {timer['message']}"
        return {'ok': True, 'timer': timer, 'local_reply': reply}
    async def listing(a, ctx):
        items = manager.list()
        result = {'ok': True, 'timers': items}
        if (selector := timer_read_query(ctx.user_text)) is not None:
            result['local_reply'] = _timer_listing(items, selector)
        return result
    async def modify(a,ctx):
        try: return {'ok':True,'timer':manager.change(a['id'],a['operation'],a.get('seconds',0))}
        except ValueError as exc: return {'ok':False,'error':str(exc)}
    async def clear(a,ctx):
        text=ctx.user_text.casefold()
        if not any(w in text for w in ('tutti','tutte','all')): return {'ok':False,'error':'Richiedi esplicitamente tutti i timer.'}
        items=[x for x in manager.list() if x['status'] in ('running','paused')]
        for item in items: manager.change(item['id'],'delete')
        return {'ok':True,'cancelled':len(items)}
    async def prepare_action(a,ctx):
        try:
            binding=json.loads(a['binding'])
            if not isinstance(binding,dict) or not manager.get(a['id']): raise ValueError('Timer o azione non valida')
            # No action is armed before the user's subsequent confirmation.
            drafts[ctx.session_id]=(time.monotonic(),a['id'],binding)
            return {'ok':True,'confirmation_required':True,'message':'Descrivi l’azione e chiedi di rispondere Confermo.'}
        except (ValueError,TypeError) as exc: return {'ok':False,'error':str(exc)}
    async def confirm_action(a,ctx):
        if not re.fullmatch(r'\s*(?:s[ìi][, ]+)?confermo[.!]?\s*',ctx.user_text,re.I): return {'ok':False,'error':'Rispondi Confermo in un nuovo turno.'}
        draft=drafts.pop(ctx.session_id,None)
        if not draft or time.monotonic()-draft[0]>600: return {'ok':False,'error':'Nessuna associazione in attesa.'}
        try:
            manager.associate(draft[1],draft[2],confirmed=True)
            return {'ok':True,'message':'Azione associata alla scadenza.'}
        except (ValueError,TypeError,KeyError) as exc: return {'ok':False,'error':str(exc)}
    def reg(name,desc,props,required,fn): tools.register(Tool(name,Route.ACTION,desc,props,required,fn))
    reg('timer_create','Avvia un timer o promemoria senza attendere la scadenza.',{'seconds':seconds(),'name':string('Nome del timer',120),'message':string('Messaggio da pronunciare alla scadenza',500)},['seconds'],create)
    reg('timer_list','Elenca timer e tempo rimanente.',{},[],listing)
    reg('timer_change','Metti in pausa, riprendi, prolunga, posticipa o annulla un timer.',{'id':string('ID del timer ottenuto da timer_list',100),'operation':string('Operazione',10,enum=['pause','resume','add','snooze','delete']),'seconds':seconds()},['id','operation'],modify)
    reg('timer_clear','Annulla tutti i timer attivi su richiesta esplicita.',{},[],clear)
    reg('timer_prepare_action','Prepara una proposta di azione o routine alla scadenza; richiede conferma successiva.',{'id':string('ID del timer',100),'binding':string('Oggetto JSON con azione o routine',4000)},['id','binding'],prepare_action)
    reg('timer_confirm_action','Associa la proposta solo dopo un esplicito Confermo.',{},[],confirm_action)
    return drafts
