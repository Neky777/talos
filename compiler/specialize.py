"""Clone small branchy functions for literal arguments on direct Blood calls."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
import re

from .loops import FUNCTION
from .units import edit, matches, reserved_symbols

# Keep the calling convention, full parameter list and all attributes.
# Indirect calls and calls with runtime arguments continue to use the original.
COST_LIMIT = 4096
SYMBOL = r'"?(blood\$[\w.$]+\$[a-f0-9]{32})"?'
CALL = re.compile(r'\bcall fastcc (?:noundef )?i\d+ @' + SYMBOL + r'\(([^()\n]*)\)')
CALL_PREFIX = re.compile(r'[ \t]*(?:%(?:[-\w.$]+|"[^"\n]+")[ \t]*=[ \t]*)?'
                         r'(?:(?:tail|musttail|notail)[ \t]+)?')
DECL = re.compile(r'^declare hidden fastcc (?:noundef )?i\d+ @' + SYMBOL + r'\([^\n]*$', re.M)
PARAM = re.compile(r'(i(?:1|8|16|32|64)) noundef (%arg_\d+)')


@dataclass
class Callee:
    path: Path
    header: str
    body: str
    params: list
    switches: list


def candidate(path, m):
    name, body = m.groups()
    head = m[0].split('\n', 1)[0]
    if (not re.match(r'define (?:internal|hidden) fastcc (?:noundef )?i\d+ @', head)
            or not re.fullmatch(SYMBOL, name) or name.strip('"').startswith('blood$std.')
            or not 18 <= body.count('\n') <= 650 or 'br i1 ' not in body
            or 'blockaddress' in body or '...' in head or 'comdat' in head
            or '!dbg' in m[0] or 'personality' in head or name.strip('"') in body):
        return
    params = head.split('@' + name + '(', 1)[1].rsplit(')', 1)[0].split(', ')
    switches = []
    for idx, param in enumerate(params):
        arg = PARAM.fullmatch(param)
        if not arg:
            continue
        ty, local = arg.groups()
        if ty == 'i1':
            switches.append((idx, ty, local, None))
            continue
        # Only pursue integer arguments tested against a literal. A plain
        # offset or length is usually a poor trade for the code size.
        slot = re.search(rf'store {ty} {local}, ptr (%slot_\d+), align', body)
        if not slot:
            continue
        for v in re.findall(rf'(%\w+) = load {ty}, ptr {slot[1]}, align', body):
            literal = re.search(rf'icmp (?:eq|ne) {ty} {v}, (\d+)\n', body)
            if literal:
                switches.append((idx, ty, local, literal[1]))
                break
    if switches:
        return Callee(path, head, body, params, switches)


def optimize(paths):
    with edit(paths) as units:
        return rewrite_units(units)


def rewrite_units(units):
    candidates, counts, decls = {}, Counter(), {}
    for path, text in units.items():
        decls[path] = {d[1]: d[0] for d in matches(DECL, 'declare hidden fastcc ', text)}
        for m in FUNCTION.finditer(text):
            name = m[1].strip('"')
            counts[name] += 1
            fn = candidate(path, m)
            if fn:
                candidates[name] = fn

    def key(path, call):
        name = call[1]
        fn = candidates.get(name)
        if not fn or counts[name] != 1:
            return
        if path != fn.path and (not fn.header.startswith('define hidden ') or name not in decls[path]):
            return
        # A call-shaped substring in a constant or comment is not an instruction.
        start = call.string.rfind('\n', 0, call.start()) + 1
        if not CALL_PREFIX.fullmatch(call.string, start, call.start()):
            return
        args = call[2].split(', ')
        if len(args) != len(fn.params):
            return
        for idx, ty, local, expected in fn.switches:
            literal = re.fullmatch(rf'{ty} (true|false|\d+)', args[idx])
            if literal and (expected is None or literal[1] == expected):
                return name, idx, local, literal[1]

    if not candidates:
        return []
    # Keep only eligible call sites. A second full scan is unnecessary,
    # even when an out-of-module declaration must be appended.
    eligible = defaultdict(list)
    freq = Counter()
    for path, text in units.items():
        for c in matches(CALL, 'call fastcc ', text):
            item = key(path, c)
            if item:
                eligible[path].append((c.start(1), c.end(1), item))
                freq[item] += 1
    if not freq:
        return []
    additions = defaultdict(dict)
    chosen = {}
    reserved = reserved_symbols(units, '.const')
    budget = COST_LIMIT
    for item, sites in freq.most_common():
        name, idx, local, value = item
        f = candidates[name]
        cost = f.body.count('\n')
        new = f'{name}.const{idx}_{value}'
        if cost > budget or new in reserved:
            continue
        if sites < 2 and value not in ('true', 'false'):
            continue
        # Skip quoted text and comments when replacing the formal argument.
        body = re.sub(rf'"[^"]*"|;[^\n]*|({local})(?![-\w.$])',
                      lambda m: value if m[1] else m[0], f.body)
        head = f.header.replace(name, new, 1)
        additions[f.path][new] = head + '\n' + body + '}'
        chosen[item] = new
        budget -= cost

    for path, text in units.items():
        parts, end = [], 0
        for start, stop, item in eligible[path]:
            if item not in chosen:
                continue
            new, old = chosen[item], item[0]
            if candidates[old].path != path:
                additions[path][new] = decls[path][old].replace(old, new, 1)
            parts.extend((text[end:start], new))
            end = stop
        if additions[path] or parts:
            parts.append(text[end:])
            result = ''.join(parts)
            units[path] = result + '\n' + '\n'.join(additions[path].values()) + '\n'
    return [(name.split('$')[1], idx, value, freq[name, idx, local, value])
            for name, idx, local, value in chosen]
