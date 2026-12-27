"""Vectorize a byte-range scan, optionally widening bytes into a Vec or mutable slice.

The first rejected block goes back to Blood at its original index. This
keeps the break edge, exact byte position, scalar tail and all trap paths.
"""
from dataclasses import dataclass
import re

from .flow import BLOCK, BRANCH, LABEL, META, REG as SSA, blocks_of
from .loops import (Cursor, FUNCTION, Miss, REG, SLOT, VEC, checked_add,
                    need, split_blocks, write_pointer)
from .stack import uses_of

SLICE = '{ ptr, i64 }'
VIEW = r'blood\$std\.Vec\.view_of_mut_[0-9a-f]+(?:\$[0-9a-f]+)?'


@dataclass
class Prefix:
    header: str
    index: str
    limit: str
    src: str
    low: int
    high: int
    dest: str = ''
    offset: str = ''
    tag: str = ''
    cow: bool = False
    slice: bool = False
    mismatch: str = ''

    @property
    def lanes(self):
        # One 128-bit store for widening. Pure scans use a full input vector.
        return 4 if self.dest else 16


def match_range(c, blocks):
    # Blood lowers short-circuit || to two stores into a boolean temporary.
    data, = c.take(rf'{REG} = load i8, ptr %\w+, align 1')
    byte, = c.take(rf'store i8 {data}, ptr {SLOT}, align 1')
    val, slot = c.local(8)
    need(slot == byte)
    small, low = c.take(rf'{REG} = icmp ult i8 {val}, (-?\d+)')
    yes, upper = c.branch(small)
    c = Cursor(blocks, upper)
    val, slot = c.local(8)
    need(slot == byte)
    big, high = c.take(rf'{REG} = icmp ugt i8 {val}, (-?\d+)')
    yes2, no = c.branch(big)
    target = Cursor(blocks, yes).jump()
    need(Cursor(blocks, yes2).jump() == target)

    def boolean(label, truth):
        b = Cursor(blocks, label)
        v, = b.take(rf'{REG} = zext i1 {truth} to i8')
        flag, = b.take(rf'store i8 {v}, ptr {SLOT}, align 1')
        return flag, b.jump()

    flag, merge = boolean(target, 'true')
    need(boolean(no, 'false') == (flag, merge))
    c = Cursor(blocks, merge)
    raw, = c.take(rf'(%\w+\.b8) = load i8, ptr {flag}, align 1'
                  r', !range !(?:\d+|\{i8 0, i8 2\}), !noundef !(?:\d+|\{\})')
    stop, = c.take(rf'{REG} = trunc i8 {re.escape(raw)} to i1')
    mismatch, keep = c.branch(stop)
    write = Cursor(blocks, Cursor(blocks, keep).jump()).jump()
    c = Cursor(blocks, write)
    c.take(rf'{REG} = select i1 true, i8 0, i8 0')
    return c, byte, flag, int(low) % 256, int(high) % 256, mismatch


def direct_exit(blocks, header, done, mismatch):
    # Both the empty loop and the first rejected byte must reach the same
    # continuation through empty blocks. The new edge skips header values,
    # so none may be live after the header or enter a PHI at the join.
    try:
        join = Cursor(blocks, mismatch).jump()
        seen = {header, mismatch}
        while done != join:
            need(done not in seen)
            seen.add(done)
            done = Cursor(blocks, done).jump()
        need(join not in seen and blocks[join] and ' = phi ' not in blocks[join][0])
        defs = {s.split(' = ')[0] for s in blocks[header] if ' = ' in s}
        for label, code in blocks.items():
            if label != header:
                need(defs.isdisjoint(re.findall(r'%[\w.$]+', '\n'.join(code))))
        return mismatch
    except (Miss, KeyError):
        return ''


