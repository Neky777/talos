"""Partial evaluation of pure integer classifiers over the complete input type.

We execute a trace with one symbolic input x, starting at the least uncovered
value. Each comparison shortens the trace's exclusive upper bound to the next
point at which its outcome could change. Every other operation must have a
concrete result (except copies and modular translations of x). A successful
return thus proves a whole interval, including every branch in every callee.
An unsupported instruction, trap or exhausted budget rejects the entire rewrite.
"""
import operator
import re
from dataclasses import dataclass
from functools import lru_cache


class Unsupported(Exception):
    pass


@dataclass(frozen=True)
class Symbol:
    offset: int = 0


@dataclass(frozen=True)
class Address:
    name: str
    index: int = 0


@dataclass
class Function:
    args: list
    blocks: dict
    result_bits: int
    input_bits: int
    cost: int


def require(ok):
    if not ok:
        raise Unsupported


def integer(value):
    require(type(value) is int)
    return value


def operand(text, bits):
    if text.startswith('%'):
        return text
    if text.startswith('@'):
        return Address(text)
    if text in ('true', 'false'):
        return int(text == 'true')
    require(re.fullmatch(r'-?\d+', text))
    return int(text) % (1 << bits)


def typed(text):
    ty, value = text.split(' ')
    return operand(value, 0 if ty == 'ptr' else int(ty[1:]))


# Parse only the instruction shapes actually interpreted. Unknown constructs
# remain barriers even if a later version of LLVM adds new syntax.
@lru_cache(maxsize=16384)
def decode(op):
    op = re.sub(r', !prof !\d+$', '', op)
    if op.startswith('br label %'):
        return 'jump', op[10:]
    m = re.fullmatch(r'br i1 (\S+), label %(\S+), label %(\S+)', op)
    if m:
        return 'branch', operand(m[1], 1), m[2], m[3]
    if op.startswith('ret i'):
        return 'return', typed(op[4:])
    if op.startswith('phi i'):
        _, ty, incoming = op.split(' ', 2)
        pairs = {}
        for part in incoming.split(' ], [ '):
            value, label = part.strip('[ ]').split(', %')
            pairs[label] = operand(value, int(ty[1:]))
        return 'phi', pairs
    m = re.fullmatch(r'icmp (eq|ne|ult|ule|ugt|uge) i(\d+) (\S+), (\S+)', op)
    if m:
        bits = int(m[2])
        return 'cmp', m[1], bits, operand(m[3], bits), operand(m[4], bits)
    m = re.fullmatch(r'(trunc|zext) i(\d+) (\S+) to i(\d+)', op)
    if m:
        return 'cast', operand(m[3], int(m[2])), (1 << int(m[4])) - 1
    m = re.fullmatch(r'(add|sub|mul|udiv|and|or|xor) (nuw )?i(\d+) (\S+), (\S+)', op)
    if m:
        bits = int(m[3])
        return 'bin', m[1], bool(m[2]), bits, operand(m[4], bits), operand(m[5], bits)
    m = re.fullmatch(r'call fastcc i\d+ @"(blood\$[\w.$]+)"\((.*)\)', op)
    if m:
        return 'call', m[1], [typed(x) for x in m[2].split(', ')]
    m = re.fullmatch(r'call void @llvm.assume\(i1 (\S+)\)', op)
    if m:
        return 'assume', operand(m[1], 1)
    m = re.fullmatch(r'call \{ i(\d+), i1 \} @llvm.uadd.with.overflow.i\d+\((.+), (.+)\)', op)
    if m:
        return 'uadd', 1 << int(m[1]), typed(m[2]), typed(m[3])
    m = re.fullmatch(r'extractvalue \{ i\d+, i1 \} (%\S+), ([01])', op)
    if m:
        return 'extract', m[1], int(m[2])
    m = re.fullmatch(r'getelementptr inbounds i32, ptr (\S+), i64 (\S+)', op)
    if m:
        return 'gep', operand(m[1], 0), operand(m[2], 64)
    m = re.fullmatch(r'load i32, ptr (%\S+), align 4', op)
    if m:
        return 'load', m[1]
    return ('barrier',)


FUNC = re.compile(r'^define (?:hidden|internal) fastcc (?:noundef )?i(1|8|16|32|64) '
                  r'@"(blood\$[\w.$]+)"\(([^\n]*)\) [^{\n]*\{\n(.*?)^\}', re.M | re.S)
ARRAY = re.compile(r'^(@qconst_val_\w+) = hidden constant \[(\d+) x i32\] \[(.*)\], align 4$', re.M)


