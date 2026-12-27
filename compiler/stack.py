"""Elide matched Blood allocation/free pairs for small, private zeroed vectors."""
import re
from collections import defaultdict

from .loops import FUNCTION, Miss, VEC, need

FRAME_BUDGET = 4096
NAME = r'%[\w.$]+'
ALLOC = re.compile(
    r'^  (?P<ptr>%b1h_\d+)_i = call fastcc i64 @"?blood\$std\.rt\.buf_alloc_zeroed_buf\$[a-f0-9]+"?'
    r'\(i64 (?P<count>\d+), i64 (?P<size>1|2|4|8), i64 %rtsite_\d+\)\n'
    r'  (?P=ptr) = inttoptr i64 (?P=ptr)_i to ptr$', re.M)
FREE = re.compile(
    r'(?:(%\w+) = )?call fastcc i8 @"?blood\$std\.rt\.buf_free_sized\$[a-f0-9]+"?'
    r'\(i64 (%bdpi_\d+), i64 %bdcap_\d+, i64 (1|2|4|8)\) (?:noinline|#\d+)')
MEMSET = 'llvm.memset.p0.i64'


def uses_of(body):
    """Conservative use lists. Unknown pointer uses are grounds to decline."""
    uses = defaultdict(list)
    for line in body.splitlines():
        stmt = line.partition(';')[0].strip()
        for value in re.findall(NAME, stmt.split(' = ', 1)[-1]):
            uses[value].append(stmt)
    return uses


def prove(body, alloc, uses):
    ptr, count, size = alloc.groups()
    bits = int(size) * 8
    need(uses[ptr + '_i'] == [f'{ptr} = inttoptr i64 {ptr}_i to ptr'])
    prev = 'poison'
    for i, v in enumerate([f'ptr {ptr}', f'i64 {count}', f'i64 {count}']):
        dest = f'{ptr}_v{i}'
        need(uses[ptr if i == 0 else prev] ==
             [f'{dest} = insertvalue {VEC} {prev}, {v}, {i}'])
        prev = dest
    stores = uses[prev]
    need(len(stores) == 1)
    dest = re.fullmatch(rf'store {VEC} {prev}, ptr (%areg_\d+), align 8', stores[0])
    need(dest)
    field = dest[1]
    alias = re.search(rf'^  {field} = getelementptr inbounds (%S_\w+), ptr (%areg_\d+), i64 0, i32 0$', body, re.M)
    need(alias)
    base = re.search(rf'^  {alias[2]} = getelementptr inbounds i8, ptr (%slot_\d+), i64 0$', body, re.M)
    need(base and f'  {base[1]} = alloca {alias[1]}, align 8\n' in body)
    slot = base[1]
    need(uses[alias[2]] == [alias[0].strip()])
    need(all(line in (stores[0], f'store {VEC} zeroinitializer, ptr {field}, align 8')
             for line in uses[field]))
    # The Vec descriptor itself cannot be moved, copied, resized or passed
    # to a callee. Follow the payload too, down to each scalar load/store.
    frees = []
    for line in uses[slot]:
        if line == base[0].strip() or line.startswith('call void @llvm.assume(i1 true) [ "separate_storage"'):
            continue
        hint = re.fullmatch(rf'(%areg_\d+) = getelementptr inbounds i8, ptr {slot}, i64 0', line)
        if hint:
            need(not uses[hint[1]])
            continue
        meta = re.fullmatch(rf'(%\w+) = getelementptr inbounds {VEC}, ptr {slot}, i64 0, i32 [12]', line)
        if meta:
            need(all(re.fullmatch(rf'%\w+ = load i64, ptr {meta[1]}, align 8(?:, !range .*)?', x)
                     for x in uses[meta[1]]))
            continue
        load = re.fullmatch(rf'(%\w+) = load ptr, ptr {slot}, align 8', line)
        need(load)
        for use in uses[load[1]]:
            if use == f'call void @llvm.assume(i1 true) [ "separate_storage"(ptr {load[1]}, ptr {slot}) ]':
                continue
            address = re.fullmatch(rf'(%bdpi_\d+) = ptrtoint ptr {load[1]} to i64', use)
            if address:
                need(len(uses[address[1]]) == 1)
                call = FREE.fullmatch(uses[address[1]][0])
                need(call and call[2] == address[1] and call[3] == size)
                need(body.count('  ' + call[0] + '\n') == 1)
                need(not call[1] or not uses[call[1]])
                frees.append(call)
                continue
            element = re.fullmatch(rf'(%\w+) = getelementptr inbounds i{bits}, ptr {load[1]}, i64 (?:%\w+|\d+)', use)
            need(element)
            for access in uses[element[1]]:
                need(re.fullmatch(rf'(?:%\w+ = load i{bits}|store i{bits} (?:%\w+|-?\d+)), '
                                  rf'ptr {element[1]}, align {size}', access))
    need(frees)
    return frees


def rewrite(text):
    changes = []
    if 'buf_alloc_zeroed_buf$' not in text or not re.search(
            r'^target triple = "(?:aarch64|arm64|x86_64)-', text, re.M):
        return text, changes

    def function(m):
        name, body = m.groups()
        if 'entry_alloca:\n' not in body or 'buf_free_sized$' not in body or name in body:
            return m[0]
        uses = None
        budget = FRAME_BUDGET
        for a in ALLOC.finditer(body):
            ptr, count, size = a.groups()
            length = int(count) * int(size)
            if not 0 < length <= budget:
                continue
            if uses is None:
                uses = uses_of(body)
            try:
                frees = prove(body, a, uses)
            except Miss:
                continue
            # Allocate once per function activation, zero at the original
            # site on every iteration, including when the vector is in a loop.
            body = body.replace('entry_alloca:\n',
                                f'entry_alloca:\n  {ptr} = alloca [{length} x i8], align 16\n', 1)
            body = body.replace(a[0], f'  call void @{MEMSET}(ptr align 16 {ptr}, i8 0, i64 {length}, i1 false)')
            for free in frees:
                # LLVM requires sequential numbering even for unused call results.
                replacement = f'  {free[1]} = select i1 true, i8 0, i8 0\n' if free[1] else ''
                body = body.replace('  ' + free[0] + '\n', replacement)
            budget -= length
            changes.append((name.strip('"').split('$')[1], length))
        return m[0].split('\n', 1)[0] + '\n' + body + '}'

    result = FUNCTION.sub(function, text)
    if changes and not re.search(r'^declare [^@\n]*@llvm\.memset\.p0\.i64\(', text, re.M):
        result += f'\ndeclare void @{MEMSET}(ptr, i8, i64, i1 immarg)\n'
    return result, changes
