#!/usr/bin/env python3
"""Reuse an unpacked stock KC or fetch just the original vma2 KC using the CI recipe."""
import argparse
import hashlib
import json
import os
import platform
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
from urllib.request import urlopen

REV = '524d27bf57ae92375aa39e3a81e11727c08973ff'
PROFILE = 'configs/macos-27.2-26B123.json'
FILES = {
    PROFILE: '9d2e1ae78d76132888526d75c4e28785469bdada0fe18156dc8df93697e3e1fa',
    'scripts/macos-inputs.py': 'cad375c33e8c11e9dbf82c12aa468220991ee09f21ed5f1073c3d47382e51134',
    'scripts/macos-fetch-member.py': '74c4bf7aebd5723303b2e2da33e50b2cb0f9e9d87713a43bc1aad8da2c618f24',
}
ARCHIVE = 'https://github.com/blacktop/ipsw/releases/download/v3.1.749/ipsw_3.1.749_linux_x86_64.tar.gz'
TOOL_SHA = '5d70450175f5484c84f10b917e13319045db4bdcb137c2618322f7f0712e4d2f'
STOCK_SHA = '01332067965f721b7e6984348510b717ff346d253d7639212dcd9f6c6161afaf'


def verify(path, expected):
    h = hashlib.sha256()
    with path.open('rb') as source:
        for block in iter(lambda: source.read(1024 * 1024), b''):
            h.update(block)
    if h.hexdigest() != expected:
        raise ValueError(f'Unexpected SHA-256 for {path.name}')


def get(url, target, expected, limit):
    target.parent.mkdir(parents=True, exist_ok=True)
    with urlopen(url, timeout=90) as response, target.open('xb') as out:
        if not response.geturl().startswith('https://'):
            raise ValueError('Expected an HTTPS download')
        for chunk in iter(lambda: response.read(1024 * 1024), b''):
            if out.tell() + len(chunk) > limit:
                raise ValueError('Unexpected download size')
            out.write(chunk)
    verify(target, expected)


def fetch(directory):
    for name, expected in FILES.items():
        get(f'https://raw.githubusercontent.com/Droid-VM/macOS-DroidVM/{REV}/{name}',
            directory/name, expected, 1024 * 1024)
    archive = directory/'ipsw.tar.gz'
    get(ARCHIVE, archive, TOOL_SHA, 256 * 1024 * 1024)
    exe = directory/'ipsw'
    with tarfile.open(archive, 'r:gz') as tar:
        matches = [f for f in tar if f.name in ('ipsw', './ipsw') and f.isfile()]
        if len(matches) != 1:
            raise ValueError('Missing regular ipsw executable')
        with tar.extractfile(matches[0]) as src, exe.open('xb') as out:
            shutil.copyfileobj(src, out)
    exe.chmod(0o700)
    # These two programs reject servers that ignore byte ranges.
    subprocess.run([sys.executable, '-I', 'scripts/macos-inputs.py', '--profile', PROFILE,
                    '--output', 'out/kc/metadata'], cwd=directory, check=True)
    subprocess.run([sys.executable, '-I', 'scripts/macos-fetch-member.py', 'KernelCache',
                    '--profile', PROFILE, '--inventory', 'out/kc/metadata/identities.json',
                    '--identity', 'vma2macosap', '--output-dir', 'out/kc'], cwd=directory, check=True)
    result = directory/'original.bin'
    subprocess.run([exe, 'img4', 'im4p', 'extract', '-o', result,
                    'out/kc/kernelcache.release.vma2'], cwd=directory, check=True)
    verify(result, STOCK_SHA)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path, help='stock binary outside the kit')
    parser.add_argument('--fetch', action='store_true', help='allow range download if the file is missing')
    args = parser.parse_args()
    here = Path(__file__).resolve().parent
    meta = here/'kernel.json'
    path = args.path.absolute()
    if meta.exists() and json.loads(meta.read_text())['stock_sha256'] != STOCK_SHA:
        parser.error('This stock input recipe does not match kernel.json')
    if path.exists():
        verify(path, STOCK_SHA)
        print('Matching stock KC already available. No network requests.')
        return
    if not args.fetch:
        parser.error('Stock KC is missing. Use --fetch to request this member only.')
    if path.is_symlink() or (meta.exists() and path.resolve().is_relative_to(here.parent)):
        parser.error('Use a new destination outside the kit')
    if sys.platform != 'linux' or platform.machine() != 'x86_64':
        parser.error('Fetching needs Linux x86_64 or WSL2 x86_64')
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        stock = fetch(Path(tmp))
        stock.chmod(0o600)
        os.link(stock, path)
    print('Original KC extracted and verified.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, tarfile.TarError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))
