import re


def normalize_for_speech(text):
    """Best-effort cleanup; the original text still goes to the terminal/UI."""
    text = re.sub(r'```[\s\S]*?```', ' Il codice è disponibile a schermo. ', text)
    text = re.sub(r'!?(?:\[([^\]]+)\])\([^)]*\)', r'\1', text)
    text = re.sub(r'https?://\S+', 'link a schermo', text)
    text = re.sub(r'(?m)^\s{0,3}(?:#{1,6}\s+|[-*+]\s+|\d+[.)]\s+|>\s*)', '', text)
    text = re.sub(r'```[\s\S]*$', ' Il codice è disponibile a schermo. ', text)
    text = re.sub(r'[*_`~#|]', '', text)
    return ' '.join(text.split())
