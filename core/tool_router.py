"""Semantic, local tool-domain routing with a conservative full-catalog fallback."""
import logging
import os
import re
from functools import cache
from pathlib import Path
from threading import Lock

from core.diagnostics import enabled, trace

# Each entry is encoded separately so a concrete match is not diluted by other
# tasks in the same domain. Compare the best match from each domain.
DOMAINS = {
    'conversation': (
        'Ciao, buongiorno, come stai?',
        'Grazie mille, ci sentiamo più tardi. Arrivederci!',
        'Piacere di conoscerti. Come ti chiami?',
        'Hi there! How are you doing today?',
        'Riesci a sentirmi? Sei ancora lì e puoi rispondermi?',
        'Ehi, sei disponibile? Mi ascolti?',
    ),
    'basic': (
        'Quando è caduto l’Impero bizantino?',
        'In che anno terminò il Sacro Romano Impero?',
        'Quando è finita la guerra dei Cent’anni?',
        'Chi era Dante Alighieri e quando è nato?',
        'Qual è la capitale della Francia?',
        'Spiegami in parole semplici che cos’è un algoritmo.',
        'Quanto fa sette per otto?',
        'What is the difference between a planet and a star?',
        'Chi ha fondato il club? In che anno è nata la squadra?',
        'Come funziona il fuorigioco nelle regole del calcio?',
    ),
    'finance': (
        'Quanto valgono gli strumenti che detengo nel mio portafoglio personale?',
        'Quanto denaro posso usare sul mio conto Trade Republic? Quanta liquidità disponibile ho?',
        'Consulta le mie transazioni e gli accrediti di dividendi e interessi ricevuti questa settimana.',
        'Verifica il saldo spendibile oggi sul mio conto Trade Republic.',
        'Controlla quanti soldi mi restano disponibili per le spese sul conto Trade Republic.',
        'Elenca le operazioni registrate negli ultimi giorni su Trade Republic, comprese entrate e uscite.',
        'Riepiloga i movimenti che ho fatto nel mio conto titoli e le ultime operazioni con la carta.',
        'Mostra l’andamento storico del mio conto e la ripartizione delle posizioni.',
        'Quali ordini o alert di prezzo ho già sul mio account Trade Republic?',
        'Cerca un ETF o un’obbligazione per nome e visualizza i prezzi storici del titolo.',
        'Quanto ho speso con la carta e quali depositi e prelievi ho effettuato?',
        'Show my Trade Republic portfolio, open orders and cash balance.',
    ),
    'calendar': (
        'Imposta come impegno la lezione di fisica ogni giovedì dalle 9:00 alle 11:00 fino al 15 gennaio.',
        'Metti in agenda il corso di inglese tutti i lunedì dalle otto e mezza alle dieci e mezza fino al 18 maggio.',
        'Aggiungi al calendario una lezione ricorrente tutti i mercoledì fino a fine semestre.',
        'Che impegni ho domani pomeriggio? Mostrami gli appuntamenti in agenda.',
        'Trova due ore libere in agenda questa settimana per studiare.',
        'Sposta l’appuntamento di venerdì alle 15 e annulla la prossima riunione.',
        'Ricordami di pagare la tassa venerdì alle 18 con un promemoria.',
        'Schedule a weekly class every Monday from 9 to 11 until June 10.',
        'Quando ho il prossimo allenamento o la mia partita di calcetto in agenda?',
        'A che ora ho lezione domani? Controlla il mio calendario personale.',
    ),
    'desktop': (
        'Apri Chrome sul computer.',
        'Apri VLC.',
        'Avvia il browser Firefox.',
        'Fammi vedere i file nella cartella Documenti.',
        'Leggi il testo del file appunti.txt sul computer.',
        'Crea un documento Word con questi appunti e salvalo sul desktop.',
        'Open the Downloads folder on my computer.',
    ),
    'visual': (
        'Mostrami il modello 3D di un divano.',
        'Crea una scena tridimensionale con una casa e due alberi.',
        'Aggiungi una sedia alla scena 3D e sposta il tavolo.',
        'Disegna un grafico a barre delle vendite e un diagramma del flusso.',
        'Render a 3D scene with three cars in a row.',
    ),
    'research_explicit': (
        'Cerca sul web fonti affidabili su questo argomento.',
        'Cerca online le notizie più recenti sulla città.',
        'Trova sul web le ultime notizie e riportami le fonti.',
        'Recupera fonti online su un personaggio storico.',
        'Controlla su internet se la notizia è vera.',
        'Verifica sul sito ufficiale a che ora inizia il prossimo incontro.',
        'Fammi una ricerca online e indicami le fonti che trovi.',
        'Consulta il portale del comune e dammi il link ufficiale.',
        'Find and cite public sources about this topic online.',
    ),
    'research': (
        'Quanti abitanti ha Torino?',
        'Quante persone vivono a Napoli?',
        'Qual è la popolazione del comune di Bologna?',
        'A quanto ammonta la popolazione attuale di Berlino?',
        'How many people live in Lisbon?',
        'Quanto vale oggi un euro in dollari?',
        'Qual è il prezzo attuale della benzina?',
        'Questo museo è aperto oggi?',
        'Che tempo farà domani in città?',
        'Quali sono le ultime notizie a Roma?',
        'Chi è attualmente il presidente di questo paese?',
        'Chi gioca domani in campionato? Quali partite di calcio sono in programma?',
        'quando gioca il club in campionato',
        'quando gioca il torino',
        'Quando scende in campo la squadra nella prossima partita?',
        'Quando gioca la prossima partita la Juventus e a che ora inizia?',
        'Qual è il prossimo incontro dell’Inter e contro chi gioca?',
        'Dove e quando si disputa la finale di Champions League?',
        'Quando si corre il prossimo Gran Premio di Formula 1 o di MotoGP?',
        'What time is the next Premier League match, and who is playing?',
    ),
    'email': (
        'Cerca nella posta l’email più recente di Luca.',
        'Leggi i messaggi non letti della mia casella di posta.',
        'Prepara una bozza di email per rispondere a questo messaggio.',
        'Apri la posta elettronica e mostrami le email ricevute.',
        'Find the email with the meeting invitation in my inbox.',
    ),
    'memory': (
        'Ricordi cosa ti avevo raccontato della lezione?',
        'Come si chiamava quel professore che ti avevo nominato?',
        'Cerca nei ricordi delle nostre conversazioni cosa avevo deciso.',
        'Ti ricordi qual è il mio libro preferito?',
        'What did I tell you about my previous project?',
    ),
    'system': (
        'Che ore sono adesso a New York?',
        'Quanta memoria RAM è libera sul computer?',
        'Quanto spazio rimane sul disco e che processore ho?',
        'Show my computer’s CPU, available memory and disk space.',
    ),
    'vision': (
        'Guarda dalla webcam e dimmi cosa vedi sulla scrivania.',
        'Riesci a leggere il testo che sto mostrando alla telecamera?',
        'Quante persone vedi davanti alla webcam?',
        'Look through the camera and describe what is in front of it.',
    ),
    'clipboard': (
        'Cosa ho copiato negli appunti? Mostrami il testo esatto che è nella clipboard.',
        'Qual è il contenuto attuale del buffer di copia? Leggimi gli appunti di sistema.',
        'Visualizza gli ultimi elementi che ho copiato. Cerca un link di ieri nella cronologia del copia e incolla.',
        'Metti la risposta negli appunti, ripristina il testo precedente o cancella lo storico.',
        'Read out my system clipboard and show its most recent items.',
        'Riportami pari pari il contenuto degli appunti, senza interpretarlo.',
        'Rileggi esattamente le parole del testo che ho copiato, così come sono.',
        'Dammi il brano che adesso è nel buffer di copia.',
        'Che testo vedo se incollo adesso?',
        'Mostrami il testo in memoria negli appunti, voglio solo vederlo.',
    ),
    'clipboard_transform': (
        'Spiegami quello che ho copiato. Aiutami a capire il significato del testo presente negli appunti.',
        'Me lo racconti con parole tue, il testo nel buffer di copia?',
        'Traduci in inglese il brano che ho appena copiato nella clipboard.',
        'Riassumi il contenuto copiato o correggi gli errori del codice negli appunti.',
        'Explain, summarize or translate the current clipboard text.',
    ),
    'deep': (
        'Dimostra formalmente la correttezza di questo algoritmo.',
        'Analizza questo problema complesso e confronta le strategie con un ragionamento passo per passo.',
        'Deriva la formula partendo dalle ipotesi e verifica i casi limite.',
        'Work through a rigorous solution of this advanced mathematics problem.',
    ),
}

