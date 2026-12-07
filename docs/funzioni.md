# Funzioni e uso quotidiano

NEO si avvia con `main_productivity.py`; il browser Productivity è normalmente su `http://127.0.0.1:8766/` e il visualizzatore su `http://127.0.0.1:8765/`. Per parlare, attendi `[MIC] Pronto`, digita `/mic` e pronuncia la richiesta. Puoi anche scriverla nella stessa console. I dati restituiti dagli strumenti descrivono l'esito comunicato dal servizio: un'app richiesta non è necessariamente visibile sullo schermo.

## Agenda e posta

In **Agenda** puoi creare eventi o promemoria, scegliere la data e l'ora e configurare una ricorrenza. I comandi conversazionali possono chiedere chiarimenti per date incomplete e alcune modifiche o cancellazioni richiedono conferma. La memoria persistente dell'agenda è nel database Productivity, distinto dalla memoria personale e dalle routine; non c'è sincronizzazione con un calendario esterno.

Esempi da provare: «Quali impegni ho domani?», «Aggiungi una visita venerdì alle 15», «Quando ho una giornata libera questa settimana?». Per ricorrenze indica data finale e orari espliciti. L'interpretazione e la scelta degli strumenti dipendono dal routing e dal modello: controlla nell'interfaccia gli eventi creati.

La sezione **Email** usa Gmail con autorizzazione OAuth locale. Per configurarla, prepara un file di credenziali OAuth desktop e, dalla radice del progetto, esegui:

```bash
.venv/bin/python -m productivity.gmail --credentials /percorso/credenziali.json
```

Il token predefinito è `data/gmail_token.json` e può essere cambiato con `NEO_GMAIL_TOKEN`. Tratta credenziali e token come privati. Nell'interfaccia puoi cercare messaggi, leggerli e creare bozze: l'invio richiede un'ulteriore conferma nella pagina. Gli strumenti che permettono al modello di cercare, leggere e preparare email sono registrati soltanto se `NEO_EMAIL_LLM_ACCESS=true`; l'accesso può inviare contenuti al provider configurato. La configurazione OAuth reale deve essere verificata separatamente dai test simulati.

## Timer e promemoria relativi

Il pannello **Timer** mostra timer attivi o scaduti, tempo residuo e barra; permette di creare timer in minuti, mettere in pausa, riprendere, aggiungere cinque minuti, eliminare e posticipare di cinque minuti un timer scaduto. Il timer può avere nome e messaggio; l'indicatore nel pulsante Timer segnala timer attivi o in pausa. Il pannello aggiorna il display localmente ogni secondo e si sincronizza con il server ogni cinque secondi.

A voce o per testo puoi provare «Imposta un timer per la pasta di 12 minuti», «Quanto manca al timer della pasta?» o «Metti in pausa il timer». Il modello interpreta la richiesta; le operazioni, il conteggio e la scadenza sono locali. Se ci sono più timer, specifica il nome e verifica che sia quello selezionato. Alcuni riferimenti temporali ambigui possono ancora richiedere chiarimenti o essere classificati in modo errato.

La scadenza inserisce una notifica nel database Productivity, senza chiamare un modello. La coda vocale usa l'effetto sonoro e il TTS quando NEO e il microfono sono liberi e le notifiche vocali sono abilitate. I timer hanno una scadenza persistente: dopo un riavvio NEO ricostruisce il tempo rimanente e segnala quelli scaduti. Mentre il processo è in esecuzione usa il clock monotono; correzioni dell'orologio o sospensione del PC possono rendere il tempo ricostruito dopo il riavvio diverso da quello atteso. Verifica audio e comportamento sul dispositivo effettivo.

Con **Associa routine** puoi selezionare una routine attiva e confermare la sua esecuzione alla scadenza. La gestione conversazionale prevede una proposta e un «Confermo» nel turno successivo per associare un'azione registrata o una routine. L'esecuzione differita usa il registro di azioni delle routine e rispetta le sue limitazioni. Dopo un'interruzione improvvisa, un'azione già iniziata viene segnata `interrupted` e non viene ripetuta automaticamente; controlla lo stato prima di riprovare. Il rinvio del timer non riattiva automaticamente un'azione già eseguita.

## Routine

Apri la sezione **Routine** in Productivity. Per crearne una, assegna un nome, inserisci una o più frasi di attivazione, aggiungi le azioni con i parametri richiesti e ordinale. L'anteprima elenca i passaggi senza eseguirli. Salva e usa **Esegui** per una prova reale, confermando il dialogo. La schermata consente anche di modificare, duplicare, abilitare, disabilitare, eliminare e interrompere le routine e vedere lo storico.

