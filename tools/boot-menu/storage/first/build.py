#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Append a foreground watcher to the pinned desktop ZIP, in memory only."""
import argparse
from hashlib import sha256
import io
import json
from pathlib import Path
import runpy
import stat
from tempfile import TemporaryDirectory
import zipfile

HERE = Path(__file__).resolve().parent
MENU = HERE.parents[1]
ROOT = MENU.parents[1]
LOCK = MENU/'files/onboard/desktop.lock.json'
ARCHIVE = 'Yudi-Exchange.preview.zip'
PREFIX = 'Yudi-Exchange/'
DESKTOP = 'YudiWiFiConfirm.app/Contents/'
ORIGINAL = ('Exchange.command', 'choose.pl', 'README.md', 'LICENSE',
            DESKTOP+'Info.plist', DESKTOP+'MacOS/YudiWiFiConfirm')
BASE = 'e979e982187bf4ebb7dc768ee3de40f729b17b286ba503b5ff6e6134fc050621'
WATCH = '2c3b545442788f443da0f7f84601550d26640e12126f54f54895b73a4b32f845'
LIMIT = 1048576


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(data):
    return sha256(data).hexdigest()


def read_base(src):
    st = src.lstat()
    require(stat.S_ISREG(st.st_mode) and 0 < st.st_size <= LIMIT, 'expected one regular public ZIP')
    data = src.read_bytes()
    lock = json.loads(LOCK.read_bytes())
    require(lock['schema'] == 'finder-desktop-v1' and digest(data) == lock['archive'] == BASE,
            'expected the original Finder + Wi-Fi companion package')
    return data


def members(data, names):
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        require(z.namelist() == [PREFIX+n for n in names] and not z.comment, 'unexpected ZIP layout')
        hashes = {}
        for name in names:
            entry = z.getinfo(PREFIX+name)
            mode = 0o755 if name in ('Exchange.command', DESKTOP+'MacOS/YudiWiFiConfirm',
                                     'Yudi-Watch.command') else 0o644
            require(entry.create_system == 3 and entry.external_attr >> 16 == stat.S_IFREG | mode
                    and entry.compress_type == zipfile.ZIP_STORED and 0 < entry.file_size <= LIMIT,
                    'unexpected ZIP member type or permissions')
            hashes[name] = digest(z.read(entry))
    return hashes


def build(src, dest):
    require(not dest.is_symlink(), 'refuse symlink')
    dest = dest.resolve()
    require(ROOT/'out' in dest.parents and not dest.exists(), 'use a fresh directory under out/')
    original = read_base(src)
    before = members(original, ORIGINAL)
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        # Source projection only. No cross-link, installation or guest access.
        tree = Path(tmp)/'inputs'
        host = MENU/'storage/host/stage.py'
        projected = runpy.run_path(str(host))['project'](tree)
        additions = {'Yudi-Watch.command': (tree/'Yudi-Watch.command').read_bytes(),
                     'WATCH.md': (HERE/'WATCH.md').read_bytes()}
        require(digest(additions['Yudi-Watch.command']) == WATCH, 'review the updated watcher first')
        image = io.BytesIO(original)
        with zipfile.ZipFile(image, 'a', allowZip64=False) as z:
            for name, data in additions.items():
                info = zipfile.ZipInfo(PREFIX+name)
                info.create_system = 3
                info.external_attr = (stat.S_IFREG | (0o755 if name.endswith('.command') else 0o644)) << 16
                z.writestr(info, data, compress_type=zipfile.ZIP_STORED)
        preview = image.getvalue()
    require(len(preview) <= LIMIT, 'first-fetch size limit')
    after = members(preview, (*ORIGINAL, *additions))
    require(all(after[k] == v for k, v in before.items()), 'original member changed')
    sources = {**projected['inputs'],
               **{str(p.relative_to(ROOT)):digest(p.read_bytes()) for p in
                  (HERE/'build.py', HERE/'WATCH.md', LOCK)}}
    for name in ('host.h', 'guest.h', 'wire.h'):
        sources[str((MENU/'power-wake'/name).relative_to(ROOT))] = projected['base'][name]
    receipt = dict(schema='storage-first-preview-v1', deployable=False, original=BASE,
                   preview=digest(preview), bytes=len(preview), inputs=sources, members=after)
    dest.mkdir(mode=0o700)
    with (dest/ARCHIVE).open('xb') as out:
        out.write(preview)
    with (dest/'preview.json').open('x') as out:
        print(json.dumps(receipt, indent=2, sort_keys=True), file=out)
    return receipt


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('desktop_zip', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    record = build(args.desktop_zip, args.output)
    print(ARCHIVE, record['bytes'], record['preview'])
