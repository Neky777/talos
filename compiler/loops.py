"""Version counted Blood Vec loops before scalar replacement erases their layout.

Recognize the *complete* unit-stride path through the emitted IR. Branches
for trapping, allocating or detaching a shared buffer stay in the original
loop. A single preheader guard can bypass it only for an entire legal range.
"""
from dataclasses import dataclass
from pathlib import Path
import re

from .units import BODY, edit


class Miss(Exception):
    """The candidate isn't in the supported subset."""


def need(condition):
    if not condition:
        raise Miss


REG = r'(%\w+)'
SLOT = r'(%slot_\d+)'
BASE = r'(%(?:arg|slot)_\d+)'
INT = r'i(8|16|32|64)'
VEC = '{ ptr, i64, i64 }'
FUNCTION = re.compile(r'^define [^\n]+@("?(?:blood\$[\w.$]+)"?)\([^\n]*\{\n(' + BODY + r')^}', re.M)
LABEL = re.compile(r'^([\w.]+):[^\n]*\n', re.M)


class Cursor:
    """Consume a basic block exactly. Only branch weights and load range tags vary."""

    def __init__(self, blocks, label):
        self.label = label
        self.lines = list(reversed(blocks[label]))

    def peek(self):
        need(self.lines)
        return self.lines[-1]

    def take(self, pattern):
        match = re.fullmatch(pattern, self.peek())
        need(match)
        self.lines.pop()
        return match.groups()

    def exact(self, line):
        need(self.peek() == line)
        self.lines.pop()

    def end(self):
        need(not self.lines)

    def jump(self):
        label, = self.take(r'br label %(\w+)')
        self.end()
        return label

    def branch(self, flag):
        yes, no = self.take(rf'br i1 {re.escape(flag)}, label %(\w+), label %(\w+)')
        self.end()
        return yes, no

    def local(self, bits=64):
        return self.take(rf'{REG} = load i{bits}, ptr {SLOT}, align {bits // 8}')

    def vec(self, capacity):
        data, base = self.take(rf'{REG} = load ptr, ptr {BASE}, align 8')
        prefix = f'getelementptr inbounds {VEC}, ptr {base}, i64 0, i32 '
        for index in range(1, 3 if capacity else 2):
            field, = self.take(REG + ' = ' + re.escape(prefix) + str(index))
            value, = self.take(rf'{REG} = load i64, ptr {field}, align 8')
            if index == 1:
                length = value
        return base, data, length, value if capacity else None


@dataclass
class Plan:
    header: str
    index: str
    limit: str
    scratch: tuple
    dst: str
    bits: int
    kind: str
    source: str = ''
    operand: str = ''
    cow: bool = False


def induction(blocks, header):
    h = Cursor(blocks, header)
    old, index = h.local()
    end, limit = h.local()
    more, = h.take(rf'{REG} = icmp ult i64 {old}, {end}')
    step, exit_label = h.branch(more)
    s = Cursor(blocks, step)
    i, slot = s.local()
    need(slot == index)
    inc, = s.take(rf'{REG} = add nuw i64 {i}, 1')
    nxt, = s.take(rf'store i64 {inc}, ptr {SLOT}, align 8')
    j, slot = s.local()
    need(slot == index)
    temp, = s.take(rf'store i64 {j}, ptr {SLOT}, align 8')
    k, slot = s.local()
    need(slot == temp)
    item, = s.take(rf'store i64 {k}, ptr {SLOT}, align 8')
    need(len({index, limit, nxt, temp, item}) == 5)
    body = s.jump()
    need(exit_label not in (body, header, step))
    return index, limit, (nxt, temp, item), body


def access(c):
    """Read the optional zero-offset address hint and the loop's index."""
    if 'getelementptr inbounds i8, ptr' in c.peek():
        c.take(rf'{REG} = getelementptr inbounds i8, ptr {BASE}, i64 0')
    return c.local()


