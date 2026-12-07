# NEO Finance

NEO consulta Trade Republic tramite un processo separato, in sola lettura. Il modulo è disattivato all’installazione. La dashboard mostra saldi e dati per valuta, posizioni, storico, transazioni, dividendi, interessi, ordini e alert quando il servizio restituisce campi utilizzabili.

## Installazione su Linux

Dalla cartella di NEO, con Python 3.11 o successivo, Git e una connessione a Internet:

```bash
./scripts/neo-finance-sidecar install
./scripts/neo-finance-sidecar login
```

L’installazione crea un ambiente Python separato in `${XDG_STATE_HOME:-$HOME/.local/state}/neo-finance`. Usa [trade-republic-uapi 1.0.3, commit f1c2085](https://github.com/4strium/trade-republic-uapi/tree/f1c208539350525d368afad4e520e65693edc82c), [licenza MIT](https://github.com/4strium/trade-republic-uapi/blob/f1c208539350525d368afad4e520e65693edc82c/LICENSE). Le versioni di FastAPI, Playwright, Uvicorn e WebSockets sono fissate dal progetto upstream. Chromium serve durante il login e potrebbe richiedere le librerie di sistema di Playwright. Il servizio di consultazione parte dopo il login in un processo dedicato, senza browser in esecuzione permanente.

Al primo collegamento, scegli la giurisdizione e una porta libera. Il valore predefinito è 8000. Scansiona il QR del sito Trade Republic dal terminale e conferma nell’app ufficiale. Tratta il QR come una credenziale. Il launcher usa una directory privata e salva i cookie e la chiave HTTP locale in file con accesso riservato al tuo utente. NEO legge solo la chiave HTTP. La porta 8000 va adattata nella configurazione di NEO se ne scegli un’altra.

Aggiungi alla configurazione locale di NEO:

```dotenv
NEO_FINANCE_ENABLED=true
NEO_FINANCE_BASE_URL=http://127.0.0.1:8000
```

Avvia `.venv/bin/python main_productivity.py`, esegui `/finance`, poi attiva **Local access** nella pagina. Il consenso è condiviso tra la dashboard e il terminale della stessa istanza di NEO e si azzera a ogni riavvio. Il collegamento aperto dal terminale contiene un token UI effimero. Se apri Finance in una nuova scheda senza token, riapri la dashboard con `/finance`.

| Variabile | Default | Uso |
| --- | --- | --- |
| `NEO_FINANCE_ENABLED` | `false` | Registra il modulo e mostra Finance nella UI. |
| `NEO_FINANCE_BASE_URL` | `http://127.0.0.1:8000` | URL HTTP con porta esplicita e indirizzo loopback letterale. Il launcher usa IPv4. |
| `NEO_FINANCE_HOME` | `$XDG_STATE_HOME/neo-finance` o `~/.local/state/neo-finance` | Directory privata di stato del launcher. Se personalizzata, esportala nell’ambiente dei comandi del launcher e configura NEO con lo stesso percorso. |
| `NEO_FINANCE_API_KEY_FILE` | `<directory di stato>/data/api.key` | Percorso del file della chiave locale con permessi `0600` o `0400`, senza symlink. |
| `NEO_FINANCE_LLM_ACCESS` | `false` | Rende disponibile il consenso cloud separato nella UI. Il consenso va attivato esplicitamente anche quando la variabile è vera. |
| `NEO_FINANCE_VOICE_ENABLED` | `false` | Consente al TTS di pronunciare la risposta Finance, importi inclusi. |
| `NEO_FINANCE_CACHE_TTL` | `60` | Secondi di riuso dei dati del conto. `0` disabilita il riuso e conserva la deduplicazione delle richieste simultanee. |
| `NEO_FINANCE_MARKET_TTL` | `300` | Secondi di riuso per dati degli strumenti e storico quotazioni. |
| `NEO_FINANCE_TIMEOUT` | `10` | Budget in secondi per la lettura HTTP, compreso un eventuale retry di connessione su GET. |

## Uso e disconnessione

- «Quanta liquidità ho disponibile?» e «Quanto vale il mio portafoglio?» producono una risposta locale.
- «Mostrami il portafoglio» e «Fammi un grafico della distribuzione del portafoglio» aprono Finance.
- «Quanto ho ricevuto in dividendi quest’anno?» e «Mostrami le ultime cinque transazioni» usano la porzione di storico disponibile.
- «Cerca l’ETF Vanguard FTSE All-World» cerca tra gli ETF. Per uno storico specifico usa l’ISIN quando più strumenti corrispondono al nome.
- Per le richieste che richiedono interpretazione e con il consenso cloud attivo, NEO valuta prima il dominio con E5. Se E5 si astiene, un riferimento esplicito al conto o alle proprie posizioni può comunque consentire a Gemini di scegliere lo strumento. Quando mancano entrambi, NEO chiede di chiarire. Gemini riceve solo la richiesta testuale e le definizioni degli strumenti Finance, per un solo giro di selezione. Dati del broker e risultati dei calcoli non vengono aggiunti al prompt.

Usa **Refresh data** per rileggere i dati del conto nella dashboard. I grafici usano gli intervalli 1 giorno, 5 giorni, 1 mese, 1 anno e storico disponibile. Il timestamp indica il momento in cui NEO ha recuperato i dati, che può variare per sezione. La dashboard usa grafici Canvas e controlli HTML deterministici all’interno della UI autenticata. Il visualizzatore 3D con Plotly ha un server separato e non riceve i dati Finance.

Disattiva **Local access** per scollegare NEO, revocare il consenso cloud e svuotare la cache in RAM. Per fermare il processo esterno usa `./scripts/neo-finance-sidecar stop`. Usa `./scripts/neo-finance-sidecar logout` per fermarlo e rimuovere anche cookie e chiave locali. Per revocare l’autorizzazione lato broker, usa i controlli dell’app Trade Republic quando disponibili. In caso di sessione scaduta, ripeti il login manuale.

## Come leggere i dati

- Il valore di mercato proviene dai dati della posizione, quando presenti. Per le posizioni che espongono solo la quantità netta, NEO cerca l’ultima chiusura TIB negli ultimi cinque giorni. Se il listino espone la valuta e il prezzo è per unità, NEO stima il valore moltiplicando la quantità per quella quotazione e ne mostra l’orario. Le richieste aggiuntive sono limitate a dodici strumenti per aggiornamento. Il patrimonio aggiunge il saldo di cassa, mentre la liquidità disponibile può essere inferiore al saldo. Gli importi sono separati per valuta, senza conversioni.
- Il capitale investito rappresenta il costo residuo delle posizioni aperte, quando disponibile. Il profitto o la perdita non realizzati corrispondono alla differenza tra valore di mercato e costo residuo. Se i dati di una valuta sono incompleti, le metriche aggregate interessate risultano indisponibili. Il profitto realizzato e il rendimento effettivo non sono calcolabili con certezza.
- Lo storico del patrimonio usa cassa più valore netto per ciascun conto. La variazione tra due punti incorpora i flussi di capitale. I prezzi storici degli strumenti usano la serie TIB del servizio. NEO non certifica che il prezzo corrente sia una quotazione in tempo reale.
- Trade Republic restituisce al massimo gli ultimi 500 elementi della timeline tramite questo upstream. NEO classifica i movimenti tramite i tipi del broker. Usa le etichette standard della timeline per distinguere acquisti, vendite o dividendi nei casi in cui il tipo da solo è generico. Gli aggregati includono soltanto i flussi riconosciuti con stato di accredito o regolamento leggibile. Documenti di negoziazione e notifiche di pagamento generiche rimangono consultabili e sono esclusi dagli aggregati per evitare possibili doppi conteggi. Ogni aggregato di entrate, uscite, dividendi, spese con carta o interessi è parziale. Un aggregato assente può indicare che i dati non sono leggibili o che il periodo non è coperto. Il tasso annuo sulla liquidità è separato dagli interessi accreditati e richiede un valore esplicitamente percentuale.
- Risposte incomplete, campi cambiati e conti non coperti possono limitare importi, grafici, ordini e alert. La ricerca usa la prima pagina upstream, fino a dieci risultati per tipo.

## Sicurezza e manutenzione

La patch del launcher toglie al server upstream tutte le rotte, incluse documentazione e dati personali, eccetto le dieci letture consentite e lo stato locale autenticato. In particolare non registra `place-order`, `cancel-order`, `set-price-alarm` e `delete-price-alarm`. Anche il client NEO controlla le coppie metodo e percorso. Alcune POST sono letture con parametri nel corpo. Il client verifica il marker del sidecar prima di inviare la chiave. Entrambi i server ascoltano su loopback. La dashboard verifica il token UI e l’origine e usa `Cache-Control: no-store`.

Il broker usa API non ufficiali che possono cambiare o essere limitate. Il processo isolato contiene cookie di una sessione web effettiva: conservali nel tuo profilo locale e non avviare il server upstream originale. Il filtro sulle rotte limita le operazioni accessibili via HTTP, mentre chi controlla l’utente Linux o può leggere i cookie rimane nel perimetro di fiducia. Il record di utilizzo di NEO conserva conteggi e tempi, senza testo del turno. I turni riconosciuti come Finance saltano cronologia, estrazione automatica e memoria. I riepiloghi brevi vengono mostrati in terminale e possono rimanere nello scrollback. Evita di digitare credenziali o dati sensibili in chat. I tool Finance non sono azioni per routine o timer.

La cache è in RAM, limitata e aggiornata su richiesta. Su un mini PC senza GPU non serve un modello dedicato al calcolo finanziario. Le richieste ambigue riusano il modello E5 del dispatcher. Prima di cambiare il commit upstream, ricontrolla schema delle risposte, autenticazione, lista di rotte e test. Comandi per il test offline:

```bash
.venv/bin/python -m unittest tests.test_finance tests.test_tool_router -v
```
