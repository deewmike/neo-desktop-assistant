import json, re, logging
from urllib.parse import urlparse
import httpx
from config.memory_prompts import EXTRACT_PROMPT

CATEGORIES={'fact','preference','project','episode'}
LOGGER=logging.getLogger('MemoryExtractor')
SCHEMA={'type':'object','properties':{'memories':{'type':'array','maxItems':3,'items':{'type':'object','properties':{'content':{'type':'string','minLength':3,'maxLength':500},'category':{'type':'string','enum':sorted(CATEGORIES)}},'required':['content','category'],'additionalProperties':False}}},'required':['memories'],'additionalProperties':False}
BLOCK=re.compile(r'password|passwort|api[ _-]?key|token di accesso|chiave privata|secret|credenzial|codice fiscale|iban|numero di carta|diagnosi|patologia|sk-[\w-]{12,}|gsk_[\w-]{12,}|bearer\s+\S+',re.I)

def allowed(text):
    return isinstance(text,str) and 3<=len(text.strip())<=500 and not BLOCK.search(text)

async def extract(settings, question):
    if BLOCK.search(question) or re.search(r'\b(dimentica|cancella|elimina|rettifica|correggi)\b',question,re.I): return []
    url=urlparse(settings.ollama_url)
    if url.scheme!='http' or url.hostname not in {'localhost','127.0.0.1','::1'} or url.username or url.password: raise ValueError('Estrazione consentita solo su Ollama locale')
    LOGGER.info('Estrazione Ollama avviata')
    async with httpx.AsyncClient(timeout=45,trust_env=False) as client:
        res=await client.post(settings.ollama_url.rstrip('/')+'/api/chat',json={'model':settings.ollama_model,'stream':False,'think':False,'format':SCHEMA,'options':{'temperature':0,'num_predict':384,'num_thread':settings.threads},'messages':[{'role':'system','content':EXTRACT_PROMPT},{'role':'user','content':question[:4000]}]})
        res.raise_for_status()
    data=json.loads(res.json()['message']['content'])
    if not isinstance(data,dict) or not isinstance(data.get('memories'),list):
        LOGGER.warning('Ollama ha restituito uno schema memoria non valido')
        return []
    items=data['memories']
    result=[(x['content'].strip(),x['category']) for x in items[:3] if isinstance(x,dict) and allowed(x.get('content')) and isinstance(x.get('category'),str) and x['category'] in CATEGORIES]
    LOGGER.info('Ricordi validi estratti: %d', len(result))
    return result
