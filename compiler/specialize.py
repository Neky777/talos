"""Clone small branchy functions for literal arguments on direct Blood calls."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
import re

from .loops import FUNCTION

# Keep the calling convention, full parameter list and all attributes.
# Indirect calls and calls with runtime arguments continue to use the original.
COST_LIMIT = 4096
SYMBOL = r'("?blood\$[\w.$]+\$[a-f0-9]{32}"?)'
CALL = re.compile(r'\bcall fastcc (?:noundef )?i\d+ @' + SYMBOL + r'\(([^()\n]*)\)')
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
            or '!dbg' in m[0] or 'personality' in head or name in body):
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


def specialized_name(name, slot, value):
    return name.rstrip('"') + '.const' + str(slot) + '_' + value + ('"' if name.endswith('"') else '')


def optimize(paths):
    units = {path: path.read_text() for path in paths}
    candidates, counts, decls = {}, Counter(), {}
    for path, text in units.items():
        decls[path] = {d[1]: d[0] for d in DECL.finditer(text)}
        for m in FUNCTION.finditer(text):
            counts[m[1]] += 1
            fn = candidate(path, m)
            if fn:
                candidates[m[1]] = fn

    def key(path, call):
        name = call[1]
        fn = candidates.get(name)
        if not fn or counts[name] != 1 or (path != fn.path and name not in decls[path]):
            return
        args = call[2].split(', ')
        if len(args) != len(fn.params):
            return
        for idx, ty, local, expected in fn.switches:
            literal = re.fullmatch(rf'{ty} (true|false|\d+)', args[idx])
            if literal and (expected is None or literal[1] == expected):
                return name, idx, local, literal[1]

    freq = Counter(key(path, c) for path, text in units.items() for c in CALL.finditer(text))
    freq.pop(None, None)
    additions = defaultdict(dict)
    chosen = {}
    budget = COST_LIMIT
    for item, sites in freq.most_common():
        name, idx, local, value = item
        f = candidates[name]
        cost = f.body.count('\n')
        new = specialized_name(name, idx, value)
        if cost > budget or any('@' + new + '(' in s for s in units.values()):
            continue
        if sites < 2 and value not in ('true', 'false'):
            continue
        body = re.sub(rf'{local}(?![\w.$])', value, f.body)
        head = f.header.replace('@' + name + '(', '@' + new + '(')
        additions[f.path][new] = head + '\n' + body + '}'
        chosen[item] = new
        budget -= cost

    for path, text in units.items():
        def redirect(m):
            item = key(path, m)
            if item not in chosen:
                return m[0]
            new, old = chosen[item], m[1]
            if candidates[old].path != path:
                additions[path][new] = decls[path][old].replace('@' + old + '(', '@' + new + '(')
            return m[0].replace('@' + old + '(', '@' + new + '(')

        result = CALL.sub(redirect, text)
        if additions[path] or result != text:
            path.write_text(result + '\n' + '\n'.join(additions[path].values()) + '\n')
    return [(name.strip('"').split('$')[1], idx, value, freq[name, idx, local, value])
            for name, idx, local, value in chosen]
