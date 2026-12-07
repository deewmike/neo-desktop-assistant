"""Local, declarative single-asset rendering. No LLM or network calls here."""
import asyncio
import logging

LOG = logging.getLogger('ShowModel')
def select_model(catalog, query):
    matches = catalog.search(query, limit=1, strict=True)
    return matches[0] if matches else None


async def show_model(manager, port, query, spin='no'):
    asset = await asyncio.to_thread(select_model, manager.catalog, query)
    if asset is None:
        LOG.info('Nessun asset per query=%r', query)
        return {'ok': False, 'local_reply': 'Non ho trovato un modello corrispondente nella libreria locale.'}
    title = str(asset.get('name') or asset['id'])[:140]
    manager.apply({'kind': '3d', 'title': title, 'objects': [{
        'id': 'preview', 'geometry': 'asset', 'asset_id': asset['id'],
        'position': [0, 0.6, 0], 'size': [2, 2, 2],
        'spin': 0.6 if spin == 'yes' else 0,
    }]})
    try:
        await manager.open_browser(port)
    except (OSError, RuntimeError) as exc:
        LOG.warning('Apertura browser non riuscita: %s', type(exc).__name__)
    LOG.info('query=%r asset=%s revision=%s', query, asset['id'], manager.revision)
    return {'ok': True, 'asset_id': asset['id'], 'revision': manager.revision,
            'local_reply': 'Modello pronto nel visualizzatore.'}
