import asyncio, json, os, copy, webbrowser
from .schema import Document
from .catalog import Catalog

class RenderManager:
    def __init__(self, catalog=None):
        self.catalog=catalog or Catalog(); self.revision=0
        self.document=Document(kind='empty'); self.opened=False
    def snapshot(self):
        doc=self.document.model_dump(mode='json')
        for o in doc['objects']:
            if o['asset_id']:
                a=self.catalog.items[o['asset_id']]; o['asset_url']='/models/'+a['file']
                o['asset_credit']=str(a['name'])+' · '+str(a['license'])+' · '+str(a['source'])
        return {'revision':self.revision,'document':doc}
    def apply(self, spec):
        doc=Document.model_validate(spec)
        for o in doc.objects:
            if o.asset_id and o.asset_id not in self.catalog.items: raise ValueError('Modello non presente: '+o.asset_id)
        self.document=doc; self.revision+=1
        return self.snapshot()
    def edit(self, operation, object_id=None, changes=None):
        if operation=='clear': return self.apply({'kind':'empty'})
        if self.document.kind!='3d': raise ValueError('Nessuna scena 3D attiva')
        doc=self.document.model_dump(mode='json'); objects=doc['objects']; changes=changes or {}
        if not isinstance(changes,dict): raise ValueError('Modifica non valida')
        if operation=='add': objects.append(changes)
        else:
            index=next((i for i,o in enumerate(objects) if o['id']==object_id),None)
            if index is None: raise ValueError('Oggetto non trovato')
            if operation=='remove': objects.pop(index)
            elif operation=='update':
                if 'id' in changes: raise ValueError('ID immutabile')
                objects[index].update(changes)
            else: raise ValueError('Operazione non supportata')
        if not objects: return self.apply({'kind':'empty'})
        return self.apply(doc)
    async def open_browser(self, port):
        if not self.opened and os.getenv('NEO_RENDER_AUTO_OPEN','true').lower() in ('true','1','yes'):
            self.opened=await asyncio.to_thread(webbrowser.open,f'http://127.0.0.1:{port}/')