# Tool-name prefixes are stable identifiers; they group the existing catalog
# without inspecting or changing the tool schemas themselves.
PREFIXES = {
    'calendar': ('agenda_',),
    'finance': ('finance_',),
    'desktop': ('desktop_',),
    'visual': ('show_model', 'show_scene', 'render_', 'search_models', 'edit_visual'),
    'research': ('search_web',),
    'email': ('email_',),
    'memory': ('search_memory',),
    'system': ('get_current_time', 'get_system_status'),
    'vision': ('inspect_camera',),
    'clipboard': ('get_clipboard', 'set_clipboard', 'search_clipboard', 'clear_clipboard_history', 'undo_clipboard'),
    'deep': ('delegate_deep',),
}

# Encode each example once per encoder. Keep the encoder object to detect replacement.
_CACHE_LOCK = Lock()
_CACHED_ENCODER = None
_CACHED_VECTORS = None
_SENTENCE_ENDINGS = frozenset('.!?…！？。')


def _normalize_query(question):
    end = len(question)
    while end and (question[end - 1].isspace() or question[end - 1] in _SENTENCE_ENDINGS):
        end -= 1
    return question[:end].lstrip().casefold()


def anchored_followup(question, recent):
    """Use conversation alone for a short factual follow-up with a matching subject."""
    if not recent or not re.fullmatch(r'(?:(?:e|allora) )?(?:quante|quanti) (?:[\w]+ )?(?:ha|ne ha)', _normalize_query(question)):
        return False
    words = set(re.findall(r'\b\w{4,}\b', question.casefold())) - {'quante', 'quanti', 'allora'}
    previous_question, previous_answer = recent[-1]
    previous = set(re.findall(r'\b\w{4,}\b', (previous_question + ' ' + previous_answer).casefold()))
    return bool(words & previous)