def inline_owner(blocks, site, init, defs, uses, preds):
    """Trace both fields of an inlined view_of_mut back to one Vec."""
    def operand(name, pattern):
        match = re.fullmatch(pattern, defs[name])
        need(match)
        return match[1]

    need(re.fullmatch(rf'"{VIEW}\.exit"', site))
    c = Cursor(blocks, site)
    ptr, empty, data, join = c.take(rf'({SSA}) = phi ptr \[ @__blood_buf_empty, %({BLOCK}) \], '
                                    rf'\[ ({SSA}), %({BLOCK}) \]')
    pair, = c.take(rf'({SSA}) = insertvalue {SLICE} poison, ptr {re.escape(ptr)}, 0')
    value, length = c.take(rf'({SSA}) = insertvalue {SLICE} {re.escape(pair)}, i64 ({SSA}), 1')
    need(value == init[1] and blocks[empty] == [f'br label %{site}'])
    c.exact(init[0])

    # Blood can prove exclusive access and remove the detach arm.
    # Otherwise prove the capacity guard and both possible data pointers.
    detached_path = blocks[join] != [f'br label %{site}']
    need(preds[site] == {empty, join})
    if detached_path:
        c = Cursor(blocks, join)
        base, guard, copy, detach = c.take(rf'{re.escape(data)} = phi ptr \[ ({SSA}), %({BLOCK}) \], '
                                           rf'\[ ({SSA}), %({BLOCK}) \]')
        c.exact(f'br label %{site}')
        c.end()
        need(len(blocks[guard]) == 2 and preds[join] == {guard, detach} and preds[detach] == {guard})
    else:
        base, guard = data, join
    need(len(preds[empty]) == 1 and preds[empty] == preds[guard])
    owner = operand(base, r'load ptr, ptr (%arg_\d+), align 8')
    load = rf'load i64, ptr ({SSA}), align 8'

    def checked_field(label, yes, no, index):
        branch = BRANCH.fullmatch(blocks[label][-1])
        need(branch and branch.groups()[1:] == (yes, no))
        val = operand(branch[1], rf'icmp eq i64 ({SSA}), 0')
        need(defs[operand(val, load)] == f'getelementptr inbounds {VEC}, ptr {owner}, i64 0, i32 {index}')
        return val

    size = checked_field(next(iter(preds[empty])), empty, guard, 1)
    if detached_path:
        cap = checked_field(guard, detach, join, 2)
        c = Cursor(blocks, detach)
        vec = 'poison'
        for i, item in enumerate((f'ptr {base}', f'i64 {size}', f'i64 {cap}')):
            vec, = c.take(rf'({SSA}) = insertvalue {VEC} {re.escape(vec)}, {re.escape(item)}, {i}')
        temp, = c.take(rf'store {VEC} {re.escape(vec)}, ptr ({SSA}), align 8')
        need(defs[temp] == f'alloca {VEC}, align 8' and len(uses[temp]) == 3)
        c.take(rf'{SSA} = call ptr @__blood_buf_cow_t_Buf_u32_[a-f0-9]+\(ptr nonnull {re.escape(temp)}, '
               rf'i64 {re.escape(size)}, i64 {re.escape(size)}, ptr @[\w.]+\)')
        vec, = c.take(rf'({SSA}) = load {VEC}, ptr {re.escape(temp)}, align 8')
        c.exact(f'{copy} = extractvalue {VEC} {vec}, 0')
        c.exact(f'store {VEC} {vec}, ptr {owner}, align 8')
        c.exact(f'br label %{join}')
        c.end()

    # The inliner still spills the length through a private local.
    slot = operand(length, load)
    need(defs[slot] == 'alloca i64, align 8' and len(uses[slot]) == 2)
    spill = re.fullmatch(rf'store i64 ({SSA}), ptr {re.escape(slot)}, align 8', META.sub('', uses[slot][0]))
    need(spill)
    field = operand(spill[1], load)
    need(defs[field] == f'getelementptr inbounds {VEC}, ptr {owner}, i64 0, i32 1')
    return owner


