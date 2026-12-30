#!/usr/bin/env python3
"""Read-only verification of the locked toolchain input used by memory/trace-kit.py."""
import hashlib
import json
from pathlib import Path


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def verify(directory):
    seen = set()
    for line in (directory / 'SHA256SUMS').read_text().splitlines():
        digest, sep, name = line.partition('  ')
        rel = Path(name)
        if not sep or rel.is_absolute() or '..' in rel.parts or rel in seen:
            raise ValueError(f'Invalid checksum entry: {name}')
        file = directory / rel
        if (not file.is_file() or file.resolve() != file or
                sha(file) != digest):
            raise ValueError(f'Invalid file or checksum: {name}')
        seen.add(rel)
    actual = {p.relative_to(directory) for p in directory.rglob('*')
              if p.is_file() and p != directory / 'SHA256SUMS'}
    if any(p.is_symlink() for p in directory.rglob('*')):
        raise ValueError('Unexpected symlink in the kit')
    if not seen or seen != actual:
        raise ValueError('Unexpected or missing files. Extract into an empty directory.')
    # Recomputing SHA256SUMS over a partially refreshed installer can hide
    # a stale first-fetch receipt. Compare the inputs shipped in both sets.
    if (directory / 'rec-onboard').exists():
        receipt = directory / 'rec-onboard/onboard.json'
        if not receipt.is_file():
            raise ValueError('Missing first-fetch input receipt')
        data = json.loads(receipt.read_bytes())
        inputs = data.get('inputs') if isinstance(data, dict) else None
        if not isinstance(inputs, dict):
            raise ValueError('Invalid first-fetch input receipt')
        panel = directory / 'rec/tools/boot-menu'
        sources = {'rec-files.py': panel / 'rec-files.py',
                   'rec-files.h': directory / 'rec/tools/installer/network/rec-files.h',
                   'LICENSE': directory / 'rec/LICENSE',
                   'RUN.sha256': directory / 'rec-radio/station/RUN.sha256',
                   'sources/Yudi-Exchange.zip': directory / 'rec-files/Yudi-Exchange.zip'}
        for name in ('onboard/kit.py', 'flow.h', 'owner.h', 'Exchange.command', 'choose.pl', 'README.md'):
            sources[name] = panel / 'files' / name
        for name, path in sources.items():
            if not path.is_file() or sha(path) != inputs.get(name):
                raise ValueError(f'Inconsistent first-fetch input {name}. Rebuild the complete installer.')
    return (directory / 'SOURCE-REVISION').read_text().strip()