def stored_name_request(question):
    return bool(re.fullmatch(r'(?:come si chiama|qual è il nome d[ei]) (?:il )?mi[oa] (?:progetto|animale|libro|personaggio)(?: (?!e\b|poi\b|anche\b)\w+){0,7}', _normalize_query(question)))


def unresolved_reference(question, recent):
    return not recent and bool(re.fullmatch(
        r'(?:(?:puoi|potresti) )?(?:sistemar|modificar|corregger|rifar)(?:la|lo|li|le)(?: per me| per favore)?',
        _normalize_query(question)))


def _domain_vectors(encoder, np):
    global _CACHED_ENCODER, _CACHED_VECTORS
    with _CACHE_LOCK:
        if encoder is not _CACHED_ENCODER:
            _CACHED_VECTORS = {
                domain: np.stack([encoder.encode(example) for example in examples])
                for domain, examples in DOMAINS.items() if domain != 'finance'
            }
            _CACHED_ENCODER = encoder
        return _CACHED_VECTORS


def score_domains(question, domains, encoder):
    """Return each domain's best E5 cosine similarity to an individual example."""
    import numpy as np
    query = encoder.encode(question, query=True)
    vectors = _domain_vectors(encoder, np)
    if 'finance' in domains and 'finance' not in vectors:
        with _CACHE_LOCK:
            if 'finance' not in vectors:
                vectors['finance'] = np.stack([encoder.encode(example) for example in DOMAINS['finance']])
    if 'finance' in domains and 'basic' in domains:
        with _CACHE_LOCK:
            if 'finance_basic' not in vectors:
                vectors['finance_basic'] = np.stack([encoder.encode(example) for example in (
                    'Spiega cosa sono gli ETF e che differenza c’è tra azioni e obbligazioni.',
                    'Come funziona l’interesse composto? Definisci il rendimento di un investimento.',
                    'Cos’è Trade Republic? Come funzionano i dividendi in generale?',
                )])
    scores = [(vectors[domain] @ query).max() for domain in domains]
    if 'finance' in domains and 'basic' in domains:
        basic = domains.index('basic')
        scores[basic] = max(scores[basic], (vectors['finance_basic'] @ query).max())
    return np.array(scores)