def check_slice(body, p, pre, signature):
    # Reject aliases of local names that the unquoted use lists cannot see.
    need(not re.search(r'[@%]"[^"\n]*[;\\]', body))
    blocks = blocks_of(body)
    uses = uses_of(body)
    defs, preds, stores = {}, {k: set() for k in blocks}, {}
    for label, code in blocks.items():
        need(code)
        end = code[-1]
        if branch := BRANCH.fullmatch(end):
            preds[branch[2]].add(label)
            preds[branch[3]].add(label)
        elif re.fullmatch(rf'br label %{BLOCK}', end):
            preds[end[10:]].add(label)
        else:
            need(end == 'unreachable' or end.startswith('ret '))
        for line in code:
            need('%"' not in line or line.startswith('br '))
            name, sep, op = line.partition(' = ')
            if sep:
                need(name not in defs)
                defs[name] = op
            if store := re.fullmatch(rf'store (?:{SLICE}|i32|i64) [^,]+, ptr {SLOT}, align [48]', line):
                stores.setdefault(store[1], []).append(label)

    need(len(preds[p.header]) == 2 and pre in preds[p.header] and len(stores[p.dest]) == 1)
    need(blocks[pre][-1] == f'br label %{p.header}')
    for line in uses[p.dest]:
        if init := re.fullmatch(rf'store {SLICE} ({SSA}), ptr {p.dest}, align 8', line):
            site = stores[p.dest][0]
            code = blocks[site]
            need(line in code)
            prev = code[code.index(line) - 1]
            call = re.fullmatch(rf'{re.escape(init[1])} = call fastcc {SLICE} '
                                rf'@(?:"{VIEW}"|{VIEW})\(ptr (%arg_\d+)\)', prev)
            owner = call[1] if call else inline_owner(blocks, site, init, defs, uses, preds)
            arg = re.search(rf'ptr noalias nonnull align 8 dereferenceable\((\d{{1,20}})\) {owner}(?=[,)])',
                            signature)
            need(arg and int(arg[1]) >= 24)
        elif field := re.fullmatch(rf'({SSA}) = getelementptr inbounds {SLICE}, ptr {p.dest}, i64 0, i32 1', line):
            loads = uses[field[1]]
            need(loads and all(re.fullmatch(rf'{SSA} = load i64, ptr {re.escape(field[1])}, align 8', use)
                               for use in loads))
        else:
            need(re.fullmatch(rf'{SSA} = load (?:{SLICE}|ptr), ptr {p.dest}, align 8'
                              r'(?:, !(?:alias\.scope|noalias) !\d+)*', line))
    # Every path to the new loads must have initialized their slots, even
    # when the very first byte would have taken the scalar break.
    for slot in filter(None, (p.dest, p.offset, p.tag, p.index, p.limit)):
        seen, work = set(stores[slot]), [pre]
        while work:
            label = work.pop()
            if label not in seen:
                need(preds[label] and label != 'entry_alloca')
                seen.add(label)
                work.extend(preds[label])


def check_trap(blocks, origin, *args):
    # LLVM may route the checked values through single-input LCSSA phis.
    branch = BRANCH.fullmatch(blocks[origin][-1])
    need(branch)
    c = Cursor(blocks, branch[2])
    kind = 'bounds' if args else 'integer_overflow'
    operands = ''
    for value in args:
        if ' = phi ' in c.peek():
            value, = c.take(rf'({SSA}) = phi i64 \[ {value}, %{origin} \]')
        operands += ', i64 ' + re.escape(value)
    c.take(rf'call void @__blood_trap_{kind}\(ptr @[\w.]+{operands}\)(?: #\d+)?')
    c.exact('unreachable')
    c.end()


