"""Build small asset-only scenes locally, with no second LLM round."""
import asyncio
import json
import logging
import math
from .show_model_tool import select_model

LOG = logging.getLogger('ShowScene')
MAX_OBJECTS = 24


def parse_objects(description):
    objects = json.loads(description)
    if not isinstance(objects, list) or not 1 <= len(objects) <= MAX_OBJECTS:
        raise ValueError('Attesa lista JSON di oggetti')
    result = []
    for item in objects:
        if not isinstance(item, dict) or set(item) - {'query','count','size','spin'}:
            raise ValueError('Proprietà oggetto non valide')
        query = item.get('query')
        count = item.get('count', 1)
        size = item.get('size', 1.6)
        spin = item.get('spin', False)
        if not isinstance(query, str) or not query.strip() or len(query) > 150:
            raise ValueError('Query non valida')
        if type(count) is not int or not 1 <= count <= MAX_OBJECTS:
            raise ValueError('Quantità non valida')
        if type(size) not in (int,float) or not math.isfinite(size) or not .1 <= size <= 6:
            raise ValueError('Dimensione non valida')
        if type(spin) is not bool:
            raise ValueError('Rotazione non valida')
        if len(result) + count > MAX_OBJECTS:
            raise ValueError('Massimo 24 oggetti')
        result.extend((query.strip(),float(size),spin) for _ in range(count))
    return result


async def show_scene(manager, port, description, title=None, layout='auto'):
    try:
        requested = parse_objects(description)
        if layout not in ('auto','row','grid'):
            raise ValueError('Disposizione non valida')
    except (ValueError,TypeError,OverflowError,RecursionError):
        return {'ok':False,'local_reply':'Non sono riuscita a interpretare la composizione richiesta.'}
    resolved, missing, cache = [], [], {}
    for query,size,spin in requested:
        if query not in cache:
            cache[query] = await asyncio.to_thread(select_model, manager.catalog, query)
        asset = cache[query]
        if asset is None:
            if query not in missing: missing.append(query)
        else:
            resolved.append((asset,size,spin))
    if missing:
        # Atomic: never silently show a partial scene or replace the active scene.
        LOG.info('Asset mancanti: %r',missing)
        return {'ok':False,'missing':missing,'local_reply':'Non ho trovato nella libreria: '+', '.join(missing)+'. La scena precedente resta invariata.'}
    n = len(resolved)
    columns = n if (layout == 'row' or layout == 'auto' and n <= 4) else math.ceil(math.sqrt(n))
    rows = math.ceil(n/columns)
    # The existing frontend normalizes each asset to a unit bounding box.
    # Allocate enough spacing for a rotating normalized asset, including diagonal.
    step = max(size for _,size,_ in resolved)*1.6 + .2
    objects = []
    for index,(asset,size,spin) in enumerate(resolved):
        row,col = divmod(index,columns)
        row_count = min(columns,n-row*columns)
        objects.append({'id':f'asset_{index+1}','geometry':'asset','asset_id':asset['id'],
                        'position':[(col-(row_count-1)/2)*step,size/2,(row-(rows-1)/2)*step],
                        'size':[size]*3,'spin':.6 if spin else 0})
    # Keep even very wide rows inside the existing schema's position bounds.
    if any(abs(v)>100 for obj in objects for v in obj['position']):
        return {'ok':False,'local_reply':'La scena è troppo larga. Prova con una disposizione a griglia.'}
    manager.apply({'kind':'3d','title':(title or 'Scena 3D')[:140],'objects':objects})
    try:
        await manager.open_browser(port)
    except (OSError,RuntimeError) as exc:
        LOG.warning('Apertura browser non riuscita: %s',type(exc).__name__)
    LOG.info('Scena: %s oggetti, revisione %s',n,manager.revision)
    return {'ok':True,'revision':manager.revision,'count':n,'local_reply':f'Scena con {n} oggetti pronta nel visualizzatore.'}
