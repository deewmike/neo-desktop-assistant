import hashlib
import re
from urllib.parse import urlsplit

HARD_LIMIT = 12_000

_SECRET = re.compile(
    r'-----BEGIN [^-\n]{0,40}PRIVATE KEY-----|\bBearer\s+[\w./+\-=]{12,}|'
    r'\b(?:password|passwd|secret|api[_ -]?key|access[_ -]?token)\s*[:=]\s*\S+|'
    r'\b(?:gsk_|tvly-|sk-(?:proj-)?|gh[pousr]_|github_pat_|AIza|xox[baprs]-|AKIA)[\w-]{12,}|'
    r'\beyJ[\w-]+\.eyJ[\w-]+\.[\w-]+', re.I,
)


def digest(text):
    return hashlib.sha256(text.encode('utf-8')).hexdigest()


def allowed(text, limit):
    if not isinstance(text, str) or not text.strip() or '\0' in text or _SECRET.search(text):
        return False
    try:
        if len(text.encode('utf-8')) > limit:
            return False
        for match in re.finditer(r'https?://[^\s]+', text, re.I):
            url = urlsplit(match.group())
            if url.username or re.search(r'(?:^|[&;])(?:token|access_token|key|api_key|password|signature)=', url.query, re.I):
                return False
    except (ValueError, UnicodeError):
        return False
    return True


def kind(text):
    value = text.strip()
    if re.fullmatch(r'https?://[^\s]+', value, re.I):
        return 'url'
    if re.fullmatch(r'[^\s@]+@[^\s@]+\.[^\s@]+', value):
        return 'email'
    if re.search(r'^\s*(?:```|def\s+\w+\(|class\s+\w+|import\s+\w+|(?:const|let|function)\s+\w+|SELECT\s+.+FROM\b|[{}]\s*$)', value, re.M | re.I):
        return 'code'
    if re.fullmatch(r'[+-]?\d+(?:[.,]\d+)?', value):
        return 'number'
    return 'text'
