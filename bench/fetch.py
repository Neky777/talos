"""Fetch only public benchmark fixtures, verifying every file before use."""
import hashlib
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BLOOD = 'f3fc22cb0beab5bef698feaf274a7d472deb61af'
CLDR = '4d06be52b51bb2f75688d0abe55c52a66afed790'


def fixtures(download=False):
    for line in (ROOT / 'bench/fixtures.sha256').read_text().splitlines():
        digest, relative = line.split()
        path = ROOT / '.work' / relative
        if download and not path.exists():
            if relative.startswith('bwc/'):
                source = f'anomalyco/blood/{BLOOD}/apps/{relative}'
            else:
                locale = path.stem
                source = (f'unicode-org/cldr-json/{CLDR}/cldr-json/'
                          f'cldr-localenames-full/main/{locale}/languages.json')
            print(f'Fetching {relative}', flush=True)
            data = subprocess.check_output(['curl', '-fsSL', '--max-time', '45', '--retry', '2',
                                            'https://raw.githubusercontent.com/' + source])
            if hashlib.sha256(data).hexdigest() != digest:
                raise SystemExit(f'Unexpected download for {relative}')
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(data)
        if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != digest:
            raise SystemExit(f'Missing or modified {relative}. See bench/fetch.py.')


if __name__ == '__main__':
    fixtures(download=True)
    print('Verified public benchmark inputs.')
