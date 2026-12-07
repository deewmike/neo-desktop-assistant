"""Format trusted prompt fragments and JSON without editing user content."""
import json
import re

_FENCE = re.compile(r'^\s*(`{3,}|~{3,})')


def compact_instructions(text):
    """Remove padding from authored prose, preserving fenced and indented blocks."""
    result = []
    fence = None
    for line in text.split('\n'):
        marker = _FENCE.match(line)
        if fence:
            result.append(line)
            if marker and marker[1][0] == fence[0] and len(marker[1]) >= len(fence) and not line[marker.end():].strip():
                fence = None
        elif marker:
            fence = marker[1]
            result.append(line)
        elif line.lstrip().startswith(('- ', '* ', '+ ')) and line[:1].isspace():
            result.append(line)
        elif line.strip():
            result.append(line if line.startswith(('    ', '\t')) else line.rstrip())
        else:
            # One blank line retains Markdown structure. Keep more inside code fences.
            if result and result[-1]:
                result.append('')
    while result and not result[-1]:
        result.pop()
    return '\n'.join(result)


def compact_json(value):
    return json.dumps(value, ensure_ascii=False, separators=(',', ':'))
