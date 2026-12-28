#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Create one sealed REC + runtime pair from the previous component set, offline."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
MENU = Path('rec/tools/boot-menu')
CACHE = runpy.run_path(str(HERE.parent/'rebuild/bundle.py'))
KIT = CACHE['KIT']
require, sha, write = (KIT[k] for k in ('require', 'sha', 'write'))
BOOT = '691f9d1764982f967a3b10fdd22fb6bee003abcd0029d0c3cdd7d996227b74a2'
PEN = '7e3a5d7ce8ac8176cdcc22a3b00ec065488b4ddd25dde1a45e3caabf92afbd7b'
ZIP = '789ef796ead9bf907c0a703c8bc2b89692ecf8520f0ec13e694289d2e5f0b55b'
SELECT = 'fc751b2e6d694a247401f2e15ead24c8203bf6d368f628139669dc316457ed6f'
PREVIOUS = 'b547db4849179a974e1cc46b176a16ea4eef61d9e19491cf801e260e0f58a611'
BASE = 'b87b688de2e2685d89a1a0fe957828f7c6bda2588ad280c461f50ca7ea34fab1'
PANEL = 'system/bin/yudi-native-display'
LAUNCH = 'system/bin/yudi-recovery.sh'
BUNDLE = 'system/bin/yudi-files/Yudi-Exchange.zip'
FIRST = 'system/bin/yudi-files/yudi-file-first'


def pen(source, scratch, *, home=False):
    if home:
        target = scratch/'panel'
        require(source is None, 'rebuild the matching hotplug input bridge')
        runpy.run_path(str(HERE.parent/'input-resume/rebind.py'))['build'](target)
        require(sha(target/'yudi-native-display')==runpy.run_path(str(HERE/'home/menu.py'))['PEN'],
                'wrong hotplug binary')
        return (target/'yudi-native-display').read_bytes()
    api = runpy.run_path(str(HERE.parent/'input-day/stage.py'))
    if source is None:
        source = scratch/'panel'
        api['build'](source)
    record = json.loads(KIT['regular'](source/'input-day.json').read_bytes())
    require(record['schema'] == 'rec-idle-pen-v1' and record['sha256'] == PEN and
            sha(source/'yudi-native-display') == PEN and record['flags'] == api['FLAGS'],
            'mismatched wake input')
    for name, digest in record['inputs'].items():
        require(sha(ROOT/KIT['relative'](name)) == digest, 'input source drift: '+name)
    return (source/'yudi-native-display').read_bytes()


def inventory(kit):
    return {p.relative_to(kit).as_posix(): sha(p) for p in sorted(kit.rglob('*'))
            if p != kit/'SHA256SUMS' and not p.is_dir()}


def project(kit, projection, inputs, panel, *, home=None):
    previous = inventory(kit)
    changes = {PANEL: panel}
    options = {'files':{}, 'selection':{}}
    archive, selector = ZIP, SELECT
    controls = {'select-kit.sh', 'rec/tools/installer/select-kit.sh'}
    if home is not None:
        policy = runpy.run_path(str(HERE/'home/menu.py'))
        binary, script = policy['verify'](home)
        changes.update({'system/bin/recovery':binary, 'system/bin/yudi-select.sh':script})
        archive, selector = policy['DAY']['ASSISTANT'], policy['SELECTOR']
        options = {'files':{'continuity':True}, 'selection':{'home':binary}}
    for name, wanted, extra in [('files', {BUNDLE, FIRST}, [inputs/'client']),
                                  ('selection', {LAUNCH}, [])]:
        add = runpy.run_path(str(HERE/(name+'.py')))['apply'](kit, projection, *extra, **options[name])
        require(add.keys() == wanted and all(isinstance(d, bytes) and d for d in add.values()),
                'incomplete '+name+' changes')
        changes.update(add)
    require(hashlib.sha256(changes[BUNDLE]).hexdigest() == archive and
            sha(kit/'rec-files/Yudi-Exchange.zip') == sha(projection/BUNDLE) == archive and
            changes[FIRST] == (kit/'rec-onboard/yudi-file-first').read_bytes() and
            sha(kit/'select-kit.sh') == sha(kit/'rec/tools/installer/select-kit.sh') == selector and
            changes[LAUNCH] == (projection/LAUNCH).read_bytes(), 'mixed files or control')
    files = inventory(kit)
    delta = {k: v for k, v in files.items() if previous.get(k) != v}
    require(files.keys() == previous.keys(), 'unexpected installer paths')
    if home is not None:
        require(all(delta.get(k)==selector for k in controls), 'missing home selector')
    require(all(k.startswith(('rec-files/', 'rec-onboard/', str(MENU)+'/')) or
                (home is not None and k in controls) for k in delta),
            'unrelated installer changes')
    require(sha(kit/'SHA256SUMS') == KIT['PIN'], 'premature seal')
    (kit/'SHA256SUMS').write_text(''.join(f'{v}  ./{k}\n' for k, v in sorted(files.items())))
    return changes, delta


