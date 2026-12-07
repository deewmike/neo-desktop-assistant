# Smart Clipboard

Smart Clipboard sincronizza testo tra la sessione grafica Linux e NEO, usando l’agente desktop già impiegato dalle azioni locali. Il processo NEO interroga l’agente ogni due secondi mentre la sincronizzazione è attiva. Ogni dispositivo ha uno storico separato. Per uso normale non si contattano modelli AI.

## Avvio

1. Installa `xclip` per X11 oppure `wl-clipboard` (comandi `wl-copy` e `wl-paste`) per Wayland. Sono dipendenze del sistema operativo, senza nuovi pacchetti Python.
2. Dalla radice di NEO, nella sessione grafica del dispositivo, avvia l’agente con `NEO_CLIPBOARD_ALLOW=1 .venv/bin/python -m actions.desktop_agent`. Se era già in esecuzione, riavvialo con questo comando.
3. Avvia NEO come al solito e digita `/clipboard` nel terminale. Si apre la sezione Smart Clipboard della dashboard locale.
4. Seleziona un dispositivo e premi **Apply** dopo aver scelto **Private** per uno storico temporaneo in RAM o **Save history** per uno storico su disco. Usa **Paused** per interrompere la sincronizzazione. All’avvio di NEO tutti i dispositivi sono in pausa.
5. Se vuoi chiedere a NEO di elaborare ciò che hai copiato, abilita **Allow model access on request**. Questa opzione consente al provider configurato di ricevere i soli risultati richiesti dagli strumenti degli appunti. Puoi usare ricerca e ripristino dalla dashboard anche senza attivarla.

La dashboard consente di cercare, aggiornare la vista, ripristinare ed eliminare singole copie o cancellare lo storico del dispositivo. La cancellazione rimuove lo storico selezionato e lascia inalterata la clipboard del sistema operativo.

## Comandi

- «Cosa ho copiato?» e «Leggimi quello che ho copiato» mostrano il testo corrente e lo fanno leggere a Piper in locale, con zero chiamate a Gemini. Per questa lettura non serve abilitare l’accesso del modello. Se Gemini seleziona get_clipboard per una richiesta di sola lettura meno diretta, NEO mostra e legge il testo in locale senza reinviarlo al modello.
- «Spiegami quello che ho copiato» e «Traduci quello che ho copiato in inglese» leggono il contenuto prima di inviarlo a Gemini in un’unica richiesta, se hai abilitato l’accesso del modello. Gemini interpreta il verbo e le riformulazioni; NEO usa il riferimento al testo copiato per scegliere se recuperare gli appunti. Se gli appunti non sono disponibili, NEO risponde in locale. Le richieste composte con una scrittura continuano a usare gli strumenti.
- «Traduci quello che ho copiato in inglese e metti il risultato negli appunti» legge, elabora e copia su richiesta.
- «Cerca il link che avevo copiato ieri» cerca nello storico secondo il fuso di NEO.
- «Unisci gli ultimi tre testi che ho copiato» consulta gli elementi recenti.
- «Metti la tua ultima risposta negli appunti» e «Rimetti negli appunti il testo precedente» sono operazioni locali.
- «Cancella la cronologia degli appunti» richiede «Confermo» nel turno successivo. La conferma scade dopo due minuti.

Quando sono attivi più dispositivi, indica il nome nella richiesta, per esempio «Spiegami quello che ho copiato sul dispositivo portatile».

## Configurazione e limiti

| Variabile | Default |
| --- | --- |
| `NEO_CLIPBOARD_ALLOW` nell’agente desktop | Disabilitato |
| `NEO_CLIPBOARD_DB` | `data/clipboard.sqlite3` |
| `NEO_CLIPBOARD_MAX_BYTES` | 12000 byte UTF-8, intervallo 128–12000 |
| `NEO_CLIPBOARD_HISTORY` | 50 elementi per dispositivo, intervallo 1–200 |
| `NEO_CLIPBOARD_RETENTION_DAYS` | 7 giorni, intervallo 1–365 |
| `NEO_CLIPBOARD_DEVICES` | Dispositivo `local` con URL e file del token dell’agente desktop esistente |

Per un altro dispositivo imposta, sul server NEO, ad esempio:

```bash
export NEO_CLIPBOARD_DEVICES='{"portatile":{"url":"https://portatile.example:8876","token_file":"/percorso/locale/portatile.token"}}'
```

Il file deve contenere il token di quell’agente con gli stessi permessi privati richiesti dal protocollo desktop. L’agente remoto usa `NEO_DESKTOP_BIND`, `NEO_DESKTOP_SSL_CERT` e `NEO_DESKTOP_SSL_KEY`, con un certificato riconosciuto dal server NEO. Per una CA privata, imposta `NEO_CLIPBOARD_CA_FILE` sul server con il percorso del certificato PEM da considerare attendibile. Usa questa configurazione solo in una rete privata. HTTP con token è ammesso esclusivamente su loopback. Per usare TLS anche sullo stesso PC, configura l’agente con certificato e chiave e imposta `NEO_DESKTOP_URL` con un URL HTTPS compatibile col certificato. La dashboard resta su loopback e richiede il token di sessione aperto da `/clipboard`.

Il filtro riconosce alcuni formati di credenziali, chiavi e URL sensibili, con possibili omissioni. Per le password e gli altri dati riservati usa **Paused**. Lo storico su disco è un database SQLite locale con permessi privati. La modalità **Private** mantiene le copie recenti in RAM e le scarta quando cambi modalità. La clipboard di sistema sopravvive separatamente secondo il comportamento della sessione grafica. Al riavvio è necessario riattivare la sincronizzazione.

Il monitoraggio campiona lo stato attuale del dispositivo. Copie sostituite prima del campione o durante una disconnessione possono andare perse. Su Wayland serve il supporto del compositor per `wl-clipboard`. La dashboard può continuare a mostrare gli elementi già salvati quando l’agente è assente. I risultati inoltrati al modello hanno un budget di testo e segnalano eventuali troncamenti. Sono supportati solo contenuti testuali.

Test delle API, della sincronizzazione e del flusso conversazionale simulato:

```bash
.venv/bin/python -m unittest tests.test_smart_clipboard
```
