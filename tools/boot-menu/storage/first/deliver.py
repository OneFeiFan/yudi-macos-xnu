#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Rebuild just the read-only first-fetch controller. Output is not a flashable kit."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
from tempfile import TemporaryDirectory
from zipfile import ZipFile

HERE = Path(__file__).resolve().parent
MENU = HERE.parents[1]
ROOT = MENU.parents[1]
PREVIEW = runpy.run_path(str(HERE/'build.py'))
FILES = runpy.run_path(str(MENU/'rec-files.py'))
KIT = runpy.run_path(str(MENU/'files/onboard/kit.py'))
ZIP = KIT['GUEST']
TOOL = KIT['CONTROL']
PREFIX = KIT['PREFIX']
LOCK = json.loads((HERE/'delivery.lock.json').read_bytes())
OLD_CONTROLLER = '8fb12cd00fa71697bf024ba2fc06817a1196c4dc31ec1a3ae1395e0312171522'
PATCH_BASES = {
    'rec-files.py': 'be7ed0032bc85311dadb27879f663cecfd370199b336c45c5b6ac6bf09dfb039',
    'files/onboard/kit.py': '6086ccafc9b3334902712e6927300dc6fc5d8aac6b1246c6fed7b8e02d17cc9d',
}
SOURCE_EXTRAS = ('files/onboard/delivery.lock.json', 'files/onboard/WATCH.md',
                 'files/onboard/Yudi-Watch.command')
PROJECTED = (*PATCH_BASES, *SOURCE_EXTRAS)
CHANGES = ('rec-files/'+ZIP, 'rec-files/files.json', 'rec-onboard/'+TOOL, 'rec-onboard/onboard.json')
need = PREVIEW['require']


def digest(path):
    need(stat.S_ISREG(path.lstat().st_mode), 'expected regular input '+path.name)
    return sha256(path.read_bytes()).hexdigest()


def copy(source, dest):
    value = digest(source)
    dest.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with source.open('rb') as src, dest.open('xb') as dst:
        shutil.copyfileobj(src, dst)
    need(digest(dest) == value, 'copy changed')


def project(base, work):
    """Make only a temporary compilation subset, never update either original lock."""
    previous = KIT['verify'](base)
    record = FILES['verify'](base)
    need(previous['ram'][PREFIX+TOOL] == OLD_CONTROLLER and record['finder'] == LOCK['parent'],
         'different first-fetch pair')
    preview = work/'preview'
    recipe = PREVIEW['build'](base/'rec-files'/ZIP, preview)
    need(recipe['preview'] == LOCK['archive'], 'preview drift')
    tree = work/'source'
    target = tree/'tools/boot-menu'
    files = set((*FILES['SOURCES'], *KIT['TOOLS'], *KIT['PUBLIC'], 'onboard/desktop.lock.json',
                 'onboard/desktop.md')) - {'LICENSE','rec-files.py','rec-files.h'}
    extras = ('rec-files.py', 'rec-radio.py', 'rec-wlan.py', 'power-wake/pair.py',
              'wifi/route-guest.py', 'wifi/desktop/paired.lock.json')
    paths = ['LICENSE', 'tools/installer/network/rec-files.h']
    paths += ['tools/boot-menu/'+name for name in extras]
    paths += ['tools/boot-menu/files/'+name for name in sorted(files)]
    for name in paths:
        copy(ROOT/name,tree/name)
        recipe['inputs'][name] = digest(tree/name)
    for name, checksum in PATCH_BASES.items():
        need(digest(target/name) == checksum, 'rebase '+name)
    for name in ('deliver.py','delivery.lock.json','delivery.patch'):
        recipe['inputs'][str((HERE/name).relative_to(ROOT))] = digest(HERE/name)
    with (HERE/'delivery.patch').open('rb') as patch:
        subprocess.run(['patch','-p1','-s','--batch','--forward','-F0'],cwd=target,stdin=patch,check=True)
    copy(HERE/'delivery.lock.json',target/SOURCE_EXTRAS[0])
    with ZipFile(preview/PREVIEW['ARCHIVE']) as archive:
        for name in SOURCE_EXTRAS[1:]:
            with (target/name).open('xb') as out:
                out.write(archive.read(PREVIEW['PREFIX'] + Path(name).name))
    files = runpy.run_path(str(target/'rec-files.py'))
    onboard = runpy.run_path(str(target/'files/onboard/kit.py'))
    stage = work/'kit'
    # Only public, unchanged FILE-9 runtime members needed for verification.
    fixed = ['rec-wlan/route-host.json', 'rec-radio/station/RUN.sha256']
    fixed += ['rec-radio/station/run/'+name for name in KIT['LIBS']]
    fixed += ['rec-files/'+name for name in (KIT['BASE'], *FILES['STATION'])]
    for name in fixed:
        copy(base/name,stage/name)
    return stage, files, onboard, recipe


