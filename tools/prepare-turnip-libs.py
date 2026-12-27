#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pin Turnip's WSI dependencies for B13 when the runner has older libraries."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

# Ubuntu arm64 resolute/main. SHA-256 of Packages.xz as recorded in the
# signed InRelease: 537715817d9ed77cc919f5123edb91a48d9ae97abf05588a8f18208cc7227e08.
PACKAGES = {
    'libwayland-client.so.0': ('w/wayland/libwayland-client0_1.24.0-2_arm64.deb',
                               '8459ccec5bdd6aa15dd1e75ea450d97e514f8448e529c4fd08cc036f23f4235a'),
    'libxcb-dri3.so.0': ('libx/libxcb/libxcb-dri3-0_1.17.0-2ubuntu1_arm64.deb',
                         'a3f538fb0f99824a36ce248d91d87bba985006cc19554c44eee214482c588368'),
    'libxcb-present.so.0': ('libx/libxcb/libxcb-present0_1.17.0-2ubuntu1_arm64.deb',
                            '511b6c9afab2790d10f808c1bd1a24c81cedeb6600ed1ad517a17c8e9a5ef23b'),
}
BASE = 'https://ports.ubuntu.com/ubuntu-ports/pool/main/'


def install(runtime, cache, fetch):
    records = {}
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        for name, (source, sha) in PACKAGES.items():
            deb = cache/Path(source).name
            if fetch and not deb.exists():
                cache.mkdir(parents=True, exist_ok=True)
                part = work/'package.deb'
                subprocess.run(['curl', '--fail', '--silent', '--show-error', '--location',
                                '--proto', '=https', '--retry', '3', '--max-time', '90',
                                BASE+source, '-o', part], check=True)
                if hashlib.sha256(part.read_bytes()).hexdigest() != sha:
                    raise ValueError('Wrong download: '+source)
                shutil.move(part, deb)
            if hashlib.sha256(deb.read_bytes()).hexdigest() != sha:
                raise ValueError('Wrong dependency: '+source)
            stage = work/name
            subprocess.run(['dpkg-deb', '-x', deb, stage], check=True)
            lib = (stage/'usr/lib/aarch64-linux-gnu'/name).resolve(strict=True)
            if not lib.is_relative_to(stage):
                raise ValueError('Unexpected library path')
            target = runtime/'lib'/name
            if not target.is_file() or target.is_symlink():
                raise ValueError('Expected existing WSI dependency: '+name)
            shutil.copyfile(lib, target)
            target.chmod(0o644)
            license_dir = runtime/'share/licenses'/name
            license_dir.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(stage/'usr/share/doc'/deb.name.split('_')[0]/'copyright', license_dir/'copyright')
            records[name] = dict(url=BASE+source, package_sha256=sha,
                                 sha256=hashlib.sha256(target.read_bytes()).hexdigest())
    (runtime/'share/turnip-libs.json').write_text(json.dumps(records, indent=2)+'\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('runtime', type=Path)
    parser.add_argument('cache', type=Path)
    parser.add_argument('--fetch', action='store_true', help='Fetch missing pinned Ubuntu packages')
    args = parser.parse_args()
    install(args.runtime, args.cache, args.fetch)
