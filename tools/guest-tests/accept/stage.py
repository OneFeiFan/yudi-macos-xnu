#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Emit a private console setup job for the unchanged December 12 fixtures."""
from hashlib import sha256
import base64, io, tarfile
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
PAGE = '869685f73c72d0b125e321406ba958d67b159ae1977e1ffbb093adbcf9e4aff5'
MOVIE = '8416e1500fa907635c055f1ca02036eda9ce35995aa213d97f9fb582a2cf382f'
# Independent, signed arm64 validation helper, revision 688268e.
PLAYER = {
    'YudiPlayback.app/Contents/MacOS/yudi-video-playback': 'd3987e3fa0598463c8cd0f7d0f3c819d65cc4c9e8866e478232d62381684fa00',
    'YudiPlayback.app/Contents/Info.plist': '9f4a9b1c3545bad61468e964e0501bf8572ce3032ae9c4fe7ac999a74243946a',
    'YudiPlayback.app/Contents/_CodeSignature/CodeResources': '6686de10a28a2fe11b36cbb86dcbacc827cfc4ea116b4dabf1845e5aee629e9b',
}


def pack_player(folder):
    folder = Path(folder)
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf,mode='w:gz',format=tarfile.USTAR_FORMAT) as tar:
        for name, expected in PLAYER.items():
            data = (folder/name).read_bytes()
            if sha256(data).hexdigest()!=expected:
                raise ValueError('unpaired test player input '+name)
            item = tarfile.TarInfo(name)
            item.mode = 0o755 if '/MacOS/' in name else 0o644
            item.size = len(data)
            tar.addfile(item,io.BytesIO(data))
    return buf.getvalue()


def setup(run, assets, player_dir):
    if not re.fullmatch('[A-Za-z0-9][A-Za-z0-9_-]{0,47}', run):
        raise ValueError('bad run name')
    if not re.fullmatch('/private/var/tmp/[A-Za-z0-9][A-Za-z0-9_-]{0,80}', assets):
        raise ValueError('expected a pre-verified guest fixture directory')
    w = '/private/var/tmp/yudi-accept-' + run
    files = {n:(HERE/n).read_bytes() for n in ('session.sh','site.rb','windows.applescript')}
    files['stress.html'] = (HERE.parent/'safari/stress.html').read_bytes()
    if sha256(files['stress.html']).hexdigest() != PAGE:
        raise ValueError('unexpected stress page')
    files['assets'] = (assets+'\n').encode()
    checks = [f'{sha256(data).hexdigest()}  {name}' for name,data in files.items()]
    checks.append(f'{MOVIE}  {assets}/nasa-iss-earth-main10.mp4')
    checks.extend(f'{digest}  {name}' for name,digest in PLAYER.items())
    archive = pack_player(player_dir)
    files['app.b64'] = base64.encodebytes(archive)
    files['checks'] = ('\n'.join(checks)+'\n').encode()
    lines = ['set -eu','umask 022',f'mkdir -m 755 {w}',f'cd {w}']
    for name, value in files.items():
        body = value.decode()
        if not body.endswith('\n') or 'YUDI_ASSET_END' in body:
            raise ValueError(name)
        lines.append(f"cat > {name} <<'YUDI_ASSET_END'\n{body}YUDI_ASSET_END")
    lines += ['/usr/bin/base64 -D < app.b64 > app.tgz',
              f"echo '{sha256(archive).hexdigest()}  app.tgz' | /usr/bin/shasum -a 256 -c",
              '/usr/bin/tar -xzf app.tgz', 'sh ./session.sh prepare', '']
    program = '\n'.join(lines)
    if len(program.encode()) > 65536:
        raise ValueError('job too large for REC')
    return program


if __name__ == '__main__':
    sys.stdout.buffer.write(setup(*sys.argv[1:]).encode())
