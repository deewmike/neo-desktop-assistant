import json, re, unicodedata
from pathlib import Path
from .catalog_semantic import SemanticIndex
ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT/'models'/'3d'

def tokens(value):
    text=unicodedata.normalize('NFKD',value.lower())
    return set(re.findall(r'[a-z0-9]+',''.join(c for c in text if not unicodedata.combining(c))))

def _residential_words(asset):
    path = Path(asset.get('file', ''))
    if path.parent.as_posix() == 'kenney/packs/city-kit-suburban' and path.stem.startswith('building-type-'):
        return {'house', 'casa', 'abitazione', 'dwelling', 'residential'}
    return set()


# Match common Italian/English terms against names rather than pack/category tags.
_GROUPS = (
    'divano sofa couch settee', 'sedia chair', 'tavolo table', 'scrivania desk',
    'letto bed', 'lampada lamp', 'albero tree', 'abete fir', 'pino pine',
    'auto automobile macchina car', 'camion truck', 'aereo airplane plane aircraft',
    'elicottero helicopter', 'bici bicicletta bike bicycle', 'treno train',
    'casa house abitazione dwelling', 'edificio building', 'fiore flower', 'pianta plant',
    'porta door', 'finestra window', 'barca boat', 'nave ship', 'ponte bridge',
    'telefono phone', 'libro book', 'mela apple', 'bottiglia bottle',
    'tazza cup mug', 'motore motor', 'ingranaggio gear', 'cuscinetto bearing',
    'batteria battery', 'razzo rocket', 'satellite', 'computer pc',
    'rosso rossa red', 'verde green', 'blu blue', 'bianco bianca white',
    'nero nera black', 'giallo gialla yellow', 'elettrico electric',
    'sportivo sportiva sports sport', 'doppio doppia double',
)
_ALIASES = {word: frozenset(group.split()) for group in _GROUPS for word in group.split()}
_STOP = frozenset('a an the un uno una il lo la i le gli di da del della of modello model 3d'.split())

def _words(value):
    return tokens(re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', str(value)))

def lexical_matches(items, query):
    """Require every meaningful term and prefer names and exact IDs."""
    terms = _words(query) - _STOP
    if not terms:
        return []
    groups = {_ALIASES.get(term, frozenset({term})) for term in terms}
    ranked = []
    for asset in items.values():
        name = _words(asset.get('name', ''))
        ident = _words(asset['id']) | _residential_words(asset)
        metadata = _words(str(asset.get('tags', '')) + ' ' + str(asset.get('description', '')))
        named = sum(bool(g & name) for g in groups)
        identified = sum(bool(g & (name | ident)) for g in groups)
        # Allow metadata for modifiers, but require every term and at least one
        # name/ID match. For example, a 'furniture' tag alone is not a sofa.
        if not identified or not all(g & (name | ident | metadata) for g in groups):
            continue
        # Prefer exact names, then the most name matches, then simple variants.
        exact = named == len(groups) and all(any(w in g for g in groups) for w in name)
        ranked.append(((asset['id'] != query.strip(), not exact, -named, -identified, len(name), asset['id']), asset))
    return [asset for _, asset in sorted(ranked, key=lambda pair: pair[0])]

class Catalog:
    def __init__(self, root=ASSETS, *, semantic_db=None):
        self.root = Path(root).resolve()
        if semantic_db is None and self.root == ASSETS.resolve():
            semantic_db = ROOT / 'data' / 'catalog_embeddings.sqlite3'
        self._semantic = SemanticIndex(ROOT, Path(semantic_db)) if semantic_db is not None else None
        self.reload()
    def reload(self):
        items={}
        for p in sorted(self.root.rglob('catalog.json')):
            try:
                for item in json.loads(p.read_text()):
                    if not re.fullmatch(r'[a-zA-Z0-9_-]{1,100}',item['id']): continue
                    f=(p.parent/item['file']).resolve()
                    if not f.is_relative_to(self.root) or not f.is_file() or f.suffix.lower() not in ('.glb','.gltf'): continue
                    items[item['id']]={k:item.get(k,'') for k in ('id','name','tags','license','source','description')}
                    items[item['id']]['file']=f.relative_to(self.root).as_posix()
            except (OSError,ValueError,TypeError,KeyError): continue
        self.items=items
    def search(self, query='', limit=12, *, strict=False):
        items = self.items
        terms = _words(query) - _STOP
        if not terms:
            return [] if strict or query.strip() else [items[key] for key in sorted(items)[:limit]]
        exact_id = query.strip()
        if strict and exact_id in items:
            return [items[exact_id]][:limit]

        lexical = lexical_matches(items, query)
        if lexical:
            return lexical[:limit]

        if self._semantic and items:
            passages = tuple((asset['id'], ' '.join(
                [str(asset[field]) for field in ('name', 'description', 'tags')]
                + sorted(_residential_words(asset))
            )) for asset in items.values())
            matched_ids = self._semantic.matches(query.strip(), passages)
            if matched_ids:
                return [items[key] for key in matched_ids[:limit]]

        if strict:
            return []
        # Browsing can also find catalog categories through their metadata.
        return [items[key] for key in sorted(items) if terms <= _words(
            ' '.join(str(items[key][field]) for field in ('tags', 'description'))
        )][:limit]
