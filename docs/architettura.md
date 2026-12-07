# Architettura, modelli e memoria

Questa guida descrive il percorso della richiesta nell'avvio integrato `main_productivity.py`. I percorsi si intendono relativi alla radice del progetto. Per installazione e comandi di avvio vedi il README principale.

## Dal messaggio alla risposta

L'interfaccia terminale e il worker STT pubblicano richieste sul bus eventi. `core/orchestrator.py` gestisce un turno per sessione e pubblica il testo progressivamente; `core/output_manager.py` lo inoltra al worker TTS per la pronuncia. I comandi `/stop` e `/reset` intervengono rispettivamente sul turno e sulla cronologia in RAM della sessione.

Nell'avvio integrato si montano i gestori di agenda, timer, routine, rendering e memoria in aggiunta agli strumenti base. Le azioni desktop attraversano l'agente HTTP locale autenticato, anziché eseguire codice generato dal modello. La ricerca web usa Tavily per impostazione iniziale. Con `NEO_WEB_SEARCH_PROVIDER=gemini` usa Google Search nel modello `GEMINI_MODEL` e invia solo la domanda e le istruzioni della ricerca. Le fonti e i suggerimenti Google compaiono a schermo. Una frase esatta di attivazione di una routine riconosciuta dal matcher può essere eseguita senza LLM; una corrispondenza approssimativa richiede conferma.

## Routing e strumenti

`core/router.py` contiene alcune risposte e riconoscimenti locali. L'orchestratore applica inoltre percorsi dedicati a routine, timer, visualizzazioni autonome e alcune consultazioni dell'agenda. Il router semantico `core/tool_router.py` confronta l'input con esempi di dominio utilizzando un E5 base indipendente, caricato al primo utilizzo. La memoria mantiene E5 small e il suo indice, senza riconversioni. Se il punteggio e il margine rispetto al secondo risultato non superano le soglie, la classificazione è incerta e il catalogo resta più ampio. Un punteggio di similarità non è una probabilità di correttezza. Se l'encoder non è disponibile, il router prosegue senza classificazione semantica affidabile.

Il dispatcher compatto `core/tool_dispatcher.py` invia una funzione `dispatch` con le azioni consentite. In caso di astensione E5 include tutte le azioni disponibili al turno e riutilizza le note identiche dei parametri. Il campo `arguments` è un oggetto JSON. Il dispatcher controlla l’azione consentita e `ToolManager` valida i parametri secondo lo schema originale. Il modello può proporre una chiamata diretta a un’azione consentita. E5 usa una copia della richiesta con maiuscole e punteggiatura finale normalizzate. Il modello e gli strumenti ricevono il testo originale.

Per calibrare E5 sono disponibili `NEO_TOOL_ROUTER_THRESHOLD`, `NEO_TOOL_ROUTER_TOLERANCE` e `NEO_INTENT_ROUTER_TOLERANCE`; modificare le soglie può escludere strumenti necessari. Il margine predefinito fra le due categorie migliori è `0.03` per le azioni e `0.025` per conversazione, domande generali e ricerca; un valore configurato dall'utente ha precedenza. Il punteggio di similarità non è una probabilità. Il confronto offline ripetibile dei margini, con il modello già installato e senza API, è `.venv/bin/python -m benchmarks.benchmark_tool_router`; usa un insieme piccolo di frasi e non misura la precisione dell'intero orchestratore o i token Gemini. Aggiungere un'azione richiede la registrazione nel gestore appropriato e, se necessario, l'assegnazione di un dominio in `PREFIXES` e la revisione dei test. I nomi non classificati sono conservati nel catalogo, così una nuova azione non viene eliminata silenziosamente.

## Provider e percorso DEEP

`core/ai_manager.py` crea un provider Gemini principale, un provider Gemini visuale e uno specialista per `delegate_deep`. I valori predefiniti sono `gemini-3.5-flash-lite` per le richieste generali e visuali e `gemini-3.8-flash` per DEEP. Si possono impostare `GEMINI_MODEL`, `NEO_VISUAL_GEMINI_MODEL` e `GEMINI_DEEP_MODEL`. La chiave viene letta da `GEMINI_API_KEY` oppure `GOOGLE_API_KEY`: va mantenuta privata. Modelli, disponibilità e tariffe dipendono dall'account Google.

