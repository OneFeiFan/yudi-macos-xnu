#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Pack an optional offline Finder utility. No app or private machine data."""
from pathlib import Path
import argparse
import io
import stat
import zipfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def build():
    sources = {name: HERE/name for name in ('Start.command', 'FirstUse.applescript', 'user-language.sh')}
    sources['README.md'] = ROOT/'docs/REC-LOCALE.md'
    sources['GPL-3.0.txt'] = ROOT/'source/yudi-integration/LICENSES/GPL-3.0.txt'
    data = io.BytesIO()
    with zipfile.ZipFile(data, 'w') as bundle:
        for name, path in sources.items():
            if not path.is_file() or path.resolve() != path:
                raise ValueError('Expected regular source: ' + name)
            entry = zipfile.ZipInfo('Yudi-Start/' + name)
            entry.create_system = 3
            entry.external_attr = (stat.S_IFREG | (0o755 if name == 'Start.command' else 0o644)) << 16
            bundle.writestr(entry, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)
    return data.getvalue()


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('output', type=Path)
    contents = build()
    with cli.parse_args().output.open('xb') as f:
        f.write(contents)
