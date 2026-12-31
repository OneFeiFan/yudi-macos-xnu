#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read-only checks for the native REC checkout and its optional private artifacts."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import subprocess as sp

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ENTRY = 'system/bin/yudi-recovery.sh'


def need(ok, why):
    if not ok:
        raise ValueError(why)


def git(path, *args):
    return sp.check_output(['git', '--no-optional-locks', '-C', path, *args], text=True).strip()


def digest(data):
    return sha256(data).hexdigest()


def check_file(path, expected):
    need(not path.is_symlink() and path.is_file(), 'missing regular file: '+str(path))
    with path.open('rb') as f:
        h = sha256()
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    need(h.hexdigest() == expected, 'digest mismatch: '+str(path))


def verify_list(root, rows):
    seen = set()
    for row in rows.splitlines():
        checksum, name = row.split('  ', 1)
        path = root/name
        need(name and name not in seen and path.resolve() == path and path.is_relative_to(root)
             and path.relative_to(root).as_posix() == name, 'invalid or duplicate manifest path')
        check_file(path, checksum)
        seen.add(name)
    return seen


def ramdisk(raw, menu, lock):
    rows = [line.split('  ', 1) for line in raw.splitlines()]
    need(len(rows) == 18 and len({n for h, n in rows}) == 18, 'REC file list')

    def render(native):
        return ''.join(f'{menu if native and n == ENTRY else h}  /{n}\n'
                       for h, n in rows).encode()
    stock, active = render(False), render(True)
    need(digest(stock) == lock['stock_sha256'], 'stock recovery inputs')
    need(stock != active and digest(active) == lock['rec_sha256'], 'native menu pairing')
    return stock, active


def sources(fox, kernel, lock):
    meta = fox/'macos'
    revision = git(ROOT, 'rev-parse', 'HEAD')
    link = git(fox, 'ls-tree', 'HEAD', 'macos/integration')
    need(link == f'160000 commit {revision}\tmacos/integration', 'integration gitlink mismatch')
    need(lock['schema'] == 'yudi-native-rec-v1', 'unknown native REC schema')
    need(git(kernel, 'rev-parse', 'HEAD') == lock['fki'], 'FKI revision mismatch')
    need(git(kernel, 'rev-parse', 'HEAD:source') == lock['fki_source'], 'FKI source mismatch')
    for repo, paths in ((ROOT, ['manifests', 'tools', 'source']),
                        (kernel, ['source', 'patches/rec-fit', 'tools/prepare-build.sh']),
                        (fox, ['macos', '.gitmodules'])):
        need(not git(repo, 'status', '--porcelain', '--untracked-files=all', '--', *paths),
             'uncommitted pairing inputs: '+str(repo))
    fit = kernel/'patches/rec-fit'
    check_file(fit/'fit.json', lock['fit_sha256'])
    check_file(fit/'kernel.sha256', lock['kernel_manifest_sha256'])
    receipt = json.loads((fit/'fit.json').read_bytes())
    check_file(ROOT/'tools/boot-menu/memory/fit/host.py', receipt['project'])
    for name, checksum in receipt['changes'].items():
        check_file(kernel/'source'/name, checksum)
    versions = json.loads((meta/'versions.json').read_bytes())
    need(versions == dict(schema=lock['schema'], integration=revision, fki=lock['fki'],
                         launcher_sha256=lock['launcher_sha256'],
                         recovery_sha256=lock['recovery_sha256'], boot_sha256=lock['boot_sha256']),
         'device tree configuration mismatch')
    check_file(meta/'modules.sha256', lock['device_modules_sha256'])
    need(len(verify_list(fox, (meta/'modules.sha256').read_text())) == 8, 'device modules')
    return ramdisk((meta/'ramdisk.sha256').read_text(), digest((HERE/'menu.sh').read_bytes()), lock)


def runtime(slot, lock, stock, active):
    launcher = lock['launcher_sha256']
    name = 'kit-'+launcher[:16]
    check_file(slot/'active.conf', digest(f'revision={name}\nlauncher_sha256={launcher}\n'.encode()))
    root = slot/'releases'/name
    need(root.resolve() == root, 'invalid release directory')
    check_file(root/'start.sh', launcher)
    inventory = root/'sha256.installed'
    need(inventory.is_file() and not inventory.is_symlink(), 'invalid release manifest')
    manifest = inventory.read_bytes()
    expected = (HERE/'start.sh.in').read_bytes().replace(b'@MANIFEST@', digest(manifest).encode())
    need(expected == (root/'start.sh').read_bytes(), 'unpaired launcher manifest')
    names = verify_list(root, manifest.decode())
    actual = {p.relative_to(root).as_posix() for p in root.rglob('*') if p.is_symlink() or not p.is_dir()}
    need(actual == names | {'start.sh', 'sha256.installed'}, 'unexpected runtime files')
    for executable in ('start.sh', 'bin/yudi-gpu', 'rec/yudi-native-display'):
        need((root/executable).stat().st_mode & 0o100, 'missing execute permission: '+executable)
    need((root/'GRAPHICS').read_bytes() == b'native\n', 'non-native graphics')
    need((root/'rec/stock.sha256').read_bytes() == stock and
         (root/'REC-INPUT.sha256').read_bytes() == active, 'wrong REC overlay')
    for script in ('menu.sh', 'activate.sh', 'yudi-recovery.sh', 'yudi-stop.sh', 'yudi-frames.sh'):
        check_file(root/'rec'/script, digest((HERE/script).read_bytes()))
    paired = json.loads((ROOT/'manifests/native-paired.json').read_bytes())
    files = paired['files']
    info = json.loads((root/'NATIVE-INPUT.json').read_bytes())
    rec = json.loads((root/'REC-INPUT.json').read_bytes())
    need(info['components'] == files and info['graphics'] == 'YudiGpu' and
         rec['graphics'] == 'native' and rec['kc_sha256'] == files['firmware/kc.bin']
         and rec['rec'] == digest(active), 'runtime component pairing')
    need(rec['source'] == paired['packager_sha256'], 'unexpected paired packager')
    check_file(root/'NATIVE-INPUT.json', rec['payload'])
    cache_pin = paired['trustcache_sha256']
    need(rec['trustcache'] == cache_pin, 'unexpected trust cache for locked driver')
    check_file(root/'firmware/trustcache.bin', cache_pin)
    check_file(root/'guest/TurnipMetal.json', rec['driver'])
    for path, checksum in files.items():
        check_file(root/path, checksum)
    for script in ('start-main.sh', 'bridge-runtime.sh'):
        check_file(root/script, digest((HERE/script).read_bytes()))
    return name


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('fox', type=Path)
    parser.add_argument('kernel', type=Path)
    for arg in ('slot', 'boot', 'recovery'):
        parser.add_argument('--'+arg, type=Path)
    args = parser.parse_args()
    lock = json.loads((ROOT/'manifests/native-rec.json').read_bytes())
    stock, active = sources(args.fox.resolve(), args.kernel.resolve(), lock)
    print('NATIVE_SOURCES_OK fki='+lock['fki']+' recovery_files=18 device_modules=8')
    for key in ('boot', 'recovery'):
        path = getattr(args, key)
        if path:
            check_file(path, lock[key+'_sha256'])
            print(key.upper()+'_SHA256_OK')
    if args.slot:
        print('NATIVE_RUNTIME_OK '+runtime(args.slot.resolve(), lock, stock, active))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError, sp.CalledProcessError) as e:
        raise SystemExit('Native REC check failed: '+str(e))
