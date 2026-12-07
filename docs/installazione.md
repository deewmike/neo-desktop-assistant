# Installazione, configurazione e verifica

Questa guida riguarda l'avvio integrato `main_productivity.py` su Linux. Esegui i comandi dalla radice del progetto. Per voce e finestre servono una sessione grafica, microfono, uscita audio e driver compatibili. Il progetto è destinato anche a macchine con 8–16 GB di RAM e CPU, ma non è stata garantita una latenza specifica; modelli, contesto e altre applicazioni incidono su memoria e tempi.

## Ambiente Python

Per una nuova installazione, senza sovrascrivere un ambiente già configurato:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
```

Il file unico include FastAPI, runtime ONNX, Sherpa, Silero, Piper, dipendenze per visione e Gmail. Alcuni pacchetti sono grandi e l'installazione richiede rete e spazio. Serve inoltre una libreria PortAudio compatibile con `sounddevice`. `pywhispercpp` è necessario soltanto se si seleziona il backend Whisper; `openwakeword` è incluso per il rilevamento della wake word. La compatibilità di un'installazione nuova dipende da sistema, versione di Python e disponibilità dei pacchetti: `pip check` verifica le dipendenze installate, non i dispositivi né i modelli.

Il frontend 3D pronto deve contenere `frontend/dist/index.html`. Se manca, occorrono Node.js e npm per ricostruirlo:

```bash
cd frontend
npm ci
npm run build
cd ..
```

`frontend/dist` è generato e viene escluso da Git. Ricompilalo dopo un nuovo clone o quando aggiorni i sorgenti del visualizzatore.

## Modelli locali

I modelli non sono installati automaticamente dal file requirements. Il caricamento dipende dalla configurazione:

- **STT**: per default `NEO_STT_ENGINE=sherpa`; `NEO_SHERPA_MODEL` indica la directory del modello Sherpa, che deve contenere tokenizer, encoder e decoder previsti dal codice. Per Whisper seleziona `NEO_STT_ENGINE=whisper` e installa `pywhispercpp` separatamente. Nessun fallback automatico tra STT.
- **TTS Piper**: `NEO_TTS_MODEL` indica un file `.onnx` accompagnato dal relativo `.onnx.json`. Il valore predefinito è `models/tts/it_IT-riccardo-x_low.onnx`.
- **Visione**: il worker controlla `models/vision/gesture_recognizer.task` e `models/vision/blaze_face_short_range.tflite`. Se i file mancano, la webcam resta indisponibile e NEO continua l’avvio. Puoi scaricare i modelli con `./.venv/bin/python -m vision.download_models`.
- **Memoria e routing**: la memoria usa E5 small in `models/embeddings/e5-small`, configurabile con `NEO_MEMORY_MODEL_DIR`. Il dispatcher usa separatamente E5 base in `models/embeddings/e5-base`, configurabile con `NEO_TOOL_ROUTER_MODEL_DIR` e `NEO_TOOL_ROUTER_THREADS` (default 2). Se base manca o non si carica, il dispatcher conserva il catalogo completo; nessun download è automatico. `./.venv/bin/python -m memory.download_model` scarica solo small: controlla prima che non sia già disponibile.

I modelli audio, gli asset 3D e i file in `wakeword_models/` si installano in locale. Sono esclusi da Git. Per ripristinare il catalogo 3D serve la libreria con i manifest `catalog.json`: `python -m rendering.download_library --help` mostra le opzioni per Poly Haven. `python scripts/import_kenney.py --help` documenta come indicizzare un set Kenney già presente. Per la PS5 HD Camera, conserva il firmware in `tools/ps5_camera/firmware.bin` e usa `./avvia-webcam-ps5.sh` dalla radice.

## Configurazione

Per una nuova installazione, copia [`.env.example`](../.env.example) in `.env` e inserisci la tua chiave Gemini. Tavily è opzionale. Se esiste già un `.env`, aggiornalo soltanto per le opzioni che ti servono.

`GOOGLE_API_KEY` è alternativa alla chiave Gemini. Con `OLLAMA_ENABLED=true` NEO può ricorrere al server Ollama come fallback, usando `OLLAMA_URL` e `OLLAMA_MODEL`; è necessario che il servizio e il modello siano disponibili. Non equivale al routing automatico delle azioni semplici verso Ollama. Gmail richiede una configurazione separata.

Il routing conversazionale usa Tavily per le richieste esplicite di ricerca sul web e Gemini Search per i dati aggiornati. Se Gemini Search restituisce l’errore di fatturazione, il fallback usa Tavily con `TAVILY_API_KEY`. Google Search usa `GEMINI_MODEL`; quote e costi dipendono dal [listino di Google](https://aistudio.google.com/docs/pricing#gemini-3.5-flash-lite).

| Variabile | Uso e predefinito |
| --- | --- |
| `NEO_PRODUCTIVITY_PORT` | Interfaccia agenda, routine e timer: `8766`. |
| `NEO_RENDER_PORT` | Visualizzatore 3D: `8765`. |
| `NEO_TIMEZONE` | Fuso dell'agenda: `Europe/Rome`. |
| `NEO_PRODUCTIVITY_DB`, `NEO_ROUTINES_DB`, `NEO_MEMORY_DB`, `NEO_USAGE_DB` | Percorsi dei database locali; valori predefiniti sotto `data/`. |
| `NEO_FIRST_EVENT_TIMEOUT`, `NEO_REQUEST_TIMEOUT`, `NEO_HISTORY_TURNS` | Tempo massimo al primo evento del provider, tempo totale e turni di cronologia. |
| `NEO_MIC_DEVICE`, `NEO_TTS_DEVICE` | Nome o indice del dispositivo audio. |
| `NEO_TTS_MODEL`, `NEO_TTS_VOLUME`, `NEO_TTS_LENGTH_SCALE` | Voce, volume e velocità della sintesi. |
| `NEO_MEMORY_ENABLED`, `NEO_MEMORY_CLOUD_CONTEXT`, `NEO_MEMORY_AUTO_SAVE`, `NEO_MEMORY_ARCHIVE` | Attivazione memoria, invio contesto, estrazione automatica e archivio. |
| `NEO_CAMERA_DEVICE`, `NEO_VISION_PREVIEW`, `NEO_GESTURE_BINDINGS` | Dispositivo webcam, anteprima e file di associazioni gesti. |
| `NEO_DESKTOP_URL`, `NEO_DESKTOP_TOKEN_FILE` | Indirizzo e token dell'agente desktop. |
| `NEO_EMAIL_LLM_ACCESS`, `NEO_GMAIL_TOKEN` | Accesso opzionale del modello alla posta e percorso del token Gmail. |

Le altre impostazioni e i vincoli sono definiti in `config/`. Quando si abilita l'inserimento dei ricordi o delle email nel contesto cloud, dati pertinenti possono essere inviati al provider. I file in `data/` sono dati personali; proteggili insieme alle credenziali, anche nei backup.

## Avvio e uso

```bash
.venv/bin/python main_productivity.py
```

Apri `http://127.0.0.1:8766/` per Productivity e `http://127.0.0.1:8765/` per il visualizzatore; le porte cambiano se configurate. L'interfaccia resta locale. Per le azioni desktop, in un secondo terminale e nella sessione grafica dell'utente:

```bash
.venv/bin/python -m actions.desktop_agent
```

L'agente usa di default `127.0.0.1:8876` e il token locale condiviso con il client; non è la porta del calendario. La richiesta di apertura conferma l'invio dell'azione al sistema, non la visibilità effettiva della finestra.

In NEO puoi scrivere oppure digitare `/mic` e parlare quando richiesto. `/stop` interrompe il turno, `/reset` cancella la cronologia in RAM della sessione, `/mem` elenca i comandi della memoria; `/gestures on`, `/gestures off`, `/gestures list` e `/gestures reload` gestiscono i gesti. `exit` arresta NEO.

## Test e diagnosi

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m unittest routines.test_manager routines.test_integration timers.test_timer timers.test_actions -v
```

Per le misure locali usa `.venv/bin/python -m benchmarks.benchmark_tool_router` (routing E5), `.venv/bin/python -m benchmarks.benchmark_stability` (pipeline con risposte simulate) o `.venv/bin/python -m benchmarks.benchmark_prompts` (dimensione delle richieste sintetiche). `.venv/bin/python benchmarks/run_benchmark.py --help` elenca scenari e limiti del benchmark con API reali. Il CSV risultante è locale.

Molti test usano mock: non dimostrano che Gemini, Gmail, il microfono, l'altoparlante, la webcam o le finestre funzionino davvero nella sessione corrente. `./.venv/bin/python -m sounddevice` elenca i dispositivi audio. Per una verifica reale delle azioni desktop usa un'azione non distruttiva, ad esempio l'apertura di un'app consentita.

Se l'avvio segnala una porta occupata, controlla prima se è già attiva un'altra istanza. Se un servizio cloud risponde con 401 o 429, verifica rispettivamente autenticazione o limiti dell'account senza mostrare chiavi nei log. Se il modello locale è lento, controlla caricamento, RAM e timeout effettivi prima di attribuire l'errore alla configurazione.

## Attivazione vocale Hi Neo

Se `wakeword_models/` contiene file `.onnx`, NEO li carica automaticamente all’avvio, salvo che `NEO_WAKE_MODEL` sia già impostata. Con il solo modello `Hi_Neo_20260623_041935.onnx` è sufficiente un riconoscimento sopra la soglia `NEO_WAKE_THRESHOLD` (predefinita `0.6`). Se la cartella contiene almeno due modelli, il valore automatico richiede l’accordo di due; `NEO_WAKE_MIN_MATCHES` può regolare il numero richiesto. `NEO_WAKE_MODEL` può indicare un file ONNX/TFLite, una directory di modelli ONNX, oppure essere vuota per disabilitare la wake word.

All’avvio attendi `[MIC] Pronto`, pronuncia «Hi Neo», attendi `[MIC] Parla ora...` e formula la richiesta. L’ascolto della wake word è sospeso mentre NEO risponde. Il modello si carica e non si attiva su un breve campione di silenzio; la qualità con voce, rumore e distanza reali richiede verifica. `/mic` resta disponibile anche se il caricamento della wake word fallisce.

Dopo la wake word NEO attende circa mezzo secondo prima di ascoltare il comando, poi resta in attesa fino a 12 secondi che inizi a parlare. Puoi regolare `NEO_WAKE_PAUSE_SECONDS` (0–3 secondi) e `NEO_WAKE_WAIT_SECONDS` (1–60 secondi). Il comando pronunciato insieme alla wake word può essere tagliato: attendi il messaggio `[MIC] Parla ora...`.