Ollama è il fallback opzionale, configurato con `OLLAMA_ENABLED`, `OLLAMA_URL` e `OLLAMA_MODEL`. Il fallback interviene per errori temporanei prima che il provider abbia consegnato il primo evento: una risposta parziale non viene riprodotta su un altro provider. Dopo un errore temporaneo, il provider principale può rimanere in pausa per un breve intervallo. `NEO_FIRST_EVENT_TIMEOUT` limita l'attesa del primo evento cloud, mentre `NEO_REQUEST_TIMEOUT` limita l'intero turno. Verificare che questi valori siano adatti al proprio hardware e ai modelli scelti.

Lo specialista DEEP riceve la domanda composta dal modello chiamante e un proprio prompt; non riceve automaticamente l'intera cronologia né strumenti. Il suo risultato ritorna come risultato dello strumento, quindi il modello generale può svolgere un altro passaggio prima della risposta. Una classificazione DEEP o una delega non è garantita per ogni richiesta complessa. Il provider Groq e le sue impostazioni rimangono nel codice per compatibilità, ma `AIManager` nell'avvio integrato usa Gemini come principale.

Smart Clipboard usa un percorso dedicato. Una richiesta di visualizzazione locale può risolversi senza modelli. Per elaborare gli appunti correnti, NEO li legge dopo aver verificato il consenso e invia una sola richiesta a Gemini, che interpreta l’intento. E5 classifica anche le richieste Clipboard e confronta gli esempi di sola lettura con quelli di elaborazione. Le richieste sugli appunti ricevono solo le relative funzioni. Un riferimento esplicito agli appunti mantiene il catalogo ristretto anche quando E5 si astiene.

## Memoria e contesto

`core/context_manager.py` conserva gli ultimi turni in RAM, entro `NEO_HISTORY_TURNS`. `memory/context.py` può aggiungere ricordi pertinenti al prompt quando `NEO_MEMORY_CLOUD_CONTEXT` è attivo. I percorsi dedicati ad alcune consultazioni dell'agenda e visualizzazioni usano messaggi separati; non assumere che tutta la cronologia sia sempre inviata. `PrivateProductivityContext` tratta separatamente i turni di calendario e quelli privati.

La memoria persistente usa SQLite in `data/neo_memory.db`, modificabile con `NEO_MEMORY_DB`; contiene dati personali e non va condivisa come log. La ricerca combina l'indice testuale e vettori di `multilingual-e5-small` tramite ONNX Runtime. Se E5 non viene caricato, la memoria continua con la ricerca testuale. Il budget `NEO_MEMORY_MAX_TOKENS` è stimato sui byte, non misurato dal tokenizer Gemini. L'estrazione automatica opzionale dei ricordi usa Ollama locale; `NEO_MEMORY_AUTO_SAVE` e `NEO_MEMORY_ARCHIVE` la controllano separatamente dall'accesso al contesto cloud. La cartella del modello è regolata da `NEO_MEMORY_MODEL_DIR`: non occorre scaricarlo di nuovo se è già presente.

In CLI sono disponibili `/mem add TESTO`, `/mem search QUERY`, `/mem list`, `/mem update ID TESTO`, `/mem delete ID`, `/mem reindex` e `/mem clear-history CONFIRM`. L'eliminazione di un ricordo non cancella automaticamente gli archivi separati o i backup. `/reset` cancella la cronologia della sessione in RAM, non il database personale.

## Token e prestazioni

Il provider Gemini legge `usageMetadata` dai messaggi API. `core/usage_monitor.py` registra per chiamata provider, modello, sessione, percorso, token disponibili, tempo al primo evento, durata ed errore in `data/usage.sqlite3` (percorso modificabile con `NEO_USAGE_DB`). Il database non salva il testo del prompt o le chiavi. In CLI i valori mancanti sono `n/d`; quando una richiesta include più chiamate, un totale è disponibile solo se tutte restituiscono quel dato. La riga `Stima locale` divide il prompt in istruzioni, definizioni dei tool, memoria, cronologia e risultati dei tool, e richiesta. Usa circa un token ogni quattro byte UTF-8. Il totale provider e la stima sono due misure separate. Quando il provider compatibile OpenAI invia `usage` (anche nell’ultimo evento), NEO usa quei conteggi senza modificare le opzioni della richiesta. Thinking e token della cache sono campi separati: evitare di sommarli arbitrariamente al totale fornito dall'API.

