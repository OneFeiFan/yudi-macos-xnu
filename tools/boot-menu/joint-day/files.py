#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Rebuild the single-use controller and six-file Finder archive on a disposable joint-day kit.

The caller must next rebuild the dual-network projection, switch checks, image and
outer installer manifest together. This module never writes to the source kit.
"""
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shutil
import stat
import subprocess
import tempfile

MENU = Path(__file__).resolve().parents[1]
ROOT = MENU.parents[1]
SOURCE = Path('rec/tools/boot-menu')
FILES = SOURCE/'files'
ZIP = 'Yudi-Exchange.zip'
FIRST = 'yudi-file-first'
PREFIX = 'system/bin/yudi-files/'
CONTROLLER = '2512ec1f93bb54c538458d12555dd43bb279e4c48e8fb39ace2768cec1e1864e'
ARCHIVE = '789ef796ead9bf907c0a703c8bc2b89692ecf8520f0ec13e694289d2e5f0b55b'
PLAIN = '3a983255c40b9c0b89e78c29dd57f2ce32e3e24bdf4fb0243305906cc4c201c7'
SENDER = '1117531a232ac6afbd85913c9024756ece4357969c2fe4f96e2615ffccb54e5f'
CONTINUITY_ARCHIVE = '5bae5974115ff0695cf0a16cf5fa63c2147cb55036e363017bd96641ab4185a5'
CONTINUITY_SENDER = 'ac1390d432f84815d126d01f40dfafe611bab2d20f53754488814823de167d77'
CONTINUITY_PLAIN = 'f6a30fa2df933b7c7fbf75e162e1c2a0b3381e554fc947c0575ae04ef11f1fe9'
CONTINUITY_CONTROLLER = 'a7b5ba92a90f65825c6155bf50d9c5a5bb1ae913c5c42fde500a905d0039ae22'
OLD = 'e979e982187bf4ebb7dc768ee3de40f729b17b286ba503b5ff6e6134fc050621'
SSL = 'libssl-dev_3.0.13-0ubuntu3.18_arm64.deb'
DEB = '41afe6daff79a70fc920829f5eff00e8e116c43905c7511d8649138a41c5433b'
# Exact receipts also bind the old host route, station, first build and FILE-9 inputs.
INPUTS = {
    FILES/'choose.pl': 'e9c26c465425e92c910a13d28979f17fd54316f1a2b43711c2b3842366ce7a64',
    FILES/'onboard/desktop.lock.json': 'ff0a250118028b942fe71aa4ebf461fca5fef1241dcef0b4aa6e5b9925b794d2',
    Path('rec-files')/ZIP: OLD,
    Path('rec-files/files.json'): '8191e83b5e52d75896cc54062bba4c6252ab8f2f246596dd514bc7d0ee7dacea',
    Path('rec-onboard')/FIRST: '8fb12cd00fa71697bf024ba2fc06817a1196c4dc31ec1a3ae1395e0312171522',
    Path('rec-onboard/onboard.json'): 'dcbdd92a52d8b2473d960c52dc0cd8063be0e500858bcabfb78595851525344c',
}


def need(ok, why):
    if not ok:
        raise ValueError(why)


def digest(file):
    need(stat.S_ISREG(file.lstat().st_mode), 'require a regular file: '+file.name)
    return sha256(file.read_bytes()).hexdigest()


def read_pair(kit):
    files = runpy.run_path(str(kit/SOURCE/'rec-files.py'))
    onboard = runpy.run_path(str(kit/FILES/'onboard/kit.py'))
    return files, onboard


def candidate(kit, client, work, *, continuity=False):
    """Build in a private source subset. Commit only after both receipt checks."""
    old_files, old_first = read_pair(kit)
    before = old_files['verify'](kit)
    former = old_first['verify'](kit)
    api = runpy.run_path(str(MENU/'files/workday/stage.py'))
    expected = api['project']((kit/'rec-files'/ZIP).read_bytes())
    need(sha256(expected).hexdigest() == ARCHIVE, 'review Finder workday projection')
    sender = api['sender']((kit/FILES/'choose.pl').read_text())
    archive, script, plain, control = ARCHIVE, SENDER, PLAIN, CONTROLLER
    if continuity:
        # Transform only in memory. Never authorize an already modified kit or
        # put the intermediate package or old controller into the candidate.
        variant = runpy.run_path(str(MENU/'files/continuity/stage.py'))
        expected = variant['project'](expected)
        sender = variant['sender'](sender)
        archive, script = CONTINUITY_ARCHIVE, CONTINUITY_SENDER
        plain, control = CONTINUITY_PLAIN, CONTINUITY_CONTROLLER
        need(sha256(expected).hexdigest()==archive, 'unexpected continuity projection')
    stage = work/'staged'
    shutil.copytree(kit/'rec',stage/'rec')
    for name in ('rec-wlan/route-host.json', 'rec-radio/station/RUN.sha256',
                 *('rec-radio/station/run/'+n for n in old_first['LIBS'])):
        (stage/name).parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(kit/name,stage/name)
    dst = stage/'rec-files'
    dst.mkdir()
    for name in (*old_files['STATION'],old_first['BASE']):
        shutil.copyfile(kit/'rec-files'/name,dst/name)

    src = stage/FILES
    (src/'first').mkdir()
    for name in ('first/build.sh','first/stage.py','first/read-only.h','onboard/stage.py'):
        original = MENU/'files'/name
        need(digest(original) == former['inputs'][name], 'unpaired first recipe')
        shutil.copyfile(original,src/name)
    (src/'choose.pl').write_text(sender)
    need(digest(src/'choose.pl') == script, 'unexpected sending client')
    lock = src/'onboard/desktop.lock.json'
    pin = json.loads(lock.read_text())
    pin.update(archive=archive,base=plain)
    lock.write_text(json.dumps(pin,sort_keys=True,indent=2)+'\n')
    files, onboard = read_pair(stage)
    need(files['finder'](client)==expected, 'pinned desktop program or archive changed')

    # Reuse the complete station and libraries from this installer. The only
    # non-kit sysroot dependency is the signed-off ARM64 development package.
    ssl = Path(os.environ.get('YUDI_FILES_SSL_DEV',ROOT/'out/rec-wifi-address/station/deps'/SSL))
    need(digest(ssl)==DEB and (DEB+'  pool/main/o/openssl/'+SSL) in
         (MENU/'wifi/ubuntu-arm64.sha256').read_text().splitlines(), 'wrong ARM64 development headers')
    station = work/'station'
    station.mkdir()
    for name in ('run','RUN.sha256'):
        (station/name).symlink_to(kit/'rec-radio/station'/name)
    subprocess.run(['dpkg-deb','-x',ssl,station/'sys'],check=True)
    # Match wifi/build.sh's libc group. Do not accidentally link the build
    # host's older cross libc when the packaged libcrypto expects GLIBC_2.38.
    nonshared = subprocess.check_output(
        ['aarch64-linux-gnu-gcc','-print-file-name=libc_nonshared.a'],text=True).strip()
    need(Path(nonshared).is_absolute() and Path(nonshared).is_file(), 'cross libc_nonshared.a')
    run = station/'run'
    (station/'link').mkdir()
    (station/'link/libc.so').write_text(
        f'GROUP ( "{run}/libc.so.6" "{nonshared}" AS_NEEDED ( "{run}/ld-linux-aarch64.so.1" ) )\n')
    pick = work/'pick'
    pick.mkdir()
    runpy.run_path(str(src/'pick-stage.py'))['stage'](pick/'sources')
    (pick/'user').symlink_to(station/'run')
    first = work/'first'
    subprocess.run(['bash',src/'first/build.sh',station,pick,first,client],
                   cwd=work,check=True,stdout=subprocess.DEVNULL)
    need((first/'user'/ZIP).read_bytes()==expected,'controller and archive disagree')
    (dst/ZIP).write_bytes(expected)
    files['RADIO']['save'](dst,'files.json',files['record'](stage,dst))
    proof = onboard['export'](first,stage)
    need(files['verify'](stage) == dict(before,finder=archive), 'changed station or picker')
    delta = {k for k,v in former['inputs'].items() if proof['inputs'][k]!=v}
    need(delta=={'choose.pl','sources/archive.h','sources/'+ZIP}, 'changed first controller inputs')
    elf = (stage/'rec-onboard'/FIRST).read_bytes()
    need(archive.encode() in elf and OLD.encode() not in elf and
         (not continuity or ARCHIVE.encode() not in elf) and str(len(expected)).encode() in elf,
         'stale controller or archive length')
    need(sha256(elf).hexdigest()==control, 'different first controller '+sha256(elf).hexdigest())
    return stage


def apply(kit: Path, projection: Path, client=None, *, continuity=False) -> dict[str,bytes]:
    """Patch only disposable copies. The caller owns the switch and image transaction."""
    need(type(continuity) is bool, 'explicit continuity mode required')
    expected = CONTINUITY_ARCHIVE if continuity else ARCHIVE
    kit, projection = Path(kit).resolve(strict=True), Path(projection).resolve(strict=True)
    client = Path(client or ROOT/'out/rec-desklife-1228/ui').resolve(strict=True)
    base = ROOT/'out/rec-session-safe-1228/candidate'
    targets = {kit/name:value for name,value in INPUTS.items()}
    archive = projection/PREFIX/ZIP
    targets[archive] = OLD
    for path,value in targets.items():
        info = path.lstat()
        need(ROOT/'out' in path.parents and base not in path.parents and info.st_nlink==1 and
             path.resolve()==path and digest(path)==value, 'expected private b87 copy: '+path.name)
    with tempfile.TemporaryDirectory(dir=kit.parent) as tmp:
        stage = candidate(kit,client,Path(tmp),continuity=continuity)
        for name in INPUTS:
            (kit/name).write_bytes((stage/name).read_bytes())
        archive.write_bytes((stage/'rec-files'/ZIP).read_bytes())
    files,onboard = read_pair(kit)
    need(files['verify'](kit)['finder']==digest(archive)==expected, 'unpaired projection')
    result = {PREFIX+ZIP:archive.read_bytes(),PREFIX+FIRST:(kit/'rec-onboard'/FIRST).read_bytes()}
    need(onboard['verify'](kit)['ram']=={k:sha256(v).hexdigest() for k,v in result.items()},
         'first download CPIO mismatch')
    return result
