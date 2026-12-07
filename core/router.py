import re
from enum import Enum


class Route(str, Enum):
    FAST = 'FAST'
    STANDARD = 'STANDARD'
    DIRECT = 'DIRECT'  # Safe default if the model omits its routing marker.
    DEEP = 'DEEP'
    ACTION = 'ACTION'
    RESEARCH = 'RESEARCH'
    VISUAL = 'VISUAL'
    VISION = 'VISION'


_LOCAL_REPLIES = {
    **dict.fromkeys(('ciao', 'ciao neo', 'ciao, neo', 'ehi', 'ehi neo', 'salve', 'buongiorno', 'buonasera'),
                    'Ciao! Come posso aiutarti?'),
    **dict.fromkeys(('ci sei', 'ci sei neo', 'ci sei, neo', 'sei lì', 'ci sei ancora'),
                    'Sì, ci sono. Dimmi pure.'),
    'come va': 'Tutto bene, grazie! Come posso aiutarti?',
    'come stai': 'Tutto bene, grazie! Come posso aiutarti?',
    'grazie': 'Prego!',
    'grazie neo': 'Prego!',
    'chi sei': 'Sono NEO, il tuo assistente personale.',
    'come ti chiami': 'Mi chiamo NEO.',
}

_BASIC = re.compile(
    r"(?:(?:che )?cos(?:['’ ]?[èe])|che cosa [èe]|chi [èe]|chi era|chi fu|"
    r"chi ha (?:scritto|inventato|dipinto|scoperto)|quando (?:[èe] nato|[èe] nata|nacque|mor[iì])|"
    r"quale? [èe] la capitale|dove si trova|cosa significa|definisci) [\w’' -]{2,100}"
    r"|quanto fa -?\d+(?:[.,]\d+)?\s*(?:pi[uù]|meno|per|diviso(?: per)?|[+×*/-])\s*-?\d+(?:[.,]\d+)?"
)
_CURRENT_OR_ACTION = re.compile(
    r"\b(?:oggi|domani|ieri|attuale|attuali|ultim[oaie]|aggiornat[oaie]|meteo|notizie|"
    r"adesso|nuov[oaie]|prezz[oi]|versione|mio|mia|nostr[oaie]|cerca|apri|crea|mostra|salva)\b"
)

_FOLLOWUP_ACTION = re.compile(
    r"\b(?:e|poi|quindi)\s+(?:apri|chiudi|crea|mostra|salva|scrivi|invia|aggiungi|"
    r"cancella|modifica|cerca|prenota|imposta|ricordami)\b", re.I
)


def has_followup_action(text):
    return bool(_FOLLOWUP_ACTION.search(text))


def terminal_action_plan(question):
    """Recognize a chain consisting solely of supported, finite actions."""
    parts = re.split(r'\s*(?:[,;]\s*)?\b(?:e poi|dopodiché|quindi|poi|e)\b\s+', question.casefold().strip(' .!?'))
    if len(parts) != 2:
        return []
    plan = []
    for part in parts:
        app = re.fullmatch(r'(?:apri|avvia|lancia) (?:il browser )?(firefox|chrome|vscode|vs code|calculator|htop)', part)
        timer = re.fullmatch(r'(?:imposta|avvia|crea|metti) (?:un |il )?timer (?:di |per )(\d{1,4}) (second[oi]|minut[oi]|or[ae])(?: (?:chiamato|di nome) ([\w -]{1,60}))?', part)
        if app:
            plan.append(('desktop_open_app', {'application': app[1].replace(' ', '')}))
        elif timer:
            multiplier = {'s': 1, 'm': 60, 'o': 3600}[timer[2][0]]
            args = {'seconds': int(timer[1]) * multiplier}
            if timer[3]:
                args['name'] = timer[3]
            plan.append(('timer_create', args))
        else:
            return []
    return plan if {name for name, _ in plan} == {'desktop_open_app', 'timer_create'} else []


def infer_route(question):
    """Match standalone requests before preparing model context or schemas."""
    text = ' '.join(question.split()).strip(' .!?')
    normalized = text.casefold()
    reply = _LOCAL_REPLIES.get(normalized)
    if reply:
        return Route.FAST, reply
    if re.fullmatch(r'(?:in questo esercizio|per questo esempio|in questa simulazione) (?:\w+[ ,]+){2,24}\w+[.!] rispondi solo ok', normalized):
        return Route.FAST, 'OK'
    if any(mark in text for mark in (';', '?', '!')) or has_followup_action(text):
        return None, None
    if _BASIC.fullmatch(normalized) and not _CURRENT_OR_ACTION.search(normalized):
        return Route.FAST, None
    return None, None


class DirectRouteParser:
    """Remove a split streaming prefix without a separate LLM call."""
    markers = {
        f'[[{route.value}]]': route if route in {Route.FAST, Route.STANDARD} else Route.DIRECT
        for route in Route
    }

    def __init__(self):
        self.buffer = ''
        self.route = None
        self.strip_space = False

    def feed(self, text):
        if self.route is not None:
            if self.strip_space and text:
                self.strip_space = False
                text = text.lstrip()
            return text
        self.buffer += text
        candidate = self.buffer.lstrip()
        if not candidate and len(self.buffer) < 64:
            return ''
        for marker, route in self.markers.items():
            if candidate.startswith(marker):
                self.route = route
                rest = candidate[len(marker):].lstrip()
                self.buffer = ''
                self.strip_space = not rest
                return rest
        if candidate and any(marker.startswith(candidate) for marker in self.markers):
            return ''
        self.route = Route.DIRECT
        result, self.buffer = self.buffer, ''
        return result

    def finish(self):
        if self.route is None:
            self.route = Route.DIRECT
        result, self.buffer = self.buffer, ''
        return result
