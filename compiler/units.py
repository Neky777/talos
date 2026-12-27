"""One in-memory edit of the compiler's temporary LLVM shards."""
from contextlib import contextmanager
import re


# A closing brace in column zero ends a definition. Match whole lines
# instead of testing for that brace at every character in the module.
BODY = r'(?:(?!})[^\n]*\n)*'


def matches(pattern, prefix, text):
    """Search for a literal first, then check all original anchors in place."""
    pos = 0
    while (start := text.find(prefix, pos)) >= 0:
        m = pattern.match(text, start)
        if m:
            yield m
            pos = m.end()
        else:
            pos = start + 1


@contextmanager
def edit(paths):
    # Keep insertion order. Several passes spend a shared budget in module
    # order. Preserve unchanged files and write only after every pass succeeds.
    original = {path: path.read_text() for path in paths}
    units = original.copy()
    yield units
    for path, text in units.items():
        if text != original[path]:
            path.write_text(text)


def reserved_symbols(units, marker):
    """Globals, aliases and functions share a namespace, even when quoted."""
    names = set()
    for text in units.values():
        # Only an escape in a quoted symbol can hide the literal marker.
        if marker not in text and not re.search(r'@"[^"\\\n]*\\', text):
            continue
        for m in re.finditer(r'@("[^"\n]*"|[-\w.$]+)', text):
            name = m[1].strip('"')
            if '\\' in name:
                name = re.sub(r'\\([0-9A-Fa-f]{2})', lambda x: chr(int(x[1], 16)), name)
            if marker in name:
                names.add(name)
    return names
