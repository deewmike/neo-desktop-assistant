import asyncio
import json
from core.router import Route
from tools.tool_manager import Tool,string
from .show_model_tool import show_model
from .show_scene_tool import show_scene

PROMPT = '''Asset esistenti isolati: show_model/show_scene con nomi brevi italiani o inglesi; ricerca locale e turno concluso. Per spiegazioni o altre azioni insieme alla scena usa render_visual.
render_visual: geometrie schematiche, vincoli di posizione, simulazioni, grafici, formule e diagrammi. Per gli asset usa gli ID di search_models. Modifiche: render_state, poi edit_visual. Conferma lo stato sul server; il browser renderizza separatamente.'''
EXAMPLES = '''Il campo description contiene il JSON serializzato, incluso title. Contenuto per kind: 3d={"title":"Cubo","objects":[{"id":"cube","geometry":"box","position":[0,1,0],"size":[1,1,1],"color":"#ff0000","spin":0.6}]}; geometrie box,sphere,cylinder,cone,torus,plane,asset (asset_id obbligatorio per asset). chart={"title":"Grafico","chart_type":"line","series":[{"name":"f","x":[1,2],"y":[1,4]}]}; diagram={"title":"Flusso","source":"flowchart TD\\nA --> B"}; formula={"title":"Formula","source":"x^2"}.'''
def register_render_tools(tools, manager, port):
    async def show(args,ctx):
        return await show_model(manager, port, args['query'], args.get('spin','no'))
    async def scene(args,ctx):
        return await show_scene(manager, port, args['objects'], args.get('title'), args.get('layout','auto'))
    async def render(args,ctx):
        try:
            spec=json.loads(args['description'])
            if not isinstance(spec,dict): raise ValueError('Atteso oggetto JSON')
            spec['kind']=args['kind']; manager.apply(spec)
        except (ValueError,TypeError,KeyError) as e: return {'ok':False,'error':str(e)[:400]}
        await manager.open_browser(port)
        result = {'ok': True, 'revision': manager.revision, 'title': manager.document.title,
                  'objects': [o.id for o in manager.document.objects]}
        label = {'chart': 'Grafico pronto', 'formula': 'Formula pronta'}.get(args['kind'])
        if label:
            result['local_reply'] = f'{label} nel visualizzatore.'
        return result
    async def search(args,ctx):
        matches = await asyncio.to_thread(manager.catalog.search, args['query'], 8)
        return {'ok':True,'models':[{k:v for k,v in asset.items() if k!='file'} for asset in matches]}
    async def state(args,ctx): return {'ok':True,'document':manager.document.model_dump(mode='json')}
    async def edit(args,ctx):
        try: manager.edit(args['operation'],args.get('object_id'),json.loads(args.get('changes','{}')))
        except (ValueError,TypeError,KeyError) as e: return {'ok':False,'error':str(e)[:400]}
        await manager.open_browser(port)
        return {'ok':True,'revision':manager.revision}
    tools.tools.pop('render_visual',None)
    tools.register(Tool('show_model',Route.VISUAL,'Mostra un asset 3D esistente e conclude il turno. Non usare per scene o geometrie. Nessuna ricerca preliminare.',{'query':string('Nome breve del modello in italiano o inglese',150),'spin':string('Rotazione automatica',3,enum=['yes','no'])},['query'],show))
    tools.register(Tool('show_scene',Route.VISUAL,'Mostra più asset esistenti in una scena semplice e conclude il turno. Esclude spiegazioni, geometrie e posizioni precise. Nessuna ricerca preliminare.',{'objects':string('Lista JSON come STRINGA: [{"query":"house"},{"query":"tree","count":2}]. Per ogni elemento query, count opzionale, size opzionale (dimensione relativa), spin opzionale booleano. Max 24 oggetti totali.',4000),'title':string('Titolo',140),'layout':string('Disposizione automatica, fila o griglia',4,enum=['auto','row','grid'])},['objects'],scene))
    tools.register(Tool('render_visual',Route.VISUAL,'Crea visualizzazione dichiarativa. '+EXAMPLES,{'kind':string('Tipo',20,enum=['3d','chart','diagram','formula']),'description':string('STRINGA JSON valida conforme agli esempi, senza kind',12000)},['kind','description'],render))
    tools.register(Tool('search_models',Route.VISUAL,'Cerca modelli 3D già scaricati nel catalogo locale.',{'query':string('Oggetto da cercare, in italiano o inglese',150)},['query'],search))
    tools.register(Tool('render_state',Route.VISUAL,'Leggi lo stato della scena prima di modificarla.',{},[],state))
    tools.register(Tool('edit_visual',Route.VISUAL,'Modifica scena: changes è JSON stringa. add: oggetto completo; update: proprietà parziali; remove: object_id; clear: svuota.',{'operation':string('Operazione',15,enum=['add','update','remove','clear']),'object_id':string('ID oggetto',40),'changes':string('JSON stringa con proprietà',4000)},['operation'],edit))