def match_widen(c, blocks, p, byte, signature):
    x, p.offset = c.local()
    i, slot = c.local()
    need(slot == p.index)
    add = c.label
    c, at = checked_add(c, blocks, x, i)
    b, slot = c.local(8)
    need(slot == byte)
    wide, = c.take(rf'{REG} = zext i8 {b} to i32')
    mask, p.tag = c.local(32)
    val, = c.take(rf'{REG} = or i32 {mask}, {wide}')
    if f' = load {SLICE},' in c.peek():
        desc, p.dest = c.take(rf'{REG} = load {SLICE}, ptr {SLOT}, align 8')
        data, = c.take(rf'{REG} = extractvalue {SLICE} {desc}, 0')
        length, = c.take(rf'{REG} = extractvalue {SLICE} {desc}, 1')
        p.slice = True
    else:
        _, base = c.take(rf'{REG} = getelementptr inbounds i8, ptr (%arg_\d+), i64 0')
        p.cow = len(c.lines) == 7
        p.dest, data, length, cap = c.vec(p.cow)
        need(p.dest == base and re.search(rf'ptr noalias [^,]* {base}\b', signature))
    bad, = c.take(rf'{REG} = icmp uge i64 {at}, {length}')
    _, valid = c.branch(bad)
    if p.slice:
        if add != c.label:
            check_trap(blocks, add)
        check_trap(blocks, c.label, at, length)
    c = Cursor(blocks, valid)
    if p.cow:
        shared, = c.take(rf'{REG} = icmp eq i64 {cap}, 0')
        detach, write = c.branch(shared)
        c = Cursor(blocks, write)
        data = write_pointer(c, data, valid, detach)
    ptr, = c.take(rf'{REG} = getelementptr inbounds i32, ptr {data}, i64 {at}')
    c.exact(f'store i32 {val}, ptr {ptr}, align 4')
    return c


def recognize(blocks, header, signature):
    h = Cursor(blocks, header)
    old, index = h.local()
    limit = ''
    if ' = load ' in h.peek():
        end, limit = h.local()
    else:
        end = r'(%arg_\d+_len)'
    test = h.take(rf'{REG} = icmp ult i64 {old}, {end}')
    body, done = h.branch(test[0])
    c = Cursor(blocks, body)
    i, slot = c.local()
    need(slot == index)
    if 'icmp uge i64' in c.peek():
        bad, length = c.take(rf'{REG} = icmp uge i64 {i}, (%arg_\d+_len)')
        _, ok = c.branch(bad)
        c = Cursor(blocks, ok)
    else:
        length = None
    ptr, src = c.take(rf'{REG} = getelementptr inbounds i8, ptr (%arg_\d+)_ptr, i64 {i}')
    need(c.peek().endswith(f' = load i8, ptr {ptr}, align 1'))
    need(re.search(rf'ptr noalias readonly [^,]* {src}_ptr, i64 noundef {src}_len(?=[,)])', signature))
    need((limit or test[1] == src + '_len') and length in (None, src + '_len'))
    c, byte, flag, low, high, mismatch = match_range(c, blocks)
    need(low < high)
    p = Prefix(header, index, limit, src, low, high)
    if len(c.lines) > 4:
        c = match_widen(c, blocks, p, byte, signature)
        if p.cow:
            p.mismatch = direct_exit(blocks, header, done, mismatch)
        if p.slice:
            need(direct_exit(blocks, header, done, mismatch))
            if length:
                check_trap(blocks, body, i, length)
    val, slot = c.local()
    need(slot == index)
    inc, = c.take(rf'{REG} = add nuw i64 {val}, 1')
    c.exact(f'store i64 {inc}, ptr {index}, align 8')
    need(c.jump() == header)
    # The byte and boolean must have no observers outside this expression.
    # The remaining locals may be read afterwards but cannot escape by address.
    lines = [s for block in blocks.values() for s in block]
    if p.slice:
        need(f'{p.dest} = alloca {SLICE}, align 8' in blocks['entry_alloca'])
    slots = [s for s in (index, limit, p.offset, p.tag, byte, flag) if s]
    need(len(set(slots)) == len(slots))
    for slot in slots:
        ty = 8 if slot in (byte, flag) else 32 if slot == p.tag else 64
        alloc = f'{slot} = alloca i{ty}, align {ty // 8}'
        need(alloc in blocks['entry_alloca'])
        pattern = re.compile(rf'{slot}(?![\w.$])')
        uses = [line for line in lines if line != alloc and pattern.search(line)]
        if slot == byte:
            need(len(uses) == 3 + bool(p.dest))
        elif slot == flag:
            need(len(uses) == 3)
        else:
            value = rf'(?:{SSA}|-?\d+)' if p.slice else r'[^,]+'
            need(all(re.fullmatch(rf'(?:%\w+ = load i{ty}|store i{ty} {value}), ptr {slot}, align {ty // 8}', u)
                     for u in uses))
    preds = [k for k, b in blocks.items() if b and b[-1] == f'br label %{header}']
    need(len(preds) == 2 and c.label in preds)
    return p, next(k for k in preds if k != c.label)


