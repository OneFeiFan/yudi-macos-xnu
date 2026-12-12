"""Download an Android boot release from the yudi kernel project, never build or flash it."""
import hashlib
import json
from pathlib import Path
import re
import tempfile
import shutil
import subprocess
from urllib.error import URLError
from urllib.request import Request, urlopen

PROJECT = 'OneFeiFan/gki-kernel-5.10-xiaomi-pad6max'
API = f'https://api.github.com/repos/{PROJECT}/releases'
RELEASES = f'https://github.com/{PROJECT}/releases'
OLD = 'yudi-fki-5.10.272-pre.1'
OLD_SHA = '642ea3099c11e048832b8c69c5e23ecf9fec911210e1dc9fa1db5c7cbd32eedf'


def read(url, limit, output=None):
    with urlopen(Request(url, headers={'User-Agent': 'yudi-install-kit'}), timeout=45) as response:
        if not response.geturl().startswith('https://'):
            raise ValueError('Expected HTTPS')
        if output is None:
            data = response.read(limit + 1)
            if len(data) > limit:
                raise ValueError('Unexpected metadata size')
            return data
        with output.open('xb') as f:
            for block in iter(lambda: response.read(1 << 20), b''):
                if f.tell() + len(block) > limit:
                    raise ValueError('Unexpected boot image size')
                f.write(block)


def releases(tag):
    url = API + ('/tags/' + tag if tag else '?per_page=30')
    try:
        data = read(url, 8 << 20)
    except URLError:
        if not shutil.which('gh'):
            raise
        data = subprocess.run(['gh', 'api', '--hostname', 'github.com', url.removeprefix('https://api.github.com/')],
                              check=True, stdout=subprocess.PIPE).stdout
    return [json.loads(data)] if tag else json.loads(data)


def choose(items, tag):
    for item in items:
        version = item['tag_name']
        if item.get('draft') or (tag and tag != version) or version == OLD:
            continue
        if not re.fullmatch(r'yudi-fki-5\.10\.272(?:-[A-Za-z0-9._-]+)?', version):
            continue
        names = {a['name']: a for a in item['assets']}
        images = [n for n in names if re.fullmatch(r'yudi-[a-zA-Z0-9._-]+-boot\.img|boot\.img', n)]
        if len(images) != 1 or 'SHA256SUMS' not in names:
            raise ValueError(f'{version}: expected one yudi boot image and SHA256SUMS')
        return version, names[images[0]]
    raise ValueError(f'No eligible kernel release. pre.1 lacks fki_file_sync. Check {RELEASES}')


def download(state, tag=None):
    if tag and not re.fullmatch(r'yudi-fki-5\.10\.272(?:-[A-Za-z0-9._-]+)?', tag):
        raise ValueError('Invalid yudi FKI release tag')
    if tag == OLD:
        raise ValueError('pre.1 lacks fki_file_sync')
    items = releases(tag)
    version, asset = choose(items, tag)
    name = asset['name']
    url = f'{RELEASES}/download/{version}/'
    rows = read(url + 'SHA256SUMS', 1 << 20).decode().splitlines()
    hits = [m[1].lower() for line in rows
            if (m := re.fullmatch(r'([0-9a-fA-F]{64}) [ *](?:\./)?' + re.escape(name), line))]
    if len(hits) != 1 or hits[0] == OLD_SHA or asset.get('digest') not in (None, 'sha256:' + hits[0]):
        raise ValueError('Missing, outdated or inconsistent boot digest')
    directory = Path(state)/'android-releases'/version
    directory.mkdir(parents=True, exist_ok=True)
    out = directory/name
    with tempfile.TemporaryDirectory(dir=directory) as scratch:
        candidate = out if out.exists() else Path(scratch)/name
        if candidate != out:
            read(url + name, 512 << 20, candidate)
        if candidate.stat().st_size != asset['size'] or candidate.stat().st_size > 512 << 20:
            raise ValueError('Wrong release file size')
        h = hashlib.sha256()
        with candidate.open('rb') as f:
            if f.read(8) != b'ANDROID!':
                raise ValueError('Expected Android boot.img')
            f.seek(0)
            for block in iter(lambda: f.read(1 << 20), b''):
                h.update(block)
        if h.hexdigest() != hits[0]:
            raise ValueError('Android boot SHA-256 mismatch')
        if candidate != out:
            candidate.rename(out)
    print(f'Checked release file {out} ({hits[0]}). Confirm board, firmware and ABI with the kernel project. No flash.')
    return out
