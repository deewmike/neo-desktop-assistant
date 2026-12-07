"""Run from the NEO project root after cloning tge-assets into models/3d/kenney."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct

# Small bilingual starter vocabulary, not a semantic search engine.
ALIASES = {
    'car': 'auto automobile macchina', 'truck': 'camion', 'bus': 'autobus',
    'chair': 'sedia', 'table': 'tavolo', 'desk': 'scrivania', 'bed': 'letto',
    'sofa': 'divano', 'couch': 'divano', 'lamp': 'lampada', 'tree': 'albero',
    'flower': 'fiore', 'plant': 'pianta', 'rock': 'roccia pietra',
    'house': 'casa', 'building': 'edificio', 'door': 'porta', 'window': 'finestra',
    'road': 'strada', 'bridge': 'ponte', 'boat': 'barca', 'ship': 'nave',
    'plane': 'aereo', 'airplane': 'aereo', 'helicopter': 'elicottero',
    'bike': 'bici bicicletta', 'bicycle': 'bici bicicletta', 'train': 'treno',
    'robot': 'robot', 'computer': 'computer pc', 'monitor': 'schermo',
    'keyboard': 'tastiera', 'mouse': 'mouse', 'phone': 'telefono',
    'book': 'libro', 'apple': 'mela', 'banana': 'banana', 'pizza': 'pizza',
    'bread': 'pane', 'bottle': 'bottiglia', 'cup': 'tazza', 'sword': 'spada',
    'furniture': 'arredamento mobili', 'nature': 'natura', 'food': 'cibo',
    'vehicle': 'veicolo', 'vehicles': 'veicoli', 'space': 'spazio',
    'city': 'citta', 'animal': 'animale', 'animals': 'animali', 'tool': 'strumento',
    'motor': 'motore', 'gear': 'ingranaggio', 'rocket': 'razzo', 'satellite': 'satellite',
}
UNSUPPORTED = {'KHR_draco_mesh_compression', 'EXT_meshopt_compression', 'KHR_texture_basisu'}


def words(value):
    value = re.sub(r'([a-z0-9])([A-Z])', r'\1 \2', value)
    value = re.sub(r'([A-Z])([A-Z][a-z])', r'\1 \2', value)
    return re.findall(r'[a-z0-9]+', value.lower())


def supported_glb(path):
    with path.open('rb') as f:
        magic, version, length = struct.unpack('<4sII', f.read(12))
        if magic != b'glTF' or version != 2 or length != path.stat().st_size:
            return False
        size, kind = struct.unpack('<I4s', f.read(8))
        if kind != b'JSON' or size > min(length - 20, 32 * 1024**2):
            return False
        doc = json.loads(f.read(size))
    if UNSUPPORTED.intersection(doc.get('extensionsRequired', [])):
        return False
    return all(not x.get('uri') or x['uri'].startswith('data:')
               for key in ('buffers', 'images') for x in doc.get(key, []))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path('models/3d/kenney/packs'))
    args = parser.parse_args()
    root = args.root.resolve()
    if not root.is_dir():
        parser.error(f'Cartella assente: {root}. Esegui prima git clone.')
    entries, skipped = [], 0
    for path in sorted(root.rglob('*.glb')):
        if path.is_symlink() or not path.resolve().is_relative_to(root):
            skipped += 1
            continue
        try:
            if not supported_glb(path):
                skipped += 1
                continue
        except (OSError, ValueError, struct.error, TypeError):
            skipped += 1
            continue
        rel = path.relative_to(root)
        terms = words(path.stem)
        categories = words(' '.join(rel.parts[:-1]))
        tag_words = terms + categories
        tags = sorted(set(tag_words + [w for k in tag_words for w in ALIASES.get(k, '').split()]))
        slug = '_'.join(terms)[:72] or 'model'
        asset_id = 'kenney_' + slug + '_' + hashlib.sha256(rel.as_posix().encode()).hexdigest()[:12]
        entries.append({'id': asset_id, 'name': ' '.join(terms).title() or path.stem,
                        'tags': tags, 'description': 'Kenney low-poly / ' + ' '.join(categories),
                        'file': rel.as_posix(), 'license': 'CC0',
                        'source': 'Kenney / Hidencod/tge-assets'})
    if not entries:
        parser.error('Nessun GLB compatibile trovato; catalogo precedente non modificato.')
    out = root / 'catalog.json'
    tmp = root / 'catalog.json.tmp'
    tmp.write_text(json.dumps(entries, ensure_ascii=False, indent=2), encoding='utf-8')
    tmp.replace(out)
    print(f'Modelli registrati: {len(entries)}; esclusi: {skipped}')
    print(f'Catalogo: {out}\nRiavvia NEO per ricaricarlo.')


if __name__ == '__main__':
    main()