Le azioni attualmente registrate nell'avvio integrato comprendono apertura di un'app, apertura o elenco di una cartella, creazione di un documento e avvio di un timer. Il timer viene avviato senza attendere la scadenza prima del passaggio successivo. Scegli per ogni azione i parametri effettivamente richiesti dall'interfaccia. Il supporto all'apertura diretta di un progetto o file in VS Code non risulta tra le azioni desktop attualmente registrate.

Una frase intera corrispondente a una frase di attivazione abilitata avvia la routine localmente senza chiamare un LLM. Una corrispondenza approssimativa chiede conferma; in caso di più corrispondenze viene chiesto quale routine si intende. L'abbinamento è testuale e usa la normalizzazione e una misura di somiglianza: formulazioni diverse possono non essere riconosciute. Evita frasi di attivazione generiche che potrebbero comparire nella conversazione.

Per la creazione o modifica conversazionale, NEO prepara una bozza e richiede «Confermo» in un turno successivo. Controlla nome, frasi e azioni prima di confermare. Le bozze sono associate alla sessione e scadono dopo dieci minuti. La comprensione delle richieste dipende dal modello e richiede prove con il provider configurato.

Le routine sono salvate nel database separato `data/routines.sqlite3` per impostazione predefinita (`NEO_ROUTINES_DB` lo cambia). L'esecuzione usa azioni registrate e parametri validati; non esegue codice arbitrario prodotto dal modello. Le azioni possono attendere un intervallo configurato; la politica scelta ferma la sequenza o continua dopo un errore. Un'esecuzione interrotta da un arresto viene marcata `interrupted` al riavvio e non riparte automaticamente.

## Desktop e file

L'agente desktop è separato dal processo principale. Sul computer con la sessione grafica, dalla cartella del progetto, avvialo in un altro terminale:

```bash
.venv/bin/python -m actions.desktop_agent
```

Per impostazione predefinita ascolta su `127.0.0.1:8876`; NEO usa un token locale per autenticarsi. `NEO_DESKTOP_URL`, `NEO_DESKTOP_PORT` e `NEO_DESKTOP_TOKEN_FILE` permettono di configurare l'accesso. Il client accetta HTTP su loopback oppure HTTPS per endpoint remoti: configurare la comunicazione remota e proteggere il token è responsabilità dell'installazione.

Le applicazioni apribili sono quelle presenti nell'allowlist `actions/local_executor.py`, fra cui `firefox`, `vscode`, `terminal` e `htop`, se installate sul computer. Le operazioni su cartelle e documenti sono limitate alle radici Documents, Desktop e Downloads definite dall'agente. La creazione di documenti `.docx`, `.txt` o `.md` non sovrascrive i file già presenti. Un esito positivo dell'apertura indica che l'avvio è stato richiesto al sistema, non che la finestra sia stata effettivamente visualizzata.

## Visualizzazioni e webcam

Il servizio di rendering serve il frontend già compilato da `frontend/dist/` e il catalogo locale dei modelli. Puoi chiedere un oggetto, una scena semplice, un grafico o un diagramma; gli asset disponibili dipendono dai modelli realmente presenti nel catalogo. Il servizio conferma l'aggiornamento della scena, non il rendering effettivo sul browser. Se il frontend compilato manca, dalla cartella `frontend` esegui `npm ci` e `npm run build`; questi comandi richiedono Node.js e possono accedere alla rete.

La visione richiede webcam e file di modello locali. L'avvio integrato verifica `models/vision/gesture_recognizer.task` e `models/vision/blaze_face_short_range.tflite`; se mancano, `python -m vision.download_models` li scarica dalla rete. `NEO_CAMERA_DEVICE` sceglie il dispositivo, `NEO_VISION_PREVIEW` controlla l'anteprima e `NEO_GESTURE_BINDINGS` indica il file delle associazioni.

I gesti sono disarmati all'avvio. Dopo che la presenza è `PRESENT`, usa `/gestures on`; `/gestures off`, `/gestures list` e `/gestures reload` servono rispettivamente a disabilitare, controllare e ricaricare le associazioni. La configurazione predefinita è in `config/gesture_actions.json` e può essere stata personalizzata: controllala prima di usare i gesti. Un worker di visione fermo o l'assenza della persona disabilitano le azioni. La compatibilità della webcam e la latenza vanno verificate sull'hardware reale.
