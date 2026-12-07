import asyncio, json, logging, time
from concurrent.futures import ThreadPoolExecutor
from memory.database import Database
from memory.embeddings import E5Encoder
from memory.retriever import retrieve
from memory.extractor import extract, allowed, BLOCK

class MemoryManager:
    def __init__(self, settings, encoder_factory=E5Encoder):
        self.s=settings; self.factory=encoder_factory
        self.pool=ThreadPoolExecutor(max_workers=1,thread_name_prefix='neo-memory')
        self.db=None; self.encoder=None; self.task=None
        self.queue=asyncio.Queue(maxsize=16); self.busy=0
        self.logger=logging.getLogger('Memory')
    async def run(self, fn, *args):
        return await asyncio.get_running_loop().run_in_executor(self.pool,fn,*args)
    def _open(self):
        self.db=Database(self.s.db)
        try: self.encoder=self.factory(self.s.model_dir,self.s.threads)
        except Exception as e: self.logger.warning('Embedding non disponibile (%s): solo FTS5',type(e).__name__)
    async def start(self):
        if not self.s.enabled: return
        await self.run(self._open)
        self.task=asyncio.create_task(self._background())
    def _vec(self,text):
        if self.encoder: return self.encoder.model_id,self.encoder.encode(text)
        return None,None
    def _save(self,text,category,source,explicit=False):
        if not allowed(text): raise ValueError('Ricordo non valido o potenzialmente sensibile')
        model,vec=self._vec(text)
        return self.db.save(text.strip(),category,source,model,vec,explicit)
    async def save(self,text,category='fact',source='manual',explicit=True):
        return await self.run(self._save,text,category,source,explicit)
    async def search(self,query):
        if not self.db: return []
        return await self.run(retrieve,self.db,self.encoder,query,self.s)
    async def context(self,session,question,recent):
        if not self.s.cloud_context or not self.db: return []
        query=question
        if len(question.split())<=6 and recent and any(w in question.lower().split() for w in ('lui','lei','suo','sua','ha','quanti','quante','quale')):
            query=recent[-1][0][:500]+' '+question
        start=time.perf_counter(); result=await self.search(query)
        self.logger.info('Recupero: %d ricordi in %.3f s',len(result),time.perf_counter()-start)
        return result
    async def list(self):
        return await self.run(lambda:[{'id':r['id'],'content':r['content'],'category':r['category'],'source':r['source']} for r in self.db.rows()])
    async def update(self,mid,text):
        if not allowed(text): raise ValueError('Ricordo non valido')
        def op():
            model,v=self._vec(text); return self.db.update(mid,text.strip(),model,v)
        return await self.run(op)
    async def delete(self,mid): return await self.run(self.db.delete,mid)
    async def reindex(self):
        def op():
            if not self.encoder: raise RuntimeError('Modello embedding non disponibile')
            import numpy as np
            with self.db.db:
                for r in self.db.rows():
                    if r['model']==self.encoder.model_id and r['vector']: continue
                    v=self.encoder.encode(r['content'])
                    self.db.db.execute('UPDATE memories SET model=?,vector=? WHERE id=?',(self.encoder.model_id,np.asarray(v,dtype='<f4').tobytes(),r['id']))
        await self.run(op)
    def after_turn(self,session,question,answer):
        if not self.db or not (self.s.auto_save or self.s.archive): return
        if BLOCK.search(question) or BLOCK.search(answer): return
        try: self.queue.put_nowait((session,question,answer))
        except asyncio.QueueFull: self.logger.warning('Coda memoria piena: turno non salvato')
    async def _background(self):
        while True:
            session,q,a=await self.queue.get()
            try:
                if self.s.archive: await self.run(self.db.archive,session,q,a)
                if self.s.auto_save:
                    while self.busy: await asyncio.sleep(.2)
                    # No cloud extraction. May overlap a subsequent turn once started.
                    for text,category in await extract(self.s,q):
                        while self.busy: await asyncio.sleep(.2)
                        await self.save(text,category,'automatic',False)
            except Exception as e: self.logger.warning('Memoria background: %s',type(e).__name__)
            finally: self.queue.task_done()
    async def close(self):
        if self.task:
            try: await asyncio.wait_for(self.queue.join(),2)
            except TimeoutError: self.logger.warning('Lavori memoria ancora pendenti: annullati')
            self.task.cancel(); await asyncio.gather(self.task,return_exceptions=True)
        if self.db: await self.run(self.db.close); self.db=None
        await asyncio.to_thread(self.pool.shutdown,wait=True)
