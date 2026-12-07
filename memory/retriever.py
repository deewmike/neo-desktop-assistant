import numpy as np
import json

def retrieve(db, encoder, query, settings):
    rows=db.rows()
    if not rows: return []
    lexical=db.lexical(query)
    ranks={mid:i for i,mid in enumerate(lexical)}
    q=encoder.encode(query,query=True) if encoder else None
    ranked=[]
    for r in rows:
        sim=None
        if q is not None and r['model']==encoder.model_id and r['vector']:
            v=np.frombuffer(r['vector'],dtype='<f4')
            if v.shape==q.shape: sim=float(v@q)
        lexical_rank=ranks.get(r['id'])
        if (sim is None or sim<settings.threshold) and lexical_rank is None: continue
        score=(1/(60+lexical_rank) if lexical_rank is not None else 0)+(1/60 if sim is not None and sim>=settings.threshold else 0)
        ranked.append((score, sim if sim is not None else -1, r))
    ranked.sort(key=lambda x:(x[0],x[1],x[2]['id']),reverse=True)
    result=[]
    # Conservative UTF-8 byte budget, not an exact provider tokenizer count.
    for _,sim,r in ranked:
        item={'id':r['id'],'content':r['content'],'category':r['category']}
        if len(json.dumps(result+[item],ensure_ascii=False).encode())<=settings.max_tokens*2:
            result.append(item)
        if len(result)>=settings.top_k: break
    return result