def emit(p, probe=False):
    n = p.lanes
    vec = f'<{n} x i8>'
    bias = '<' + ', '.join([f'i8 {p.low}'] * n) + '>'
    bound = '%~bound' if p.limit else p.src + '_len'
    lines = [f'%~lo = load i64, ptr {p.index}, align 8']
    if p.limit:
        lines.append(f'%~bound = load i64, ptr {p.limit}, align 8')
    lines += [
        f'%~end = call i64 @llvm.umin.i64(i64 {bound}, i64 {p.src}_len)',
        f'%~more = icmp ult i64 %~lo, %~end',
        '%~count = sub i64 %~end, %~lo',
        f'%~full = icmp uge i64 %~count, {n}',
        '%~enough = and i1 %~more, %~full',
        f'br i1 %~enough, label %~check, label %{p.header}',
        '~check:',
    ]
    if probe and p.mismatch:
        # A non-matching first byte needs no ownership or destination checks.
        # The full-vector guard above proves this byte is in the input slice.
        lines += [
            f'%~firstp = getelementptr i8, ptr {p.src}_ptr, i64 %~lo',
            '%~first = load i8, ptr %~firstp, align 1',
            f'%~biasedfirst = sub i8 %~first, {p.low}',
            f'%~early = icmp ule i8 %~biasedfirst, {p.high - p.low}',
            f'br i1 %~early, label %~write, label %{p.mismatch}',
            '~write:',
        ]
    if p.dest:
        layout = SLICE if p.slice else VEC
        # noalias readonly on the input slice excludes overlap with stores.
        lines += [
            f'%~offset = load i64, ptr {p.offset}, align 8',
            f'%~lenp = getelementptr {layout}, ptr {p.dest}, i64 0, i32 1',
            '%~len = load i64, ptr %~lenp, align 8',
            '%~gap = sub i64 %~len, %~end',
            '%~fits = icmp uge i64 %~len, %~end',
            '%~offok = icmp ule i64 %~offset, %~gap',
            '%~room = and i1 %~fits, %~offok',
        ]
        safe = '%~room'
        if p.cow:
            lines += [
                f'%~capp = getelementptr {VEC}, ptr {p.dest}, i64 0, i32 2',
                '%~cap = load i64, ptr %~capp, align 8',
                '%~owned = icmp ne i64 %~cap, 0',
                '%~safe = and i1 %~owned, %~room',
            ]
            safe = '%~safe'
        lines += [
            f'br i1 {safe}, label %~setup, label %{p.header}',
            '~setup:',
            f'%~tag = load i32, ptr {p.tag}, align 4',
            f'%~head = insertelement <{n} x i32> poison, i32 %~tag, i32 0',
            f'%~mask = shufflevector <{n} x i32> %~head, <{n} x i32> poison, <{n} x i32> zeroinitializer',
            f'%~base = load ptr, ptr {p.dest}, align 8',
            '%~dst = getelementptr i32, ptr %~base, i64 %~offset',
        ]
    pre = 'setup' if p.dest else 'check'
    lines += [
        f'%~last = sub i64 %~end, {n}',
        'br label %~scan',
        '~scan:',
        f'%~i = phi i64 [ %~lo, %~{pre} ], [ %~next, %~accept ]',
        f'%~at = getelementptr i8, ptr {p.src}_ptr, i64 %~i',
        f'%~bytes = load {vec}, ptr %~at, align 1',
        f'%~biased = sub {vec} %~bytes, {bias}',
        f'%~max = call i8 @llvm.vector.reduce.umax.v{n}i8({vec} %~biased)',
        f'%~valid = icmp ule i8 %~max, {p.high - p.low}',
        'br i1 %~valid, label %~accept, label %~resume',
        '~accept:',
    ]
    if p.dest:
        lines += [
            f'%~wide = zext {vec} %~bytes to <{n} x i32>',
            f'%~result = or <{n} x i32> %~mask, %~wide',
            '%~out = getelementptr i32, ptr %~dst, i64 %~i',
            f'store <{n} x i32> %~result, ptr %~out, align 4',
        ]
    lines += [
        f'%~next = add i64 %~i, {n}',
        '%~again = icmp ule i64 %~next, %~last',
        'br i1 %~again, label %~scan, label %~resume',
        '~resume:',
        '%~stop = phi i64 [ %~i, %~scan ], [ %~next, %~accept ]',
        f'store i64 %~stop, ptr {p.index}, align 8',
        f'br label %{p.header}',
    ]
    return '\n'.join(('' if line.endswith(':') else '  ') + line
                     for line in lines).replace('~', 'prefix.' + p.header + '.')