def parse(ssa):
    constants = {}
    for name, length, items in ARRAY.findall(ssa):
        if int(length) <= 65536 and re.fullmatch(r'i32 -?\d+(?:, i32 -?\d+)*', items):
            values = tuple(typed(t) for t in items.split(', '))
            if len(values) == int(length):
                constants[name] = values
    functions = {}
    for bits, name, signature, body in FUNC.findall(ssa):
        args = [a.split()[-1] for a in signature.split(', ') if a]
        unary = re.fullmatch(r'i(8|16|32|64) noundef %arg_0', signature)
        if not unary and 'ptr ' not in signature:
            continue
        if not args or not all(a.startswith('%arg_') for a in args):
            continue
        blocks = {}
        try:
            for line in body.splitlines():
                line = line.partition(';')[0].strip()
                if not line:
                    continue
                if line.endswith(':'):
                    block = blocks[line[:-1]] = []
                    continue
                dest, _, op = line.rpartition(' = ')
                block.append((dest, decode(op)))
        except (ValueError, Unsupported):
            continue
        if blocks and 'entry_alloca' in blocks:
            functions[name] = Function(args, blocks, int(bits), int(unary[1]) if unary else 0,
                                       body.count('icmp ') + 5 * body.count('call fastcc '))
    return functions, constants


COMPARE = {'eq': operator.eq, 'ne': operator.ne, 'ult': operator.lt,
           'ule': operator.le, 'ugt': operator.gt, 'uge': operator.ge}
BINARY = {'add': operator.add, 'sub': operator.sub, 'mul': operator.mul,
          'udiv': operator.floordiv, 'and': operator.and_, 'or': operator.or_, 'xor': operator.xor}


class Trace:
    def __init__(self, functions, constants):
        self.functions = functions
        self.constants = constants

    def compare(self, pred, bits, a, b):
        if isinstance(b, Symbol):
            a, b = b, a
            pred = {'ult': 'ugt', 'ule': 'uge', 'ugt': 'ult', 'uge': 'ule'}.get(pred, pred)
        b = integer(b)
        if isinstance(a, Symbol):
            modulus = 1 << bits
            a = (self.lo + a.offset) % modulus
            # Stop at wrap, at equality, or immediately after equality.
            self.hi = min(self.hi, self.lo + modulus - a)
            if a <= b:
                self.hi = min(self.hi, self.lo + max(1, b - a))
        return int(COMPARE[pred](integer(a), b))

    def run(self, name, args, depth=0):
        require(depth <= 12)
        fn = self.functions[name]
        require(len(args) == len(fn.args))
        env = dict(zip(fn.args, args))

        def get(key):
            return env[key] if isinstance(key, str) else key

        label, prev = 'entry_alloca', None
        while True:
            block = fn.blocks[label]
            self.budget -= len(block)
            require(self.budget >= 0)
            # PHIs on back edges read the same incoming environment.
            pending = {}
            for dest, op in block:
                if op[0] != 'phi':
                    break
                pending[dest] = get(op[1][prev])
            env.update(pending)
            for dest, op in block:
                kind = op[0]
                if kind == 'phi':
                    continue
                if kind == 'jump':
                    prev, label = label, op[1]
                    break
                if kind == 'branch':
                    prev, label = label, op[2] if integer(get(op[1])) else op[3]
                    break
                if kind == 'return':
                    return integer(get(op[1]))
                if kind == 'cmp':
                    out = self.compare(op[1], op[2], get(op[3]), get(op[4]))
                elif kind == 'cast':
                    out = integer(get(op[1])) & op[2]
                elif kind == 'bin':
                    _, code, nuw, bits, left, right = op
                    a, b = get(left), integer(get(right))
                    if isinstance(a, Symbol):
                        require(not nuw and code in ('add', 'sub'))
                        out = Symbol(BINARY[code](a.offset, b))
                    else:
                        result = BINARY[code](integer(a), b)
                        require(not nuw or 0 <= result < (1 << bits))
                        out = result % (1 << bits)
                elif kind == 'call':
                    out = self.run(op[1], [get(t) for t in op[2]], depth + 1)
                elif kind == 'assume':
                    require(integer(get(op[1])) == 1)
                    continue
                elif kind == 'uadd':
                    result = integer(get(op[2])) + integer(get(op[3]))
                    out = (result % op[1], int(result >= op[1]))
                elif kind == 'extract':
                    pair = get(op[1])
                    require(isinstance(pair, tuple))
                    out = pair[op[2]]
                elif kind == 'gep':
                    base, index = get(op[1]), integer(get(op[2]))
                    require(isinstance(base, Address) and 0 <= index < 2**63)
                    out = Address(base.name, base.index + index)
                    require(out.index <= len(self.constants[out.name]))
                elif kind == 'load':
                    base = get(op[1])
                    require(isinstance(base, Address))
                    out = self.constants[base.name][base.index]
                else:
                    raise Unsupported
                env[dest] = out
            else:
                raise Unsupported

    def partition(self, name):
        limit = 1 << self.functions[name].input_bits
        self.lo, self.budget = 0, 3_000_000
        runs = []
        while self.lo < limit:
            self.hi = limit
            result = self.run(name, [Symbol()])
            require(self.hi > self.lo and 0 <= result <= 255)
            if not runs or runs[-1][1] != result:
                runs.append((self.lo, result))
            self.lo = self.hi
        return runs
