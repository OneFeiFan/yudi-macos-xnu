#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pair a private copy of the session-safe installer with the pen and file changes."""
from hashlib import sha256
import json
import difflib
from pathlib import Path
import re
import runpy

LAUNCH = 'system/bin/yudi-recovery.sh'
ARCHIVE = 'system/bin/yudi-files/Yudi-Exchange.zip'
NATIVE = 'system/bin/yudi-native-display'
ZIP = '789ef796ead9bf907c0a703c8bc2b89692ecf8520f0ec13e694289d2e5f0b55b'
PEN = '7e3a5d7ce8ac8176cdcc22a3b00ec065488b4ddd25dde1a45e3caabf92afbd7b'
SELECT = 'fc751b2e6d694a247401f2e15ead24c8203bf6d368f628139669dc316457ed6f'
OLD_MENU = '0fb026836f963062262b0cec01806bd08cd193afd87927bf5ab7dda78fea750d'
OLD_API = '56d484ca3a4b3feb2d15aa82114ef4f64d3e2624372984714b18051ceb7303c6'
OLD_BASE = 'f99ac968ec3e93c2d86625f34be72cae052253a5b323434bc42331d65ed35f16'
# Selection uses 16 hex characters in the directory name, not only the full hash.
RESERVED = ('b87b688de2e2685d', 'b547db4849179a97', '710b9aac16e6eaa8', '1b570cd7e1852319')


def require(ok, message):
    if not ok:
        raise ValueError('joint selection: '+message)


def read(path, expected=None):
    require(path.is_file() and path.absolute() == path.resolve(), 'missing or linked '+path.name)
    data = path.read_bytes()
    require(expected is None or sha256(data).hexdigest() == expected, 'unexpected '+path.name)
    return data


def encode(obj):
    return (json.dumps(obj, indent=2, sort_keys=True)+'\n').encode()


def once(data, old, new):
    require(data.count(old.encode()) == 1, 'missing or ambiguous input')
    return data.replace(old.encode(), new.encode())


def verify_launcher(prepared: Path, *, home=False) -> str:
    """Extra collision check alongside rec-local.check_pair, which verifies archive contents."""
    match = re.fullmatch(rb'revision=kit-([0-9a-f]{16})\nlauncher_sha256=([0-9a-f]{64})\n',
                         read(prepared/'candidate.conf'))
    require(match and match[1] == match[2][:16], 'invalid candidate selection')
    require(match[1].decode() not in RESERVED, 'reserved runtime directory')
    expected = SELECT
    if home:
        policy = runpy.run_path(str(Path(__file__).parent/'home/menu.py'))
        expected = policy['SELECTOR']
        reject = (*policy['DAY']['REJECT'],policy['DAY']['RAM']['LAUNCHER'])
        require(all(match[1].decode()!=v[:16] for v in reject), 'existing home runtime directory')
    read(prepared/'select-kit.sh', expected)
    return match[2].decode()


def verify_menu(home, policy):
    require(type(home) is bytes and sha256(home).hexdigest()==policy['RECOVERY'],
            'unrecognized linked recovery')
    return policy['RECOVERY']


def apply(kit: Path, projection: Path, *, home=None) -> dict[str, bytes]:
    """Call after replacing both ZIPs, before regenerating SHA256SUMS and REC."""
    wifi = kit/'rec/tools/boot-menu/wifi'
    menu = wifi/'queue/init/menu.lock.json'
    api = wifi/'switch/menu/release.py'
    index, script = projection/'switch.json', projection/LAUNCH
    session = json.loads(read(menu, OLD_MENU))
    base = json.loads(read(api.with_name('release.lock.json'), OLD_BASE))
    src = read(api, OLD_API)
    record = json.loads(read(index, session['projection']))
    original = read(script, session['launcher'])
    read(kit/'select-kit.sh', SELECT)
    read(kit/'rec/tools/installer/select-kit.sh', SELECT)
    archive, panel = ZIP, PEN
    updates = {}
    if home is not None:
        policy = runpy.run_path(str(Path(__file__).parent/'home/menu.py'))
        hdr, selector = policy['controls']()
        archive, panel = policy['DAY']['ASSISTANT'], policy['PEN']
        require(session['selector']==SELECT and session['recovery']==policy['BEFORE'],
                'wrong original controls')
        session['recovery'] = verify_menu(home, policy)
        session['selector'] = policy['SELECTOR']
        name = policy['UI']['H']
        old_header = read(projection/name, record['files'][name])
        require(old_header==policy['DAY']['home_header']().encode(), 'unpaired file picker')
        delta = ''.join(difflib.unified_diff(old_header.decode().splitlines(True),
                        hdr.decode().splitlines(True), 'a/'+name, 'b/'+name)).encode()
        updates[projection/name] = hdr
        updates[projection/'menu.patch'] = read(projection/'menu.patch', record['files']['menu.patch'])+delta
        for path in (kit/'select-kit.sh', kit/'rec/tools/installer/select-kit.sh'):
            updates[path] = selector
    read(kit/'rec-files/Yudi-Exchange.zip', archive)
    for name, value in record['files'].items():
        read(projection/name, archive if name == ARCHIVE else value)
    if home is not None:
        for name in (policy['UI']['H'], 'menu.patch'):
            record['files'][name] = sha256(updates[projection/name]).hexdigest()

    old = '    switch_require "$bin/yudi-files/Yudi-Exchange.zip" '
    launcher = once(original, old+base['archive'], old+archive+'\n    switch_require "$native" '+panel)
    record['checks']['ZIP'] = record['files'][ARCHIVE] = session['archive'] = archive
    record['files'][LAUNCH] = session['launcher'] = sha256(launcher).hexdigest()
    session['projection'] = sha256(encode(record)).hexdigest()
    session['input'] = panel
    src = once(src, OLD_MENU, sha256(encode(session)).hexdigest())
    # Keep the historical wake profile paired to its own display and archive.
    src = once(src, "        new='two-open-init-v1'", """        require(ram.get('system/bin/yudi-native-display')==lock['input'] and
                ram.get(ARCHIVE)==lock['archive'], 'incomplete day pairing (input or file)')""")

    updates.update({script: launcher, index: encode(record), menu: encode(session), api: src})
    for path in updates:
        require(path.stat().st_nlink == 1, 'shared output '+path.name)
    prior = {path: read(path) for path in updates}
    try:
        for path, data in updates.items():
            path.write_bytes(data)
        checker = runpy.run_path(str(api))
        profiles = checker['profiles']()
        for key in ('launcher', 'projection'):
            require(len({p[key] for p in profiles}) == len(profiles), 'ambiguous '+key)
        require(checker['select']('launcher', session['launcher']) == dict(base, **session),
                'wrong launcher pairing')
        require(checker['projection'](projection) == record, 'projection changed')
    except BaseException:
        for path, data in prior.items():
            path.write_bytes(data)
        raise
    return {LAUNCH: launcher}
