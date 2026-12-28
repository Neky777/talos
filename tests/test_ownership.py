"""Ownership-sensitive moves and shared-buffer detach in generated code."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from compiler.driver import blood_path

ROOT = Path(__file__).resolve().parents[1]

PROGRAM = '''namespace ownership

struct Row {
    cells: Vec<u32>
    written: u64 = 0
}

@inline(never)
fn Row.relocate(mut row: Row, move spare: Vec<u32>) -> Vec<u32> {
    let prefix = move spare
    prefix.clear()
    for x in 0..row.written { prefix.push(row.cells[x]) }
    if row.written == 1 { prefix.push(32) }
    let full = move row.cells
    row.cells = move prefix
    move full
}

@inline(never)
fn Row.shift(mut row: Row, lo: u64, hi: u64, d: u64) -> u64 {
    let i = hi
    while i > lo + d {
        i -= 1
        row.cells[i] = row.cells[i - d]
    }
    i
}

@inline(never)
fn Row.write(mut row: Row, x: u64, data: [u8], n: u64, tag: u32) -> u64 {
    let cells = row.cells.view_of_mut()
    let i = 0
    while i < n {
        let b = data[i]
        if b < 32 || b > 126 { break }
        cells[x + i] = tag | b.to_u32()
        i += 1
    }
    i
}

pub fn main() -> u8 {
    let cells = Vec.with_capacity<u32>(64)
    for i in 0..64 { cells.push(i.to_u32()) }
    let rows = Vec.new<Row>()
    rows.push(Row { cells: move cells, written: 64 })
    rows.push(rows[0].clone())
    let old = rows[0].relocate(Vec.with_capacity<u32>(64))
    if old.len() != 64 || old[0] != 0 || old[63] != 63 { return 1 }
    if rows[0].cells.len() < 64 || rows[1].cells[0] != 0 { return 2 }

    if rows[1].shift(1, 64, 1) != 2 { return 3 }
    if rows[1].cells[2] != 1 || rows[1].cells[63] != 62 { return 4 }
    if old[0] != 0 || old[2] != 2 || old[63] != 63 { return 5 }

    let text = Vec.filled<u8>(64, 46u8)
    if rows[1].write(0, text.view_of(), 64, 500u32) != 64 { return 6 }
    if rows[1].cells[0] != 510 || rows[1].cells[63] != 510 { return 7 }
    if old[0] != 0 || old[2] != 2 || old[63] != 63 { return 8 }
    if rows[0].cells[0] != 0 || rows[0].cells[63] != 63 { return 9 }

    let old_cells = std.mem.replace(mut rows[0].cells, Vec.new<u32>())
    if old_cells.len() != 64 || old_cells[0] != 0 { return 10 }
    if old[63] != 63 { return 11 }
    0u8
}
'''


class OwnershipTests(unittest.TestCase):
    def test_moved_rows_and_cow_detach_match_blood(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            src = root / 'src'
            src.mkdir()
            (src / 'main.blood').write_text(PROGRAM)
            (src / 'package.blood').write_text(
                'Package { name: "ownership", entry: "ownership.main" }\n')
            blood = blood_path()
            if '/' in blood:
                blood = str(Path(blood).resolve())
            stock = root / 'stock'
            subprocess.run([blood, 'build', '--release', '-o', stock], cwd=src, check=True)
            subprocess.run([stock], cwd=src, check=True, timeout=15)

            candidate = root / 'candidate'
            log = subprocess.check_output(
                [ROOT / 'talos', 'build', src, '-o', candidate], text=True)
            for expected in ('copy i32', 'rshift i32', 'text    4 lanes'):
                self.assertIn(expected, log)
            for name in ('Row.relocate', 'Row.shift', 'Row.write'):
                self.assertIn('ownership_ownership.' + name, log)
            subprocess.run([candidate], cwd=src, check=True, timeout=15)