def rewrite(text, *, probe=False):
    changes = []
    if not re.search(r'^target triple = "(?:aarch64|arm64|x86_64)-', text, re.M):
        return text, changes

    def transform(m):
        name, body = m.groups()
        if 'prefix.' in body or 'icmp ult i8 ' not in body or 'icmp ugt i8 ' not in body:
            return m[0]
        signature = m[0].split('\n', 1)[0]
        # A preheader may be the quoted exit label of an inlined borrow.
        # Keep its boundaries identical for analysis and insertion.
        blocks, raw = split_blocks(body, LABEL)
        changed = set()
        for header, lines in blocks.items():
            if len(lines) not in (3, 4) or 'icmp ult i64' not in lines[-2]:
                continue
            try:
                need(re.fullmatch(r'[\w.]+', header))
                p, pre = recognize(blocks, header, signature)
                if p.slice:
                    check_slice(body, p, pre, signature)
                need(pre not in changed)
                before, sep, after = raw[pre].rpartition(f'  br label %{header}\n')
                need(sep and not after.strip())
            except (Miss, KeyError):
                continue
            raw[pre] = before + emit(p, probe) + '\n' + after
            changed.add(pre)
            changes.append((name.strip('"').split('$')[1], p.lanes))
        if not changed:
            return m[0]
        return signature + '\n' + ''.join(x[0] + raw[x[1]] for x in LABEL.finditer(body)) + '}'

    result = FUNCTION.sub(transform, text)
    if changes:
        declarations = {'llvm.umin.i64': 'i64 @llvm.umin.i64(i64, i64)'}
        for _, n in changes:
            intrinsic = f'llvm.vector.reduce.umax.v{n}i8'
            declarations[intrinsic] = f'i8 @{intrinsic}(<{n} x i8>)'
        for key, decl in declarations.items():
            if not re.search(rf'^declare [^@\n]*@{re.escape(key)}\(', text, re.M):
                result += f'\ndeclare {decl}\n'
    return result, changes
