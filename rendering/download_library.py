"""Download a bounded selection from Poly Haven, with explicit user consent."""
import argparse, hashlib, json, re, shutil, time
from pathlib import Path, PurePosixPath
from urllib.parse import urlparse, unquote
import httpx
from .catalog import ASSETS
API='https://api.polyhaven.com'

def safe_relative(name):
    p=PurePosixPath(unquote(name))
    if p.is_absolute() or '..' in p.parts or '\\' in str(p) or ':' in str(p) or not p.parts: raise ValueError('Percorso asset non valido')
    return Path(*p.parts)

def allowed_url(url):
    p=urlparse(url)
    return p.scheme=='https' and p.hostname in ('dl.polyhaven.org','cdn.polyhaven.com','dl.polyhaven.com','cdn.polyhaven.org') and not p.username and not p.password

def files_for(spec):
    if not isinstance(spec,dict) or 'url' not in spec: raise ValueError('Manifest non riconosciuto')
    result=[(safe_relative(Path(urlparse(spec['url']).path).name),spec)]
    for name,value in (spec.get('include') or {}).items():
        if not isinstance(value,dict): raise ValueError('Dipendenza non riconosciuta')
        result.append((safe_relative(name),value))
    seen=set()
    for p,v in result:
        if p.suffix.lower() not in {'.gltf','.glb','.bin','.png','.jpg','.jpeg','.webp','.ktx2','.basis'} or p in seen or not allowed_url(v.get('url','')) or type(v.get('size')) is not int or v['size']<=0: raise ValueError('Manifest non sicuro')
        seen.add(p)
    return result

def fetch_file(client,path,meta):
    path.parent.mkdir(parents=True,exist_ok=True); count=0; digest=hashlib.md5()
    with client.stream('GET',meta['url']) as r:
        r.raise_for_status()
        with path.open('wb') as f:
            for block in r.iter_bytes(256*1024):
                count+=len(block)
                if count>meta['size']: raise ValueError('Dimensione eccedente')
                f.write(block); digest.update(block)
    if count!=meta['size'] or (meta.get('md5') and digest.hexdigest()!=meta['md5']): raise ValueError('Checksum/dimensione errato')

def validate_gltf(path):
    data=json.loads(path.read_text()); base=path.parent.resolve()
    for obj in data.get('buffers',[])+data.get('images',[]):
        uri=obj.get('uri')
        if uri and not uri.startswith('data:'):
            dest=(base/safe_relative(uri)).resolve()
            if not dest.is_relative_to(base) or not dest.is_file(): raise ValueError('Dipendenza glTF assente')

def main():
    p=argparse.ArgumentParser();p.add_argument('--budget-gb',type=float,default=5);p.add_argument('--resolution',choices=['1k','2k','4k'],default='1k');p.add_argument('--max-models',type=int,default=250);p.add_argument('--query',default='');p.add_argument('--accept-terms',action='store_true');a=p.parse_args()
    if not a.accept_terms: p.error('Leggi https://polyhaven.com/our-api e conferma con --accept-terms')
    if not 0<a.budget_gb<=20 or not 1<=a.max_models<=1000:p.error('Limiti non validi')
    root=ASSETS/'polyhaven';root.mkdir(parents=True,exist_ok=True);limit=int(a.budget_gb*1e9)
    # Remove incomplete staging folders from earlier interrupted runs before computing usage.
    for tmp in root.glob('.partial-*'):
        if tmp.is_dir() and not tmp.is_symlink(): shutil.rmtree(tmp)
    used=sum(f.stat().st_size for f in ASSETS.rglob('*') if f.is_file()); downloaded=0
    with httpx.Client(headers={'User-Agent':'NEO-Local-Renderer/0.1 (personal asset library)'},timeout=90,follow_redirects=False) as client:
        r=client.get(API+'/assets',params={'type':'models'});r.raise_for_status();assets=r.json()
        ordered=sorted(assets.items(),key=lambda kv: -int(kv[1].get('download_count',0)))
        for id,meta in ordered:
            if downloaded>=a.max_models or used>=limit:break
            if not re.fullmatch(r'[a-zA-Z0-9_-]{1,90}',id) or meta.get('type',2)!=2:continue
            if a.query and not all(w.lower() in json.dumps(meta).lower()+' '+id.lower() for w in a.query.split()):continue
            dst=root/id;tmp=root/('.partial-'+id)
            if dst.exists():continue
            try:
                time.sleep(.5);r=client.get(API+'/files/'+id);r.raise_for_status()
                spec=r.json()['gltf'][a.resolution]['gltf']; files=files_for(spec); total=sum(x['size'] for _,x in files)
                entry={'id':'ph_'+id,'name':str(meta.get('name',id))[:140],'tags':meta.get('tags',[])[:30],'description':str(meta.get('description',''))[:500],'file':files[0][0].as_posix(),'license':'CC0','source':'Poly Haven / '+id}
                entry_bytes=json.dumps([entry],ensure_ascii=False,indent=2).encode()
                if total+used+len(entry_bytes)>limit: continue
                if shutil.disk_usage(root).free<total+200_000_000: raise RuntimeError('Spazio disco insufficiente')
                tmp.mkdir();print(f'{id}: {total/1e6:.1f} MB',flush=True)
                for name,info in files:fetch_file(client,tmp/name,info)
                validate_gltf(tmp/files[0][0]);(tmp/'catalog.json').write_bytes(entry_bytes);tmp.rename(dst);used+=total+len(entry_bytes);downloaded+=1
            except (httpx.HTTPError,ValueError,KeyError,TypeError,OSError) as exc:
                print(f'Saltato {id}: {exc}',flush=True)
                if isinstance(exc,httpx.HTTPStatusError) and exc.response.status_code==429:break
            finally:
                if tmp.exists():shutil.rmtree(tmp)
    print(f'Nuovi modelli: {downloaded} | libreria: {used/1e9:.2f} GB / {a.budget_gb:g} GB. Riavvia NEO per aggiornare il catalogo.')
if __name__=='__main__':main()