def verify_pair(base, stage, files, onboard):
    current = files['verify'](stage)
    parent = FILES['verify'](base)
    need(current == dict(parent, finder=LOCK['archive']), 'ordinary file station changed')
    first = onboard['verify'](stage)
    old = KIT['verify'](base)
    need(first['ram'][PREFIX+TOOL] != OLD_CONTROLLER and first['ram'][PREFIX+ZIP] == LOCK['archive'],
         'first controller did not switch archives')
    allowed = {'onboard/kit.py','rec-files.py','sources/archive.h','sources/'+ZIP}
    for name, sha in old['inputs'].items():
        if name not in allowed:
            need(first['inputs'][name] == sha, 'unexpected input change: '+name)
    need(set(first['inputs']) - set(old['inputs']) == {s.removeprefix('files/') for s in SOURCE_EXTRAS},
         'unexpected new build inputs')
    return first


def verify(base, delta, work):
    """Reconstruct the authorized partial installer in a clean directory."""
    stage, files, onboard, recipe = project(base,work)
    for name in PROJECTED:
        need(digest(delta/'installer/rec/tools/boot-menu'/name) ==
             digest(work/'source/tools/boot-menu'/name), 'wrong source overlay')
    for name in CHANGES:
        copy(delta/'installer'/name, stage/name)
    pair = verify_pair(base,stage,files,onboard)
    need(json.loads((delta/'delivery.json').read_bytes()) == summary(base,recipe,pair,delta/'installer'),
         'stale candidate receipt')
    return stage, files, onboard


def summary(base, recipe, pair, dest):
    table = [*CHANGES,*('rec/tools/boot-menu/'+name for name in PROJECTED)]
    need({str(p.relative_to(dest)) for p in dest.rglob('*') if not p.is_dir()} == set(table),
         'unexpected delta member')
    return dict(schema='watch-first-delivery-v1', deployable=False, original=LOCK['parent'],
                original_controller=OLD_CONTROLLER, new_ram=pair['ram'],
                required={name:digest(base/name) for name in CHANGES},
                changes={name:digest(dest/name) for name in table}, inputs=recipe['inputs'])


def build(base, station, pick, client, output):
    need(not output.is_symlink(), 'symlinked output')
    output=output.resolve()
    need(ROOT/'out' in output.parents and not output.exists(), 'use a fresh out/ directory')
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        work=Path(tmp)
        stage, files, onboard, recipe = project(base,work)
        folder=work/'source/tools/boot-menu'
        need(digest(station/'RUN.sha256') == digest(stage/'rec-radio/station/RUN.sha256') and
             digest(pick/'user'/KIT['BASE']) == digest(stage/'rec-files'/KIT['BASE']),
             'unpaired station or picker')
        first=work/'first'
        # The original compiler, compile flags and FILE-9 authorization logic.
        subprocess.run(['bash',folder/'files/first/build.sh',station,pick,first,client],
                       cwd=work,stdout=subprocess.DEVNULL,check=True)
        need(digest(first/'user'/ZIP)==recipe['preview'],'first build differs from preview')
        copy(first/'user'/ZIP, stage/'rec-files'/ZIP)
        files['RADIO']['save'](stage/'rec-files','files.json',files['record'](stage,stage/'rec-files'))
        onboard['export'](first,stage)
        pair=verify_pair(base,stage,files,onboard)
        candidate=work/'delta'
        dest=candidate/'installer'
        for name in CHANGES:
            copy(stage/name,dest/name)
        for name in PROJECTED:
            copy(folder/name,dest/'rec/tools/boot-menu'/name)
        receipt=summary(base,recipe,pair,dest)
        (candidate/'delivery.json').write_text(json.dumps(receipt,indent=2,sort_keys=True)+'\n')
        need(not output.exists() and not output.is_symlink(), 'output collision')
        candidate.rename(output)
        print('watch-first-delivery-v1, no image or device')
        for name,sha in pair['ram'].items():
            print(name,sha)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ('base','station','pick','client','output'):
        parser.add_argument(name,type=Path)
    args=parser.parse_args()
    build(*(p.resolve(strict=True) for p in (args.base,args.station,args.pick,args.client)),args.output)
