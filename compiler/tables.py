"""Lower proven partitions to constant LLVM byte tables, sharing equal pages."""
import re
from collections import Counter
from dataclasses import dataclass

from .ranges import Trace, Unsupported, parse, require
from .units import BODY, edit, matches, reserved_symbols


@dataclass
class Table:
    width: int
    result: int
    tail: int
    shift: int
    pages: bytes
    data: bytes

    @property
    def size(self):
        return len(self.pages) + len(self.data)


def pack(width, result, runs):
    # The final run can extend to UINT64_MAX. Never materialize it.
    end, tail = runs[-1]
    require(0 < end <= 2**21)
    raw = bytearray()
    for (lo, value), (hi, _) in zip(runs, runs[1:]):
        raw.extend(bytes([value]) * (hi - lo))
    if end <= 4096:
        # Avoid a branch altogether for byte classifiers.
        if width == 8:
            raw.extend(bytes([tail]) * (256 - end))
        return Table(width, result, tail, 0, b'', bytes(raw))
    candidates = []
    for shift in (6, 7, 8, 9):
        stride = 1 << shift
        blocks = {}
        indices = bytearray()
        for start in range(0, end, stride):
            chunk = bytes(raw[start:start + stride]).ljust(stride, bytes([tail]))
            index = blocks.setdefault(chunk, len(blocks))
            if index >= 256:
                break
            indices.append(index)
        else:
            candidates.append(Table(width, result, tail, shift, bytes(indices), b''.join(blocks)))
    require(candidates)
    return min(candidates, key=lambda t: t.size)


def emit(name, table):
    prefix = '@.talos.' + name
    globals_ = []

    def array(tag, content):
        escaped = ''.join(f'\\{byte:02X}' for byte in content)
        globals_.append(f'{prefix}.{tag} = private unnamed_addr constant '
                        f'[{len(content)} x i8] c"{escaped}", align 64')

    array('data', table.data)
    bound = (len(table.pages) << table.shift) if table.pages else len(table.data)
    width = table.width
    result = table.result
    lines = ['entry:']
    if bound < 1 << width:
        lines += [f'  %inside = icmp ult i{width} %arg_0, {bound}',
                  '  br i1 %inside, label %lookup, label %outside',
                  'outside:', f'  ret i{result} {table.tail}', 'lookup:']
    idx = '%arg_0'
    if width != 64:
        lines.append(f'  %x = zext i{width} %arg_0 to i64')
        idx = '%x'
    if table.pages:
        array('pages', table.pages)
        lines += [f'  %page = lshr i64 {idx}, {table.shift}',
                  f'  %p = getelementptr inbounds i8, ptr {prefix}.pages, i64 %page',
                  '  %id = load i8, ptr %p, align 1',
                  '  %wide = zext i8 %id to i64',
                  f'  %start = shl i64 %wide, {table.shift}',
                  f'  %low = and i64 {idx}, {(1 << table.shift) - 1}',
                  '  %index = or i64 %start, %low']
        idx = '%index'
    lines += [f'  %ptr = getelementptr inbounds i8, ptr {prefix}.data, i64 {idx}',
              '  %value = load i8, ptr %ptr, align 1']
    if result != 8:
        cast = 'trunc' if result == 1 else 'zext'
        lines += [f'  %out = {cast} i8 %value to i{result}', f'  ret i{result} %out']
    else:
        lines.append('  ret i8 %value')
    return '\n'.join(globals_), '\n'.join(lines)


# Rewrite the original shards, including their inline copies. Never feed the
# analysis toolchain's (possibly newer) LLVM dialect to the platform compiler.
HEADER = re.compile(r'^(define (?:hidden|internal|available_externally) fastcc (?:noundef )?i(\d+) '
                    r'@"?(blood\$[\w.$]+)"?\(i(\d+) noundef %arg_0\)[^\n]*\{)\n' + BODY + r'^\}', re.M)
DEFINITION = re.compile(r'^define (?:hidden|internal) [^@\n]*@"?(blood\$[\w.$]+)"?\(', re.M)


def optimize(ssa, shards):
    with edit(shards) as units:
        return rewrite_units(ssa, units)


def rewrite_units(ssa, units):
    # llvm-link can rename internal definitions. Accept only names with a
    # single authoritative definition in the original bundle.
    definitions = Counter(m[1] for text in units.values() for m in matches(DEFINITION, 'define ', text))
    functions, constants = parse(ssa)
    trace = Trace(functions, constants)
    reserved = reserved_symbols(units, '.talos.')
    tables = {}
    budget = 256 * 1024
    for name, fn in functions.items():
        if (not fn.input_bits or fn.cost < 6 or definitions[name] != 1 or
                f'.talos.{name}.data' in reserved):
            continue
        try:
            runs = trace.partition(name)
            if len(runs) < 6:
                continue
            table = pack(fn.input_bits, fn.result_bits, runs)
        except (Unsupported, KeyError, IndexError, ZeroDivisionError):
            continue
        if table.pages and f'.talos.{name}.pages' in reserved:
            continue
        if table.size <= min(65536, budget):
            tables[name] = table
            budget -= table.size

    rewritten = {}
    if not tables:
        return rewritten

    def lower(m):
        header, result, name, width = m.groups()
        t = tables.get(name)
        if not t or (int(width), int(result)) != (t.width, t.result):
            return m[0]
        constants, body = emit(name, t)
        rewritten[name] = t.size
        return f'{constants}\n{header}\n{body}\n}}'

    for path, text in units.items():
        updated = HEADER.sub(lower, text)
        if text != updated:
            units[path] = updated
    return rewritten
