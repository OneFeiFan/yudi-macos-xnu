#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Stage only independently sourced REC shared files. No disk or archive access."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import runpy
import shutil
import tarfile
import subprocess as sp
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
SHARED = runpy.run_path(str(ROOT/'tools/gpu-native/launch/shared.py'))
WIFI = runpy.run_path(str(HERE.parent/'wifi/build.py'))
CC = WIFI['CC']


def wifi_files(inputs, area):
    station = area/'station'
    nonshared = sp.check_output([CC, '-print-file-name=libc_nonshared.a'], text=True).strip()
    WIFI['prepare_station'](inputs, station, nonshared)
    lib = station/'sys/usr/lib/aarch64-linux-gnu'
    env = dict(os.environ, PKG_CONFIG_LIBDIR=str(lib/'pkgconfig'),
               PKG_CONFIG_SYSROOT_DIR=str(station/'sys'),
               CFLAGS='-O2 -fPIE -fstack-protector-strong -D_FORTIFY_SOURCE=2 '
                      f'-I{station}/sys/usr/include/aarch64-linux-gnu '
                      f'-I{station}/sys/usr/include -I{station}/sys/usr/include/libnl3',
               LDFLAGS=f'-L{station}/link -Wl,-rpath-link,{station}/network -L{lib} '
                       f'-Wl,-rpath-link,{lib} -Wl,-z,now,-z,relro -pie')
    src = station/'wpa/wpa_supplicant'
    sp.run(['make', '-j12', '-C', src, 'CC='+CC, 'wpa_cli'], env=env, check=True)
    sp.run(['aarch64-linux-gnu-strip', '--strip-unneeded', src/'wpa_cli',
            '-o', station/'wpa_cli'], check=True)
    yield 'rec-wifi/wpa_cli', station/'wpa_cli'
    yield 'rec-wifi/busybox', station/'sys/usr/bin/busybox'
    for name in WIFI['VENDOR_LIBS']:
        yield 'rec-wifi/'+name, station/'network'/name
    for name in ('libnl-3.so.200', 'libnl-genl-3.so.200', 'libcrypto.so.3'):
        path = (lib/name).resolve(strict=True)
        if not path.is_relative_to(lib):
            raise ValueError('library outside Ubuntu package tree')
        yield 'rec-wifi/'+name, path


def scripts(area):
    # Only project three deployed scripts. Do not import the retired installer.
    wifi = WIFI['WIFI']
    src = runpy.run_path(str(wifi/'lease/stage.py'))['stage'](area/'overlay')
    work = area/'scripts'
    work.mkdir()
    capture = 'capture-startup-kernel.sh'
    shutil.copyfile(src/'auto.sh', work/'auto.sh')
    shutil.copyfile(wifi/'radio.sh', work/'radio.sh')
    shutil.copyfile(ROOT/'tools/device-launch'/capture, work/capture)
    sp.run(['patch', '-s', '--batch', '--forward', '--fuzz=0', '-p1', '-i',
            HERE/'runtime-scripts.patch'], cwd=work, check=True)
    for name in (capture, 'auto.sh', 'radio.sh'):
        sp.run(['sh', '-n', work/name], check=True)
        yield name if name == capture else 'rec-wifi/'+name, work/name


def turnip(pool):
    yield 'share/freedreno_icd.json', HERE/'freedreno_icd.json'
    package = pool/'mesa-for-android-container_27.0.0-devel-20261025-r2_debian_trixie_arm64.tar.gz'
    if not package.exists():
        return
    expected = '79e1aaf5a49e204fae68a5c87c76248701ba723f4349bda87d310f456c5705cf'
    if package.is_symlink() or sha256(package.read_bytes()).hexdigest() != expected:
        raise ValueError('unexpected Turnip package')
    with tarfile.open(package, 'r:gz') as archive:
        item = archive.getmember('./usr/lib/aarch64-linux-gnu/libvulkan_freedreno.so')
        if not item.isfile() or item.size != 16912208:
            raise ValueError('unexpected Turnip file')
        with archive.extractfile(item) as stream:
            yield 'lib/libvulkan_freedreno.so', stream.read()