def runtime(kit, inputs, image, dest, binding, *, home=False, desktop='desktop-init-v1'):
    api = runpy.run_path(str(kit/MENU/'rec-local.py'))
    base = dest.parent.parent
    original = inputs/'image'
    original.rename(base/'parent-image')
    # Make the original local-set verifier consume the newly generated image.
    shutil.copytree(image, original)
    table = api['inventory']({k: inputs/k for k in CACHE['LOCAL']})
    write(inputs/'local.json', CACHE['encode'](dict(format='yudi-rec-1',
          kit=sha(kit/'SHA256SUMS'), binding=binding, files=table)))
    write(inputs/'local.sha256', (sha(inputs/'local.json')+'  local.json\n').encode())
    work = base/'packed'
    subprocess.run([sys.executable, '-IB', kit/'prepare.py', '--rec-tune', '--rec-all-cpus',
                    '--rec-cache', kit/'rec-memory', '--rec-local', inputs,
                    '--output', work, '--rec-wlan', inputs/'station', '--rec-files',
                    '--rec-power', inputs/'power', '--rec-switch', inputs/'projection',
                    '--rec-desktop-wifi', inputs/'desktop', inputs/'client'], check=True)
    return seal_runtime(kit, image, dest, work, home=home, desktop=desktop)


def seal_runtime(kit, image, dest, work, *, home, desktop='desktop-init-v1'):
    api = runpy.run_path(str(kit/MENU/'rec-local.py'))
    archive, = work.glob('kit-*.tar.gz')
    dest.mkdir(mode=0o700)
    CACHE['repack'](archive, dest/archive.name, None)
    config = (work/'candidate.conf').read_bytes()
    write(dest/'candidate.conf', config)
    launcher = config.decode().split('launcher_sha256=')[1].strip()
    require(launcher not in (PREVIOUS, BASE) and not launcher.startswith('710b9aac'),
            'existing or failed launcher')
    runpy.run_path(str(kit/'prepare.py'))['recovery_commands'](dest, launcher)
    matched = api['check_pair'](image, dest)
    require(runpy.run_path(str(HERE/'selection.py'))['verify_launcher'](dest, home=home) == launcher,
            'selection collision')
    require(matched['files'] == 80 and matched['approval'] == 'two-open' and
            desktop in ('desktop-init-v1','desktop-bsd-v1') and matched['desktop'] == desktop and matched['bundled_wifi_client'] and
            matched['wifi'] == 'route-v2' and matched['exchange'] == 'single-selection-v1' and
            matched['onboard'] == 'finder-once-v1' and matched['power'] == 'power-wifi15-v1' and
            matched['ramdisk'] == 18 and matched['recovery'] == sha(image/'recovery.img') and
            matched['archive'] == archive.name and sha(dest/'select-kit.sh') == sha(kit/'select-kit.sh'),
            'unexpected feature set')
    return dict(launcher=launcher, archive=sha(dest/archive.name), matched=matched)


