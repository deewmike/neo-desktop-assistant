# NEO

NEO è un assistente personale per Linux, utilizzabile da terminale, voce e interfaccia web. Riunisce agenda, timer, routine, azioni desktop, memoria, ricerca online e visualizzazioni. I servizi locali gestiscono dati e azioni; l'interpretazione può utilizzare Gemini e, se configurato, Ollama come fallback.

## Avvio rapido

Dalla cartella del progetto, in una sessione grafica:

```bash
.venv/bin/python main_productivity.py
```

Scrivi nel terminale o usa `/mic` per parlare. Apri [Productivity](http://127.0.0.1:8766/) per agenda, email, routine e timer; il [visualizzatore 3D](http://127.0.0.1:8765/) usa una porta separata. Gli indirizzi indicano le porte predefinite.

La Home **Wake up, Neo** mostra lo stato del Core in tempo reale. In **Visual effects** puoi scegliere **Full**, **Reduced** oppure **Off**. L’opzione **Digital Rain** controlla separatamente la cascata. NEO conserva queste preferenze nel browser.

Per le azioni desktop, avvia in un secondo terminale:

```bash
.venv/bin/python -m actions.desktop_agent
```

L'agente usa la porta `8876` per impostazione predefinita. Il suo elenco di applicazioni e le cartelle accessibili sono limitati; un avvio riuscito conferma la richiesta al sistema, non la comparsa della finestra.

## Installazione

Il progetto è destinato a Linux e può usare CPU senza GPU dedicata. Per un ambiente nuovo:

```bash
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -m pip check
```

Servono inoltre i modelli locali di audio e visione, una configurazione Gemini e, per la voce, microfono e uscita audio funzionanti. Il worker Vision controlla i propri modelli all’avvio. Se mancano, agenda, chat, voce e altri servizi restano disponibili. Non sovrascrivere un `.env` già configurato; non inserire credenziali nella documentazione. Le istruzioni e le opzioni sono nella [guida di installazione](docs/installazione.md).

## Comandi utili

| Comando | Funzione |
| --- | --- |
| `/mic` | Avvia l'ascolto. |
| `/stop` | Interrompe il turno corrente. |
| `/reset` | Cancella la cronologia in RAM della sessione. |
| `/mem` | Mostra i comandi della memoria. |
| `/gestures on`, `/gestures off` | Abilita o disabilita le azioni tramite gesti. |
| `/gestures list`, `/gestures reload` | Mostra o ricarica le associazioni. |
| `exit` | Chiude NEO. |

## Guide

- [Smart Clipboard](docs/smart-clipboard.md): sincronizzazione testuale, storico e modalità privata.
- [NEO Finance](docs/finance.md) consulta Trade Republic in sola lettura. Modulo opzionale, accessibile con `/finance` dopo la configurazione.
- [Installazione, configurazione e verifica](docs/installazione.md): dipendenze, modelli, variabili, porte e test.
- [Funzioni e uso quotidiano](docs/funzioni.md): agenda, email, timer, routine, desktop, 3D e webcam.
- [Architettura, modelli e memoria](docs/architettura.md): percorso delle richieste, strumenti, routing E5, provider, memoria e misurazione dei token.

## Struttura del progetto

| Percorso | Contenuto |
| --- | --- |
| `main_productivity.py` | Avvio integrato, console e ciclo di vita dei servizi. |
| `core/`, `providers/`, `config/` | Orchestrazione, routing, provider, impostazioni e prompt. |
| `productivity/`, `timers/`, `routines/` | Agenda, posta, interfaccia, timer e routine. |
| `actions/`, `tools/` | Agente desktop e strumenti registrati. |
| `memory/`, `models/` | Memoria e modelli locali. |
| `audio/`, `vision/`, `workers/` | Audio, webcam e processi di lavoro. |
| `rendering/`, `frontend/` | Servizio visuale e interfaccia 3D; `frontend/dist/` è necessario a runtime. |
| `data/` | Database e dati personali locali. |
| `finance/`, `scripts/neo-finance-sidecar` | Consultazione finanziaria, dashboard protetta e avvio del servizio Trade Republic. |
| `tests/`, `docs/` | Test automatici e documentazione. |
| `benchmarks/` | Benchmark offline e prove mirate con i provider configurati. |

## Test

```bash
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/python -m unittest routines.test_manager routines.test_integration timers.test_timer timers.test_actions -v
```

Molti test simulano API e dispositivi: non certificano la disponibilità reale di Gemini, Gmail, webcam, audio o azioni desktop. Le configurazioni, i database, i token e i modelli locali vanno preservati durante la manutenzione.

Una nuova copia del repository richiede la compilazione del visualizzatore e l’installazione dei modelli locali per le funzioni che li usano. Segui la [guida di installazione](docs/installazione.md).
