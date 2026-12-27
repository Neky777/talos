"""Interprocedural effects on Blood's leading Vec descriptor.

Assume a nonzero capacity only on a guarded edge. Walk every reachable
block under that fact, checking uses of the descriptor and its projections.
The fact crosses a direct call only after proving the callee preserves it.
"""
from collections import Counter, defaultdict
from dataclasses import dataclass
import re

from .loops import FUNCTION, VEC, Miss, need
from .units import edit, matches

REG = r'%[\w.$]+'
BLOCK = r'(?:"[\w.$]+"|[\w.$]+)'
LABEL = re.compile(rf'^({BLOCK}):[^\n]*\n', re.M)
TOKEN = re.compile(REG)
GEP = re.compile(rf'({REG}) = getelementptr (?:inbounds )?i8, ptr ({REG}), i64 (\d+)')
FIELD = re.compile(rf'({REG}) = getelementptr (?:inbounds )?{VEC}, ptr ({REG}), i64 0, i32 ([012])')
LOAD = re.compile(rf'({REG}) = load (i64|ptr), ptr ({REG}), align 8')
EQUAL = re.compile(rf'({REG}) = icmp eq i64 ({REG}), 0')
BRANCH = re.compile(rf'br i1 ({REG}), label %({BLOCK}), label %({BLOCK})')
CALL = re.compile(rf'(?:{REG} = )?call fastcc [^@]+@"?(blood\$[\w.$]+)"?\(ptr ({REG})(?:, .*)?\)')
RECEIVER = re.compile(r'\(ptr noalias nonnull (?:nocapture )?align 8 (?:captures\(none\) )?'
                      r'dereferenceable\((\d+)\) %arg_0(?:,|\))')
RESULT = re.compile(r'^define (?:internal|hidden) fastcc (?:noundef )?(i\d+|\{ i64, i64 \}) @')
META = re.compile(r', ![a-zA-Z.]+ !(?:\d+|\{[^}]*\})')
VERSION_BUDGET = 4096


@dataclass
class Effects:
    calls: set
    guards: dict
    loads: dict


def blocks_of(body):
    need(body.startswith('entry_alloca:\n'))
    labels = list(LABEL.finditer(body))
    blocks = {}
    for i, label in enumerate(labels):
        need(not label[0].split(':', 1)[1].partition(';')[0].strip())
        need(label[1] not in blocks)
        stop = labels[i + 1].start() if i + 1 < len(labels) else len(body)
        lines = (s.partition(';')[0].strip() for s in body[label.end():stop].splitlines())
        code = [META.sub('', s) for s in lines if s]
        # A label outside this dialect must not hide another predecessor.
        need(not any(s.startswith(('br ', 'switch ', 'ret ', 'indirectbr ', 'invoke '))
                     or s == 'unreachable' or ': ' in s or s.endswith(':') for s in code[:-1]))
        blocks[label[1]] = code
    return blocks