def assemble(args):
    require(ROOT/'out' in args.output.parents, 'use a new directory below out/')
    home = getattr(args,'home_menu',None)
    if home is not None:
        require(not args.offline_baseline and args.pen is None, 'mixed assembly profiles')
        policy = runpy.run_path(str(HERE/'home/menu.py'))
    with CACHE['fresh'](args.output) as dest:
        temp = dest.parent
        inputs, kit, image = temp/'inputs', dest/'installer', dest/'image'
        meta = CACHE['unpack'](args.cache, args.sha256, inputs)
        KIT['materialize'](kit, inputs/'components')
        changes, delta = project(kit, inputs/'projection', inputs, pen(args.pen, temp, home=home is not None),
                                 home=home)
        print('installer delta', *sorted(delta), flush=True)
        image_api = runpy.run_path(str(HERE/'image.py'))
        result = image_api['assemble'](inputs/'image', image, changes)
        require(result['previous'] == CACHE['REC'] and result['recovery'] == sha(image/'recovery.img')
                and result['proof']['entries'] == 4422 and
                result['changes'] == {k: hashlib.sha256(v).hexdigest() for k, v in changes.items()},
                'wrong REC component delta')
        print('recovery', result['recovery'], flush=True)
        # Integrate both fixes before sealing a deployable runtime. Historical
        # intermediate packages are only for a deliberately requested offline diff.
        schema = 'joint-day-v1'
        selector = SELECT
        if home is not None:
            guard = runpy.run_path(str(HERE/'guard.py'))
            require(result['recovery']==policy['IMAGE'] and
                    sha(inputs/'projection/switch.json')==policy['SWITCH'], 'wrong home image or menu')
            delta.update(guard['apply'](kit, reclaim=True, home=True))
            selector = policy['SELECTOR']
            schema = 'joint-home-v1'
        elif not args.offline_baseline:
            guard = runpy.run_path(str(HERE/'guard.py'))
            require(result['recovery'] == guard['REC'], 'different recovery')
            delta.update(guard['apply'](kit, reclaim=True))
            schema = 'joint-session-v1'
        result.update(schema=schema, installer=sha(kit/'SHA256SUMS'), installer_delta=delta,
                      boot=BOOT, kc=CACHE['KC'], selector=selector, deployed=False)
        result.update(runtime(kit, inputs, image, dest/'prepared', meta['binding'], home=home is not None))
        if args.offline_baseline:
            print('OFFLINE ONLY: historical unguarded runtime, do not activate', file=sys.stderr)
        else:
            require(not result['launcher'].startswith(('ca5ff38e','ecafab15','51197fc4')),
                    'unsafe historical launcher')
        if home is not None:
            transition = runpy.run_path(str(HERE/'home/transition.py'))
            require(result['launcher']==transition['NEXT'],'unexpected paired runtime')
            result['service'] = transition['write'](dest)
        result['paired'] = True
        write(dest/'build.json', CACHE['encode'](result))
        print('sealed', result['launcher'], result['archive'])


if __name__ == '__main__':
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    for name in ('cache', 'output', 'pen'):
        p.add_argument('--'+name, type=lambda s: Path(s).absolute(), required=name != 'pen')
    p.add_argument('--home-menu', type=lambda s: Path(s).absolute(),
                   help='link reviewed file delivery, guarded menu and pen hotplug as a unit')
    p.add_argument('--offline-baseline', action='store_true',
                   help='replay historical OOM baseline offline only, never activate')
    p.add_argument('--sha256', required=True)
    # readelf and the existing component recipes parse English field names.
    os.environ.update(LC_ALL='C.UTF-8', LANGUAGE='C')
    assemble(p.parse_args())