def read_source(c, blocks, idx):
    checked = ' = getelementptr inbounds ' not in c.peek()
    if not checked:
        direct = re.fullmatch(rf'{REG} = getelementptr inbounds {INT}, ptr (%arg_\d+_ptr), i64 {idx}', c.peek())
        need(direct)
        source = data = direct[3]
    elif ' = load ptr,' in c.peek():
        source, data, length, _ = c.vec(False)
    else:
        guard = re.fullmatch(rf'{REG} = icmp uge i64 {idx}, (%arg_\d+)_len', c.peek())
        need(guard)
        source = data = guard[2] + '_ptr'
        length = guard[2] + '_len'
    if checked:
        bad, = c.take(rf'{REG} = icmp uge i64 {idx}, {length}')
        _, ok = c.branch(bad)
        c = Cursor(blocks, ok)
    ptr, bits = c.take(rf'{REG} = getelementptr inbounds {INT}, ptr {data}, i64 {idx}')
    bits = int(bits)
    value, = c.take(rf'{REG} = load i{bits}, ptr {ptr}, align {bits // 8}')
    kind, operand = 'copy', ''
    if ' = load ptr,' not in c.peek():
        other, operand = c.local(bits)
        value, kind = c.take(rf'{REG} = (or|xor|and) i{bits} {value}, {other}')
    return c, source, bits, value, kind, operand


def write_pointer(c, direct, predecessor, alternate):
    phi, = c.take(REG + rf' = phi ptr \[ {direct}, %{predecessor} \], \[ %[\w.]+, %{alternate} \]')
    return phi


def append_path(c, blocks, value, bits):
    dst, data, length, cap = c.vec(True)
    pre = c.jump()
    c = Cursor(blocks, pre)
    full, = c.take(rf'{REG} = icmp uge i64 {length}, {cap}')
    _, write = c.branch(full)
    c = Cursor(blocks, write)
    data = write_pointer(c, data, pre, r'bp_alloc_\d+')
    if c.peek().startswith('call void @llvm.assume'):
        c.exact(f'call void @llvm.assume(i1 true) [ "separate_storage"(ptr {data}, ptr {dst}) ]')
    nxt, = c.take(rf'{REG} = add nuw i64 {length}, 1')
    ptr, = c.take(rf'{REG} = getelementptr inbounds i{bits}, ptr {data}, i64 {length}')
    c.exact(f'store i{bits} {value}, ptr {ptr}, align {bits // 8}')
    lp, = c.take(REG + ' = ' + re.escape(f'getelementptr inbounds {VEC}, ptr {dst}, i64 0, i32 1'))
    c.exact(f'store i64 {nxt}, ptr {lp}, align 8')
    return dst, c.jump()


def store_path(c, blocks, idx, value, bits, *, bounds=True):
    cow = len(c.lines) == (7 if bounds else 6)
    dst, data, length, cap = c.vec(cow)
    if bounds:
        bad, = c.take(rf'{REG} = icmp uge i64 {idx}, {length}')
        _, valid = c.branch(bad)
    else:
        valid = c.jump()
    c = Cursor(blocks, valid)
    if cow:
        shared, = c.take(rf'{REG} = icmp eq i64 {cap}, 0')
        detach, write = c.branch(shared)
        c = Cursor(blocks, write)
        data = write_pointer(c, data, valid, detach)
    ptr, = c.take(rf'{REG} = getelementptr inbounds i{bits}, ptr {data}, i64 {idx}')
    c.exact(f'store i{bits} {value}, ptr {ptr}, align {bits // 8}')
    return dst, c.jump(), cow, c.label


def checked_add(c, blocks, a, b):
    """Both Blood forms are safe when the range guard proves no wrap."""
    if ' = add nuw ' in c.peek():
        result, = c.take(rf'{REG} = add nuw i64 {a}, {b}')
        return c, result
    pair = r'\{ i64, i1 \}'
    add, = c.take(rf'{REG} = call {pair} @llvm\.uadd\.with\.overflow\.i64\(i64 {a}, i64 {b}\)')
    bad, = c.take(rf'{REG} = extractvalue {pair} {add}, 1')
    _, ok = c.branch(bad)
    c = Cursor(blocks, ok)
    result, = c.take(rf'{REG} = extractvalue {pair} {add}, 0')
    return c, result


