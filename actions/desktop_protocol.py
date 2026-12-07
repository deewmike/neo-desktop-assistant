"""Shared configuration and arguments for NEO's desktop connection."""
import os
import re
import stat
from pathlib import Path
from urllib.parse import urlsplit


def validate_desktop_url(url):
    endpoint = urlsplit(url)
    allowed_transport = endpoint.scheme == 'https' or (
        endpoint.scheme == 'http' and endpoint.hostname in {'127.0.0.1', '::1', 'localhost'})
    if (not allowed_transport or not endpoint.hostname or endpoint.username is not None
            or endpoint.query or endpoint.fragment):
        raise ValueError('Indirizzo dell’agente desktop non valido.')
    return url.rstrip('/')


ROOT_NAMES = ('documents', 'desktop', 'downloads')
PORT = 8876


def token_file():
    if path := os.getenv('NEO_DESKTOP_TOKEN_FILE'):
        return Path(path).expanduser()
    if runtime := os.getenv('XDG_RUNTIME_DIR'):
        return Path(runtime) / 'neo-desktop.token'
    return Path.home() / '.config/neo/desktop.token'


def read_token(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, 'rb') as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
            raise ValueError('Permessi del token desktop non validi')
        token = stream.read(129).decode('ascii').strip()
    if not re.fullmatch(r'[A-Za-z0-9_-]{43}', token):
        raise ValueError('Token desktop non valido')
    return token