def analyze(body):
    # Collect the base and constant projections even when LLVM prints the
    # defining block after a use. Reject any other address computation.
    blocks = blocks_of(body)
    offsets = {'%arg_0': 0}
    geps = {}
    reads = {}
    comparisons = {}
    users = defaultdict(list)
    for label, lines in blocks.items():
        for line in lines:
            g = GEP.fullmatch(line)
            f = FIELD.fullmatch(line)
            if g or f:
                m = g or f
                geps[m[1]] = (m[2], int(m[3]) * (1 if g else 8))
            elif (m := LOAD.fullmatch(line)):
                reads[m[1]] = m[2], m[3]
            elif (m := EQUAL.fullmatch(line)):
                comparisons[m[1]] = m[2]
            for token in TOKEN.findall(line.split(' = ', 1)[-1]):
                users[token].append((label, line))

    pending = ['%arg_0']
    while pending:
        ptr = pending.pop()
        for _, line in users[ptr]:
            out = line.split(' = ', 1)[0]
            if out in geps and geps[out][0] == ptr:
                offsets[out] = offsets[ptr] + geps[out][1]
                need(offsets[out] < 2**31)
                pending.append(out)
    loads = {dst: (ty, offsets[ptr]) for dst, (ty, ptr) in reads.items()
             if ptr in offsets and (ty, offsets[ptr]) in (('ptr', 0), ('i64', 8), ('i64', 16))}

    # A store may only be ignored if its entire block is unreachable from
    # the owned edge. Alternate edges into a detach block are still visited.
    seen, guards, work = set(), {}, ['entry_alloca']
    while work:
        label = work.pop()
        if label in seen:
            continue
        seen.add(label)
        need(label in blocks and blocks[label])
        end = blocks[label][-1]
        test = BRANCH.fullmatch(end)
        if test:
            reg = comparisons.get(test[1])
            if (loads.get(reg) == ('i64', 16) and
                    any('call ptr @__blood_buf_cow_t_' in s for s in blocks.get(test[2], ()))):
                guards[label] = test[1]
                work.append(test[3])
            else:
                work.extend([test[2], test[3]])
        elif re.fullmatch(rf'br label %{BLOCK}', end):
            work.append(end[10:])
        else:
            need(end.startswith('ret ') or end == 'unreachable')

    calls = set()
    for ptr, offset in offsets.items():
        for block, line in users[ptr]:
            if block not in seen:
                continue
            if line.split(' = ', 1)[0] in geps:
                continue
            if re.fullmatch(rf'{REG} = load (?!volatile|atomic)[^@]+, ptr {re.escape(ptr)}, align \d+', line):
                continue
            if line.startswith('call void @llvm.assume(i1 true) [ "separate_storage"'):
                continue
            if offset >= 24 and line.startswith(('call void @llvm.memcpy.p0.p0.i64(',
                                                  'call void @llvm.memset.p0.i64(')):
                continue
            # A store to a later field is safe only when it does not save
            # a pointer derived from the argument.
            if offset >= 24 and line.startswith('store ') and re.search(
                    rf', ptr {re.escape(ptr)}, align \d+$', line):
                need(not set(TOKEN.findall(line.split(', ptr ' + ptr + ', align')[0])) & offsets.keys())
                continue
            call = CALL.fullmatch(line)
            if call and offset == 0 and call[2] == ptr:
                need(len([tok for tok in TOKEN.findall(line) if tok in offsets]) == 1)
                calls.add(call[1])
                continue
            raise Miss(line)
    return Effects(calls, guards, loads)


def summaries(functions):
    """Compute a least fixed point. Unresolved and recursive edges stay unknown."""
    effects, proven = {}, set()
    for key, (signature, body) in functions.items():
        receiver = RECEIVER.search(signature)
        if not receiver or int(receiver[1]) < 24:
            continue
        try:
            effects[key] = analyze(body)
        except Miss:
            continue
    while True:
        added = {k for k, v in effects.items() if k not in proven and v.calls <= proven}
        if not added:
            return {k: effects[k] for k in proven}
        proven.update(added)


EXTERNAL = re.compile(r'^(?:declare|define available_externally) [^@\n]*@"?(blood\$[\w.$]+)"?\(', re.M)
ATTRIBUTES = re.compile(r'^attributes #(\d+) = (.*)$', re.M)


def collect(units):
    functions = {}
    counts = Counter()
    external = set()
    for text in units.values():
        # A declaration or inline copy in another shard cannot refer to a
        # module-local definition, even if their symbol spellings coincide.
        for prefix in ('declare ', 'define available_externally '):
            external.update(m[1] for m in matches(EXTERNAL, prefix, text))
        for m in FUNCTION.finditer(text):
            head = m[0].split('\n', 1)[0]
            if head.startswith('define available_externally '):
                continue
            key = m[1].strip('"')
            counts[key] += 1
            if head.startswith(('define internal fastcc ', 'define hidden fastcc ')):
                functions[key] = head, m[2]
    return {k: v for k, v in functions.items() if counts[k] == 1 and
            (k not in external or v[0].startswith('define hidden '))}


def reuse_descriptor(body, effects):
    # Keep the original SSA names so numbered registers, phi operands and
    # metadata references remain valid. LLVM folds these identity operations.
    def reuse(m):
        line = META.sub('', m[0].strip())
        load = LOAD.fullmatch(line)
        if not load or load[1] not in effects.loads:
            return m[0]
        ty, offset = effects.loads[load[1]]
        if ty == 'ptr':
            return f'  {load[1]} = getelementptr i8, ptr %flow.data, i64 0'
        field = 'len' if offset == 8 else 'cap'
        return f'  {load[1]} = or i64 %flow.{field}, 0'

    return re.sub(r'^  %[\w.$]+ = load (?:i64|ptr), ptr .*$', reuse, body, flags=re.M)


