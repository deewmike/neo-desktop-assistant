import json

async def handle_memory(text,memory,context):
    if not (text=='/mem' or text.startswith('/mem ')): return False
    try:
        _,_,rest=text.partition(' '); command,_,arg=rest.strip().partition(' ')
        if not memory.db: print('Memoria disabilitata.'); return True
        if command=='add' and arg: print('Ricordo ID:',await memory.save(arg))
        elif command=='search' and arg: print(json.dumps(await memory.search(arg),ensure_ascii=False,indent=2))
        elif command=='list': print(json.dumps(await memory.list(),ensure_ascii=False,indent=2))
        elif command=='update':
            mid,_,content=arg.partition(' ')
            if await memory.update(int(mid),content): context.sessions.clear(); print('Ricordo aggiornato; contesto RAM azzerato.')
            else: print('ID inesistente.')
        elif command=='delete':
            if await memory.delete(int(arg)): context.sessions.clear(); print('Ricordo eliminato; contesto RAM azzerato. Eventuali archivi restano separati.')
            else: print('ID inesistente.')
        elif command=='clear-history' and arg=='CONFIRM':
            await memory.run(memory.db.clear_archive); context.sessions.clear(); print('Storico eliminato (ricordi separati invariati).')
        elif command=='reindex': await memory.reindex(); print('Indicizzazione completata.')
        else: print('/mem add TESTO | /mem search QUERY | /mem list | /mem update ID TESTO | /mem delete ID | /mem clear-history CONFIRM | /mem reindex')
    except Exception as e: print('Operazione memoria non riuscita:',type(e).__name__)
    return True
