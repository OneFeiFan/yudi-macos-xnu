"""Assemble the precompiled guest kernel with a matching local stock KC."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


def sha(path):
    checksum = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            checksum.update(block)
    return checksum.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('stock', type=Path, help='original uncompressed 26B123 vma2 kernel collection')
    parser.add_argument('output', type=Path, help='new file, never overwritten')
    args = parser.parse_args()
    root = Path(__file__).resolve().parent
    meta = json.loads((root / 'kernel.json').read_text())
    if args.output.exists():
        parser.error('destination already exists')
    if sha(args.stock) != meta['stock_sha256']:
        parser.error('stock KC does not match this build')
    with tempfile.TemporaryDirectory() as temp:
        result = Path(temp) / 'verified.bin'
        subprocess.run([sys.executable, '-B', 'scripts/kc-build.py', args.stock.resolve(),
                        'kernel-k27.macho', result, '--keep', *meta['keep'], '--native',
                        *['drivers/' + x + '.json' for x in meta['drivers']]], cwd=root, check=True)
        profile = meta.get('memory_profile', 'contiguous')
        if profile not in ('contiguous', 'fki-extents-v1', 'fki-loans-v1'):
            raise ValueError('Unknown FKI memory profile')
        options = ['--fki-extents'] if profile != 'contiguous' else []
        if profile == 'fki-loans-v1':
            options.append('--fki-loans')
        subprocess.run([sys.executable, '-B', 'scripts/verify-hosted-kc.py', result, *options],
                       cwd=root, check=True)
        if sha(result) != meta['result_sha256']:
            raise SystemExit('Final collection differs from the Actions build')
        with result.open('rb') as source, args.output.open('xb') as output:
            shutil.copyfileobj(source, output)


if __name__ == '__main__':
    main()