def ubuntu_files(pool, tmp):
    packages = json.loads((HERE/'runtime-ubuntu.json').read_text())
    for rel, record in packages.items():
        package = pool/Path(rel).name
        if not package.exists():
            continue
        if package.is_symlink() or sha256(package.read_bytes()).hexdigest() != record['sha256']:
            raise ValueError('unexpected Ubuntu package '+rel)
        root = tmp/package.stem
        sp.run(['dpkg-deb', '-x', package, root], check=True)
        for name, file in record['files'].items():
            path = root/file
            if not path.is_relative_to(root) or path.resolve() != path:
                raise ValueError('unsafe package entry '+name)
            yield name, path


def sources(args, tmp):
    yield 'MACOS-BUILD', b'26B123\n'
    yield 'WORK-DISK', SHARED['disk_line'](args.work_disk)
    lines = args.ramdisk.read_text().splitlines()
    rows = [s.split('  ', 1) for s in lines]
    if len(rows) != 18 or len({n for _, n in rows}) != 18:
        raise ValueError('expected 18 distinct REC ramdisk entries')
    yield 'REC-INPUT.sha256', ''.join(f'{h}  /{n}\n' for h, n in rows).encode()
    yield 'bin/yudi-rec-mem', args.host/'bin/yudi-rec-mem'
    for f in ('yudi_dma16.ko', 'yudi_scanout.ko'):
        yield 'modules/'+f, args.modules/f
    for f in ('run-startup-worker.sh', 'pool-watch.sh', 'watch-iosurface-import.sh'):
        yield f, ROOT/'tools/device-launch'/f
    for file in sorted((args.private/'host/lib').iterdir()):
        yield 'lib/'+file.name, file
    yield from ubuntu_files(args.ubuntu, tmp)
    yield from wifi_files(args.private/'wifi', tmp)
    yield from scripts(tmp)
    yield from turnip(args.ubuntu)
    if args.compiler:
        producer = runpy.run_path(str(HERE/'producer.py'))
        yield 'lib/libdisplay_producer.so', producer['build'](
            args.private/'host', args.compiler.resolve(strict=True), tmp/'producer')


def stage(args):
    output = args.output.absolute()
    if (output.resolve() != output or os.path.lexists(output)
            or not output.is_relative_to(ROOT/'out') or output == ROOT/'out'):
        raise ValueError('expected a fresh output directory below out/')
    locked = SHARED['catalog']()
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as d:
        tmp = Path(d)
        result = tmp/'result'
        folder = result/'files'
        folder.mkdir(parents=True)
        seen, mismatch = {}, {}
        for name, source in sources(args, tmp):
            if name not in locked or name in seen or name in mismatch:
                raise ValueError('unexpected or duplicate origin '+name)
            if isinstance(source, Path):
                if source.is_symlink() or not source.is_file():
                    raise ValueError('expected a regular source '+name)
                raw = source.read_bytes()
            else:
                raw = source
            actual = sha256(raw).hexdigest()
            if name != SHARED['DISK'] and actual != locked[name]['sha256']:
                mismatch[name] = actual
                continue
            dest = folder/name
            dest.parent.mkdir(parents=True, exist_ok=True)
            with dest.open('xb') as f:
                f.write(raw)
            dest.chmod(int(locked[name]['mode'], 8))
            seen[name] = actual
        missing = sorted(set(locked)-seen.keys()-mismatch.keys())
        complete = not (missing or mismatch)
        report = dict(schema='rec-shared-v1', complete=complete, bootable=False,
                      files=seen, mismatched=mismatch, missing=missing)
        if complete:
            SHARED['check'](folder)
        (result/'receipt.json').write_text(json.dumps(report, indent=2, sort_keys=True)+'\n')
        if os.path.lexists(output):
            raise FileExistsError(output)
        result.rename(output)
        print('SHARED_FILES', len(seen), 'of', len(locked), 'missing', missing,
              'mismatched', sorted(mismatch), 'complete', complete)
        return complete


if __name__ == '__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('private', 'ubuntu', 'host', 'modules', 'ramdisk', 'output'):
        parser.add_argument('--'+name, required=True, type=Path)
    parser.add_argument('--compiler', type=Path, help='directory of pinned native compiler packages')
    parser.add_argument('--work-disk', required=True, help='target name only, never opened')
    opts = parser.parse_args()
    for key in ('private', 'ubuntu', 'host', 'modules', 'ramdisk'):
        setattr(opts, key, getattr(opts, key).resolve(strict=True))
    sys.exit(0 if stage(opts) else 2)