Per consultare gli aggregati giornalieri, senza stampare contenuti della conversazione:

```bash
.venv/bin/python -c "from core.usage_monitor import aggregates; from pprint import pprint; pprint(aggregates())"
```

La funzione usa il percorso predefinito; per un percorso personalizzato passarlo esplicitamente come `aggregates('percorso/del/database.sqlite3')`. I dati sono raggruppati per giorno, sessione, provider e modello. L'implementazione attuale registra le chiamate Gemini; per altri provider i conteggi possono non essere disponibili e il conteggio non va interpretato come misura universale di tutte le chiamate. Non c'è ancora una suddivisione esatta fra token del prompt di sistema, cronologia, richiesta e strumenti. L'indicatore TTFT del turno e quello del provider possono riferirsi al primo evento, anche quando si tratta di una chiamata a uno strumento.

## Stato del Core nella Home

`productivity/home_state.py` proietta gli eventi del bus in uno stato per la Home. La console e i worker alimentano il flusso tramite gli eventi di acquisizione vocale, richiesta, invocazione di strumenti e riproduzione. Il TTS segnala l’inizio della riproduzione e la fine di ogni frase. Le pulsazioni seguono questi segnali con un ritmo grafico, senza campionare l’audio.

La UI riceve lo stato tramite SSE su `/api/home/events`. Il flusso locale contiene solo lo stato, con buffer limitati per client e heartbeat a basso ritmo. Il browser chiude la connessione quando cambia schermata o la pagina non è visibile. Il Core usa Canvas con proiezione 3D e sospende l’animazione nelle stesse condizioni. Timer e routine aggiornano i contatori separatamente. La pagina non richiede chiamate a modelli AI.

## Debug e stabilità

Imposta `NEO_ROUTING_DEBUG=true` e riavvia NEO per visualizzare esiti del routing, punteggi per dominio, catalogo inviato, validazione, provider e tempi. Il log usa l’ID del turno e la lunghezza della richiesta per correlare i passaggi. Il testo resta visibile nella console durante l’uso e non viene duplicato nel log diagnostico.

Le istruzioni dettagliate di Agenda e Rendering accompagnano le richieste i cui strumenti sono disponibili. Le stime locali distinguono sistema, catalogo, memoria, cronologia, risultati degli strumenti e richiesta. I conteggi restituiti dal provider sono separati dalle stime. NEO accoda le metriche e le scrive in SQLite su un thread a parte.

Il provider può ritentare un errore temporaneo entro il budget del primo evento. Se parte uno stream utile, timeout ed errori chiudono quel tentativo. Ollama può subentrare solo prima del primo evento e nei limiti del budget residuo. I flussi privati a chiamata singola mantengono un tentativo.

## Dove intervenire

| File | Responsabilità |
| --- | --- |
| `main_productivity.py` | Composizione dei servizi, CLI e ciclo di vita. |
| `core/orchestrator.py` | Percorsi del turno, chiamate agli strumenti e completamento. |
| `core/tool_router.py`, `core/router.py` | Instradamento semantico e regole locali. |
| `core/tool_dispatcher.py`, `tools/tool_manager.py` | Catalogo compatto, validazione e invocazione degli strumenti. |
| `core/ai_manager.py`, `providers/` | Provider, fallback e specialista. |
| `memory/` | Persistenza, recupero e indicizzazione dei ricordi. |
| `core/usage_monitor.py` | Metriche per chiamata e aggregati SQLite. |

I test automatici simulano buona parte delle API e degli strumenti: il loro esito non prova disponibilità dei modelli remoti, prestazioni del computer, TTS, microfono o esecuzione reale delle azioni desktop.

## Confrontare i prompt

`.venv/bin/python -m benchmarks.benchmark_prompts` misura payload Gemini sintetici. Mostra byte JSON e token del tokenizer E5 come indicatore locale. Con `--provider-count` e una chiave Gemini già nell’ambiente, aggiunge il conteggio in input di Gemini `countTokens`. Il benchmark non esegue azioni, non legge `.env` e non usa cronologia o appunti reali. Passa `--baseline percorso.json` per vedere il risparmio rispetto al risultato di un’esecuzione precedente. I token effettivi di generazione vengono da `usageMetadata` durante l’uso normale.