@cache
def _load_encoder(path, threads):
    from memory.embeddings import E5BaseRouterEncoder
    return E5BaseRouterEncoder(path, threads)


def _tool_domain(schema):
    name = schema['function']['name']
    return next((domain for domain, prefixes in PREFIXES.items() if name.startswith(prefixes)), None)


def classify_intent(question, schemas, encoder=None, *, include_clipboard=False):
    """Return one confident semantic intent, or None when the match is ambiguous."""
    try:
        query = _normalize_query(question)
        if not query:
            return None
        import numpy as np
        threshold = float(os.getenv('NEO_TOOL_ROUTER_THRESHOLD', '0.68'))
        tolerance = float(os.getenv('NEO_TOOL_ROUTER_TOLERANCE', '0.03'))
        intent_tolerance = float(os.getenv('NEO_INTENT_ROUTER_TOLERANCE', '0.025'))
        if not all(0 <= value <= 1 for value in (threshold, tolerance, intent_tolerance)):
            return None
        if encoder is None:
            path = Path(os.getenv('NEO_TOOL_ROUTER_MODEL_DIR', 'models/embeddings/e5-base'))
            if not path.is_absolute():
                path = Path(__file__).resolve().parents[1] / path
            threads = int(os.getenv('NEO_TOOL_ROUTER_THREADS', '2'))
            if not 1 <= threads <= 16:
                raise ValueError('Thread router non validi')
            with _CACHE_LOCK:
                encoder = _load_encoder(path, threads)
        available = {_tool_domain(schema) for schema in schemas} | {'conversation', 'basic'}
        if 'research' in available:
            available.add('research_explicit')
        if include_clipboard and 'clipboard' in available:
            available.add('clipboard_transform')
        else:
            available.discard('clipboard')
        domains = [domain for domain in DOMAINS if domain in available]
        scores = score_domains(query, domains, encoder)
        if not np.isfinite(scores).all():
            return None
        first, second = np.argsort(scores)[-2:][::-1]
        intent = domains[first]
        margin = intent_tolerance if intent in {'conversation', 'basic', 'research', 'research_explicit'} else tolerance
        if intent == 'research_explicit':
            # A request to verify a current fact often resembles both search intents.
            threshold = max(threshold, .84)
            margin = min(intent_tolerance, .006)
        if intent == 'finance':
            threshold = max(threshold, .78)
        if intent in {'clipboard', 'clipboard_transform'}:
            # Clipboard scoring is gated by a clipboard reference and consent in its caller.
            threshold = max(threshold, .80)
            margin = .018 if intent == 'clipboard_transform' else .02
        gap = scores[first] - scores[second]
        accepted = scores[first] >= threshold and gap >= margin
        if enabled():
            trace('router.e5', candidates={name: round(float(score), 3) for name, score in zip(domains, scores)},
                  decision=intent if accepted else 'abstain',
                  reason='accepted' if accepted else ('score' if scores[first] < threshold else 'margin'),
                  threshold=threshold, gap=round(float(gap), 3), required_margin=margin)
        if accepted:
            return intent
    except Exception as exc:
        logging.getLogger(__name__).warning('Routing semantico non disponibile (%s)', type(exc).__name__)
    return None


def select_tool_schemas(schemas, domain):
    if domain == 'finance':
        return [schema for schema in schemas if _tool_domain(schema) == 'finance']
    if domain in {'clipboard', 'clipboard_transform'}:
        return [schema for schema in schemas if _tool_domain(schema) == 'clipboard']
    if domain not in PREFIXES:
        return schemas
    return [schema for schema in schemas if _tool_domain(schema) in {None, domain}]