def version(header, body, name, effects, attrs=''):
    result = RESULT.match(header)
    need(result and not any(x in header + attrs for x in
                            ('alwaysinline', 'sret', 'byval', 'comdat', '!dbg', 'personality', 'naked')))
    need('%flow.' not in body and 'blockaddress' not in body and not name.endswith('.shared'))
    args = header.split('@' + name + '(', 1)[1].rsplit(')', 1)[0].split(', ')
    forwarded = []
    for arg in args:
        m = re.fullmatch(r'(ptr|i\d+)(?: [\w()]+)* (%arg_\d+(?:_len|_ptr)?)', arg)
        need(m)
        forwarded.append(m[1] + ' ' + m[2])

    # Keep allocas in the entry block. The dispatch must precede all
    # observable work, so unsupported prologues cannot be versioned.
    entry = blocks_of(body)['entry_alloca']
    need(entry[-1] == 'br label %bb_0')
    locals_ = set()
    for line in entry[:-1]:
        if alloc := re.fullmatch(r'(%slot_\d+) = alloca i(\d+), align \d+', line):
            locals_.add(alloc.groups())
            continue
        if store := re.fullmatch(r'store i(\d+) %[\w.]+, ptr (%slot_\d+), align \d+', line):
            need((store[2], store[1]) in locals_)
            continue
        need(re.fullmatch(r'%[\w.]+ = (?:alloca |getelementptr |zext |icmp ).*', line)
             or re.fullmatch(r'call void @llvm.assume\(i1 %\w+\)', line))
    old = '  br label %bb_0\n'
    need(old in body and '\nbb_0:' in body and body.index(old) < body.index('\nbb_0:'))
    slow = name.rstrip('"') + '.shared' + ('"' if name.endswith('"') else '')
    fallback = header.replace('@' + name + '(', '@' + slow + '(').replace(
        'define hidden ', 'define internal ', 1)
    fallback = fallback[:-1] + ('cold {' if ' noinline ' in fallback else 'cold noinline {')
    prologue = f'''  %flow.data = load ptr, ptr %arg_0, align 8
  %flow.lp = getelementptr {VEC}, ptr %arg_0, i64 0, i32 1
  %flow.len = load i64, ptr %flow.lp, align 8
  %flow.cp = getelementptr {VEC}, ptr %arg_0, i64 0, i32 2
  %flow.raw = load i64, ptr %flow.cp, align 8
  %flow.cap = freeze i64 %flow.raw
  %flow.owned = icmp ne i64 %flow.cap, 0
  br i1 %flow.owned, label %bb_0, label %flow.slow
'''
    fast = reuse_descriptor(body, effects).replace(old, prologue, 1)
    for flag in effects.guards.values():
        fast = fast.replace(f'  br i1 {flag},', '  br i1 false,')
    ty = result[1]
    fast += f'''flow.slow:
  %flow.value = call fastcc {ty} @{slow}({", ".join(forwarded)})
  ret {ty} %flow.value
'''
    return header + '\n' + fast + '}\n\n' + fallback + '\n' + body + '}'


def optimize(paths):
    with edit(paths) as units:
        return rewrite_units(units)


def rewrite_units(units):
    eligible = {p: text for p, text in units.items()
                if re.search(r'^target triple = "(?:aarch64|arm64|x86_64)-', text, re.M)}
    functions = collect(eligible)
    proven = summaries(functions)
    changes = []
    budget = VERSION_BUDGET

    def transform(m):
        nonlocal budget
        name, body = m.groups()
        key = name.strip('"')
        effects = proven.get(key)
        if (not effects or len(effects.guards) < 3 or
                not m[0].startswith(('define internal ', 'define hidden ')) or key.startswith('blood$std.') or
                body.count('\n') > budget or ('ptr', 0) not in effects.loads.values() or
                ('i64', 8) not in effects.loads.values() or
                key.endswith('.shared') or any(key + '.shared' in s for s in units.values())):
            return m[0]
        try:
            header = functions[key][0]
            attrs = ' '.join(attributes[i] for i in re.findall(r'#(\d+)', header))
            rewritten = version(header, body, name, effects, attrs)
        except (Miss, KeyError):
            return m[0]
        changes.append((key.split('$')[1], len(effects.guards), len(effects.calls)))
        budget -= body.count('\n')
        return rewritten

    for path, text in eligible.items():
        attributes = dict(m.groups() for m in matches(ATTRIBUTES, 'attributes #', text))
        changed = FUNCTION.sub(transform, text)
        if changed != text:
            units[path] = changed
    return changes