def shift_path(c, blocks, idx, item, *, backward=False):
    # Only read ahead in the direction of iteration. Reading behind can
    # propagate the same value through the array and is not a memmove.
    i, slot = c.local()
    need(slot == item)
    distance, operand = c.local()
    if backward:
        offset, = c.take(rf'{REG} = sub nuw i64 {i}, {distance}')
    else:
        c, offset = checked_add(c, blocks, i, distance)
    while 'getelementptr inbounds i8,' in c.peek():
        c.take(rf'{REG} = getelementptr inbounds i8, ptr {BASE}, i64 0')
    base, data, length, _ = c.vec(False)
    bad, = c.take(rf'{REG} = icmp uge i64 {offset}, {length}')
    _, ok = c.branch(bad)
    c = Cursor(blocks, ok)
    ptr, bits = c.take(rf'{REG} = getelementptr inbounds {INT}, ptr {data}, i64 {offset}')
    bits = int(bits)
    value, = c.take(rf'{REG} = load i{bits}, ptr {ptr}, align {bits // 8}')
    dst, latch, cow, writer = store_path(c, blocks, idx, value, bits, bounds=backward)
    need(dst == base)
    return dst, latch, bits, operand, cow, writer


def fill_path(c, blocks, idx):
    value, bits, operand, alignment = c.take(rf'{REG} = load {INT}, ptr {SLOT}, align (\d+)')
    bits = int(bits)
    need(int(alignment) == bits // 8)
    dst, latch, cow, _ = store_path(c, blocks, idx, value, bits)
    return dst, latch, bits, operand, cow


def ascending(blocks, header):
    index, limit, scratch, body = induction(blocks, header)
    c = Cursor(blocks, body)
    idx, item = access(c)
    need(item == scratch[2])
    if re.fullmatch(rf'{REG} = load i64, ptr {item}, align 8', c.peek()):
        dst, latch, bits, op, cow, _ = shift_path(c, blocks, idx, item)
        plan = Plan(header, index, limit, scratch, dst, bits, 'shift', operand=op, cow=cow)
    elif re.match(r'%\w+ = load i\d+, ptr %slot_', c.peek()):
        dst, latch, bits, op, cow = fill_path(c, blocks, idx)
        plan = Plan(header, index, limit, scratch, dst, bits, 'fill', operand=op, cow=cow)
    else:
        c, src, bits, value, kind, op = read_source(c, blocks, idx)
        dst, latch = append_path(c, blocks, value, bits)
        need(dst != src)
        plan = Plan(header, index, limit, scratch, dst, bits, kind, src, op)
    back = Cursor(blocks, latch)
    inc, nxt = back.local()
    need(nxt == scratch[0])
    back.exact(f'store i64 {inc}, ptr {index}, align 8')
    need(back.jump() == header)
    return plan, latch


def descending(blocks, header):
    """while i > lo + d { i -= 1; v[i] = v[i - d] }"""
    h = Cursor(blocks, header)
    lo, limit = h.local()
    delta, distance = h.local()
    h, start = checked_add(h, blocks, lo, delta)
    old, index = h.local()
    need(len({index, limit, distance}) == 3)
    more, = h.take(rf'{REG} = icmp ugt i64 {old}, {start}')
    body, exit_label = h.branch(more)
    need(exit_label not in (body, header))
    c = Cursor(blocks, body)
    i, slot = c.local()
    need(slot == index)
    dec, = c.take(rf'{REG} = sub nuw i64 {i}, 1')
    c.exact(f'store i64 {dec}, ptr {index}, align 8')
    idx, slot = access(c)
    need(slot == index)
    dst, target, bits, op, cow, writer = shift_path(c, blocks, idx, index, backward=True)
    need(op == distance and target == header)
    return Plan(header, index, limit, (), dst, bits, 'rshift', operand=op, cow=cow), writer


def recognize(blocks, header, signature):
    if len(blocks[header]) == 4:
        plan, latch = ascending(blocks, header)
    else:
        plan, latch = descending(blocks, header)

    # Require private, non-escaping loop temporaries, and parameters or a
    # distinct local vector for the storage descriptors. A nested pointer
    # chase, volatile access or extra operation disqualifies the loop.
    entry = blocks['entry_alloca']
    locals_ = [plan.index, plan.limit, *plan.scratch]
    op = plan.operand
    if op:
        need(op not in locals_)
        locals_.append(op)
    for local in locals_:
        ty = plan.bits if local == op and plan.kind not in ('shift', 'rshift') else 64
        need(f'{local} = alloca i{ty}, align {ty // 8}' in entry)
        token = re.compile(rf'{local}\b')
        for statements in blocks.values():
            for line in statements:
                if token.search(line):
                    need(line.startswith(f'{local} = alloca ') or
                         re.fullmatch(rf'(?:%\w+ = load i{ty}|store i{ty} [^,]+), ptr {local}, align {ty // 8}', line))
    for base in (plan.dst, plan.source):
        if base.startswith('%arg_'):
            need(re.search(rf'ptr noalias [^,]* {base}\b', signature))
            if base.endswith('_ptr'):
                need(re.search(rf'i64 noundef {base[:-4]}_len\b', signature))
        elif base:
            need(base not in locals_ and any(line.startswith(base + ' = alloca %S_') for line in entry))
    preds = [label for label, lines in blocks.items() if lines and lines[-1] == f'br label %{header}']
    need(len(preds) == 2 and latch in preds)
    pre = next(x for x in preds if x != latch)
    need(pre != header)
    return plan, pre


def fast_path(p):
    """Emit one guarded bulk operation. The old header also handles loop exit."""
    ty, size = f'i{p.bits}', p.bits // 8
    lanes = 16 // size
    vec = f'<{lanes} x {ty}>'
    prefix = 'talos.' + p.header + '.'
    lines = []

    def emit(line):
        lines.append('  ' + line)

    def label(name):
        lines.append(prefix + name + ':')

    def field(name, base, number):
        emit(f'%~{name}p = getelementptr {VEC}, ptr {base}, i64 0, i32 {number}')
        emit(f'%~{name} = load i64, ptr %~{name}p, align 8')

    if p.kind == 'rshift':
        emit(f'%~first = load i64, ptr {p.limit}, align 8')
        emit(f'%~offset = load i64, ptr {p.operand}, align 8')
        emit('%~start = add i64 %~first, %~offset')
        emit('%~nowrap = icmp uge i64 %~start, %~first')
        emit(f'%~end = load i64, ptr {p.index}, align 8')
    else:
        emit(f'%~start = load i64, ptr {p.index}, align 8')
        emit(f'%~end = load i64, ptr {p.limit}, align 8')
    emit('%~count = sub i64 %~end, %~start')
    emit('%~forward = icmp ult i64 %~start, %~end')
    if p.kind == 'rshift':
        emit('%~enter = and i1 %~forward, %~nowrap')
    else:
        emit(f'%~large = icmp uge i64 %~count, {1 if p.kind in ("copy", "shift") else lanes}')
        emit('%~enter = and i1 %~forward, %~large')
    emit(f'br i1 %~enter, label %~check, label %{p.header}')
    label('check')
    emit(f'%~base = load ptr, ptr {p.dst}, align 8')
    field('len', p.dst, 1)
    if p.source or p.cow:
        field('cap', p.dst, 2)
    emit('%~small = icmp ult i64 %~end, 281474976710656')
    if p.source:
        if p.source.endswith('_ptr'):
            src, length = p.source, p.source[:-4] + '_len'
        else:
            emit(f'%~src = load ptr, ptr {p.source}, align 8')
            field('srclen', p.source, 1)
            src, length = '%~src', '%~srclen'
        emit(f'%~inside = icmp ule i64 %~end, {length}')
        emit('%~readable = and i1 %~small, %~inside')
        emit('%~total = add i64 %~len, %~count')
        emit('%~bounded = icmp ult i64 %~total, 281474976710656')
        emit('%~nowrap = icmp uge i64 %~total, %~len')
        emit('%~fits = icmp ule i64 %~total, %~cap')
        emit('%~space = and i1 %~fits, %~bounded')
        emit('%~writable = and i1 %~space, %~nowrap')
        emit('%~valid = and i1 %~readable, %~writable')
        emit(f'%~from = getelementptr {ty}, ptr {src}, i64 %~start')
        emit(f'%~to = getelementptr {ty}, ptr %~base, i64 %~len')
        # Disjoint Vec descriptors alone do not prove disjoint payloads.
        emit(f'%~bytes = mul i64 %~count, {size}')
        emit('%~a = ptrtoint ptr %~from to i64')
        emit('%~b = ptrtoint ptr %~to to i64')
        emit('%~ab = sub i64 %~a, %~b')
        emit('%~ba = sub i64 %~b, %~a')
        emit('%~left = icmp uge i64 %~ab, %~bytes')
        emit('%~right = icmp uge i64 %~ba, %~bytes')
        emit('%~apart = and i1 %~left, %~right')
        emit('%~safe = select i1 %~valid, i1 %~apart, i1 false')
    else:
        emit('%~inside = icmp ule i64 %~end, %~len')
        emit('%~fits = and i1 %~small, %~inside')
        if p.kind == 'shift':
            emit(f'%~offset = load i64, ptr {p.operand}, align 8')
            emit('%~gap = sub i64 %~len, %~end')
            emit('%~enough = icmp ule i64 %~offset, %~gap')
            emit('%~ok = and i1 %~fits, %~enough')
        else:
            emit('%~ok = and i1 %~fits, true')
        if p.cow:
            emit('%~owned = icmp ne i64 %~cap, 0')
            emit('%~safe = and i1 %~ok, %~owned')
        else:
            emit('%~safe = and i1 %~ok, true')
        emit(f'%~to = getelementptr {ty}, ptr %~base, i64 %~start')
    emit(f'br i1 %~safe, label %~bulk, label %{p.header}')
    label('bulk')
    if p.kind in ('shift', 'rshift'):
        if p.kind == 'rshift':
            emit(f'%~from = getelementptr {ty}, ptr %~base, i64 %~first')
        else:
            emit(f'%~from = getelementptr {ty}, ptr %~to, i64 %~offset')
        emit(f'%~bytes = mul i64 %~count, {size}')
        emit('call void @llvm.memmove.p0.p0.i64(ptr %~to, ptr %~from, i64 %~bytes, i1 false)')
    elif p.kind == 'copy':
        emit('call void @llvm.memcpy.p0.p0.i64(ptr %~to, ptr %~from, i64 %~bytes, i1 false)')
    else:
        emit(f'%~op = load {ty}, ptr {p.operand}, align {size}')
        emit(f'%~one = insertelement {vec} poison, {ty} %~op, i32 0')
        emit(f'%~splat = shufflevector {vec} %~one, {vec} poison, <{lanes} x i32> zeroinitializer')
        # Clamp the final vector to end exactly at count. Repeated lanes
        # write identical bits and cannot clobber any source lane.
        emit(f'%~last = sub i64 %~count, {lanes}')
        emit('br label %~vectors')
        label('vectors')
        emit('%~pos = phi i64 [ 0, %~bulk ], [ %~next, %~vectors ]')
        value = '%~splat'
        if p.source:
            emit(f'%~r = getelementptr {ty}, ptr %~from, i64 %~pos')
            emit(f'%~input = load {vec}, ptr %~r, align {size}')
            emit(f'%~result = {p.kind} {vec} %~input, %~splat')
            value = '%~result'
        emit(f'%~w = getelementptr {ty}, ptr %~to, i64 %~pos')
        emit(f'store {vec} {value}, ptr %~w, align {size}')
        emit(f'%~step = add i64 %~pos, {lanes}')
        emit('%~tail = icmp ugt i64 %~step, %~last')
        emit('%~next = select i1 %~tail, i64 %~last, i64 %~step')
        emit('%~done = icmp eq i64 %~pos, %~last')
        emit('br i1 %~done, label %~finish, label %~vectors')
        label('finish')
    if p.source:
        emit('store i64 %~total, ptr %~lenp, align 8')
    if p.kind == 'rshift':
        emit(f'store i64 %~start, ptr {p.index}, align 8')
    else:
        nxt, temp, item = p.scratch
        emit('%~prev = sub i64 %~end, 1')
        for slot, value in ((nxt, 'end'), (temp, 'prev'), (item, 'prev'), (p.index, 'end')):
            emit(f'store i64 %~{value}, ptr {slot}, align 8')
    emit(f'br label %{p.header}')
    return '\n'.join(lines).replace('%~', '%' + prefix)


def split_blocks(body, label_pattern=LABEL):
    labels = list(label_pattern.finditer(body))
    blocks, raw = {}, {}
    for i, m in enumerate(labels):
        stop = labels[i + 1].start() if i + 1 < len(labels) else len(body)
        raw[m[1]] = body[m.end():stop]
        lines = [line.partition(';')[0].strip() for line in raw[m[1]].splitlines()]
        blocks[m[1]] = [re.sub(r', !(?:prof|range) !(?:\d+|\{[^}]*\})$', '', line)
                        for line in lines if line]
    return blocks, raw


def rewrite(text):
    changes = []
    if not re.search(r'^target triple = "(?:aarch64|arm64|x86_64)-', text, re.M):
        return text, changes

    def function(m):
        name, body = m.groups()
        if 'talos.' in body or ('bp_pre_' not in body and 'bs_trap_' not in body and 'bs_inb_' not in body):
            return m[0]
        signature = m[0].split('\n', 1)[0]
        blocks, raw = split_blocks(body)
        patches = {}
        for header, lines in blocks.items():
            if not ((len(lines) == 4 and ' = icmp ult i64 ' in lines[2]) or
                    (len(lines) == 5 and '@llvm.uadd.with.overflow.i64' in lines[2]) or
                    (len(lines) == 6 and ' = icmp ugt i64 ' in lines[4])):
                continue
            try:
                plan, pre = recognize(blocks, header, signature)
                need(pre not in patches)
                before, sep, after = raw[pre].rpartition(f'  br label %{header}\n')
                need(sep and not after.strip())
            except (Miss, KeyError):
                continue
            patches[pre] = before + fast_path(plan) + '\n' + after
            changes.append((name.strip('"').split('$')[1], plan.kind, plan.bits))
        if not patches:
            return m[0]
        new = ''.join(match[0] + patches.get(match[1], raw[match[1]]) for match in LABEL.finditer(body))
        return signature + '\n' + new + '}'

    result = FUNCTION.sub(function, text)
    for op, intrinsic in [('copy', 'memcpy'), ('shift', 'memmove')]:
        decl = f'declare void @llvm.{intrinsic}.p0.p0.i64'
        if any(kind == op for _, kind, _ in changes) and decl not in text:
            result += f'\n{decl}(ptr, ptr, i64, i1 immarg)\n'
    return result, changes


def optimize(paths: list[Path]):
    with edit(paths) as units:
        return rewrite_units(units)


def rewrite_units(units):
    changes = []
    for path, source in units.items():
        text, local = rewrite(source)
        if local:
            changes.extend(local)
            units[path] = text
    return changes

