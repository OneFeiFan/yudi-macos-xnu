#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Generate a stopped-only, exact A-slot transition. No ADB or partition access."""
from hashlib import sha256
from pathlib import Path
import runpy
import subprocess

HERE = Path(__file__).resolve().parent
POLICY = runpy.run_path(str(HERE/'menu.py'))
DAY = POLICY['DAY']
RAM = DAY['RAM']
NOW, NEXT = RAM['LAUNCHER'], RAM['HOME']
OLD, NEW = DAY['REC'], POLICY['IMAGE']
BEFORE = '843ae731da96b7fc8b8d5b64a50229a9f38294dd826df775b4c83537a4e6ae04'
TEMPLATE = '2fc0a18def222d41b66f7f613e7fed567b08f05a26a11aa3b7e94c52a73a09c5'
require = POLICY['require']


def script():
    path = HERE.parent/'recovery-a.sh'
    require(POLICY['digest'](path)==TEMPLATE,'review previous maintenance first')
    body = path.read_text()
    # Edit exact fields. Do not cascade changes through previous/next names.
    fields = dict(old=OLD,new=NEW,before=NOW,after=NEXT,previous=BEFORE,
                  base='/data/local/tmp/.yudi-home-'+NEXT[:8])
    for name, value in fields.items():
        line, = (l for l in body.splitlines() if l.startswith(name+'='))
        body = DAY['edit'](body,line,name+'='+value)
    body = body.replace('install-e7f4e3b6','install-'+NEXT[:8])
    body = body.replace('restore-5ac36f4c','restore-'+OLD[:8])
    body = DAY['edit'](body,'kit-'+NOW[:16]+'/start.sh', 'kit-'+NEXT[:16]+'/start.sh')
    body = DAY['edit'](body,'kit-'+DAY['SAFE']['CURRENT'][:16]+'/start.sh','kit-'+NOW[:16]+'/start.sh')
    body = body.replace('restore b547 selection','restore e7 selection')
    body = DAY['edit'](body, 'active="$owner/active.conf"', '''active="$owner/active.conf"
# Do not carry the known failed previous selection into a new backup.
prior="$owner/selection-kit-e7f4e3b6711cd2d8"
test ! -L "$prior" && test ! -e "$prior" || fail 'isolate previous history first'
test -f "$active" && test ! -L "$active" &&
    test "$(stat -c %u:%g:%a:%h "$active")" = 0:0:600:1 || fail selection''')
    body = DAY['edit'](body, '    regular recovery.img 104857600 "$new"',
                       '''    regular recovery.img 104857600 "$new"
    olddir="$owner/releases/kit-''' + NOW[:16] + '''"
    newdir="$owner/releases/kit-''' + NEXT[:16] + '''"
    for dir in "$olddir" "$newdir"; do
        test "$(readlink -f "$dir")" = "$dir" &&
            test "$(stat -c %u:%g:%a "$dir")" = 0:0:700 || fail release
        test ! -L "$dir/start.sh" && test -f "$dir/start.sh" || fail launcher
        sh "$dir/start.sh" --check || fail preflight
    done
    for f in WORK-DISK GRAPHICS MACOS-BUILD guest/yudi-payload.img firmware/trustcache.bin; do
        cmp -s "$olddir/$f" "$newdir/$f" || fail "mismatched $f"
    done''')
    return body.encode()


def write(dest):
    # The transfer archive includes the disk identity. Never export service
    # directories from private builds, even when their shell parts are public.
    prepared = dest/'prepared'
    archive, = prepared.glob('kit-*.tar.gz')
    require(RAM['verify'](archive,launcher=NEXT)==NEXT, 'not the reviewed runtime')
    require(POLICY['digest'](dest/'image/recovery.img')==NEW and
            POLICY['digest'](prepared/'select-kit.sh')==POLICY['SELECTOR'],'unpaired image')
    root = dest/'service'
    root.mkdir(mode=0o700)
    contents = {'recovery-a.sh':script(), 'ram.sh':RAM['generate'](launcher=NEXT).encode(),
                'history.sh':(HERE.parent/'rescue/protect.sh').read_bytes()}
    for name,data in contents.items():
        subprocess.run(['sh','-n'],input=data,check=True)
        (root/name).write_bytes(data)
    sums = {n:sha256(data).hexdigest() for n,data in contents.items()}
    (root/'SHA256SUMS').write_text(''.join(f'{v}  {k}\n' for k,v in sorted(sums.items())))
    return sums
