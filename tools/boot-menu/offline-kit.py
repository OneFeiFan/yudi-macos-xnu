#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Assemble the pinned yudi independent-boot experiment. No network or ADB."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import struct
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import zipfile

ROOT = Path(__file__).resolve().parents[2]
ACK = '82bdfaa2874b02ff07b61e857a7db7f73cc58c2d'
COMPONENTS = '688268e6345e746e049bb5c411465898696ecf05'
FKI_TREE = '426ee59a576db3b38f33aca0620728cb003a17a8'
BUNDLE = 'XnuCpuMetal-arm64e.bundle.tar.gz'
HOST = 'yudi-host-runtime-linux-arm64.tar.gz'
CACHE = 'StaticTrustCache-26B123.bin'
PLUGIN = '83ae7bba1c314748afe14b35be458aece1d77a688532019a4308cab24a8390a8'
RECOVERY = '3e2f3551a8ae2f7a41ca27b5605bca57ce243218c65ee5fd6436092c6b90a13b'
BOOT = '4a478ef84f4476c960286fc8cb92e9cf389a0a089db598db9dc287cad3a1f0fa'
# These names describe compatibility inputs, not a release tag or a CI commit.
FX = 'fki-loans-v1'


def need(ok, message):
    if not ok:
        raise ValueError(message)


def run(*cmd, cwd=None, env=None):
    subprocess.run(cmd, cwd=cwd, env=env, check=True)


def read(*cmd, cwd=None, env=None):
    return subprocess.check_output(cmd, cwd=cwd, env=env).decode()


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(2 << 20), b''):
            h.update(block)
    return h.hexdigest()


def pin(path, expected):
    need(path.is_file() and not path.is_symlink() and digest(path) == expected, f'Wrong input: {path}')


def write(obj, path):
    path.write_text(json.dumps(obj, sort_keys=True, indent=2) + '\n')


def sums(folder):
    entries = []
    for f in sorted(folder.rglob('*')):
        need(not f.is_symlink(), f'Symlink in package: {f.name}')
        if f.is_file() and f != folder/'SHA256SUMS':
            entries.append(f'{digest(f)}  {f.relative_to(folder)}\n')
    (folder/'SHA256SUMS').write_text(''.join(entries))


def check_list(folder, file='SHA256SUMS'):
    run('sha256sum', '--strict', '--quiet', '-c', file, cwd=folder)


def export_source(tree, fki, work):
    """Reject source drift instead of treating an uncommitted tree as a CI run."""
    mod = runpy.run_path(str(ROOT/'tools/export-source.py'))
    need(re.fullmatch('[a-f0-9]{40}', tree) and
         read('git', 'cat-file', '-t', tree, cwd=ROOT).strip() == 'tree', 'Expected a Git tree ID')
    archive = work/'source.tar.gz'
    src = work/'source'
    src.mkdir()
    expected = mod['inventory'](ROOT, tree)
    run('git', 'archive', '--format=tar.gz', '--output', archive, tree, cwd=ROOT)
    mod['check_archive'](archive, expected, 'sha1')
    run('tar', '-xzf', archive, '-C', src)
    for k in ('tools/boot-menu/offline-kit.py', '.github/scripts/install-kit.sh'):
        need(digest(ROOT/k) == digest(src/k), 'Assembler differs from selected tree')
    pin(fki/'recovery.sha256', '293a04bafff84a1b9b3b2f96f7685bfb2a9b19403a0815bc30b2d42c09cee5b9')
    for table in ('recovery.sha256', 'SHA256SUMS', 'kernel-package.sha256'):
        check_list(fki, table)
    shadow = dict(os.environ, GIT_INDEX_FILE=str(work/'proof.index'))
    base = (fki/'package-proof.txt').read_text().splitlines()[0].split('=')[1]
    run('git', 'read-tree', base, cwd=ROOT, env=shadow)
    run('git', 'apply', '--cached', '--whitespace=nowarn', fki/'package-recovery.patch', cwd=ROOT, env=shadow)
    need(read('git', 'write-tree', cwd=ROOT, env=shadow).strip() == FKI_TREE, 'FKI source tree')
    run('git', 'diff', '--exit-code', '--stat', FKI_TREE, tree, '--', 'source',
        'tools/build-kmods.sh', 'tools/gpu-b13/prepare.py', 'tools/gpu-b13/runtime.patch',
        'tools/gpu-b13/instrumented.patch', 'tools/gpu-b13/overlay.json', cwd=ROOT)
    run('git', 'diff', '--exit-code', '--stat', COMPONENTS, tree, '--',
        'tools/build-host-display.sh',
        'source/graphics', ':(exclude)source/graphics/host/yudi_dma16.c', cwd=ROOT)
    print(f'Source tree={tree} files={len(expected)} pinned FKI={FKI_TREE}', flush=True)
    return src


def prepare_guest(src, stage, guest, private, fki, env, work):
    bundle = guest/'build'/BUNDLE
    record = guest/'build/build-inputs.sha256'
    pin(bundle, '0aa3b4b6622ab2f3423e3199cdd3e1ffb95a8eea1195c1955e0c5138af61da13')
    pin(record, '120afb8b2cc2c04b61e9585aace71238c7f9c7404b11072aae9829cb61296367')
    # Project the same instrumentation and loan patches used in the ARM64 build.
    overlay = src/'out/overlay'
    run(sys.executable, '-B', src/'tools/gpu-b13/prepare.py', overlay, '--fki-loans')
    g = overlay/'source/xnulinux/gpu/xnu-m2v-remote'
    header = 'source/xnulinux/gpu/xnu-m2v-remote/xnu-map.h'
    for line in record.read_text().splitlines():
        sha, name = line.split()
        rel = os.path.normpath('source/' + name.split('/instrumented/source/')[1])
        if rel == header:
            # Only the host's xr_maps_open prototype and comments changed.
            old = read('git', 'show', COMPONENTS+':'+header, cwd=ROOT)
            need(hashlib.sha256(old.encode()).hexdigest() == sha, 'Unknown guest map header')
            def guest_part(content):
                return [s.split('//')[0].strip() for s in content.splitlines()
                        if s.split('//')[0].strip() and 'xr_maps_open(' not in s]
            need(guest_part(old) == guest_part((overlay/rel).read_text()), 'Guest ABI changed')
            for name in ('client.c', 'xnu-view.c'):
                need('xr_maps_open(' not in (g/name).read_text(), 'Guest calls the host-only interface')
        else:
            pin(overlay/rel, sha)
    wire = work/'wire'
    wire.mkdir()
    run(sys.executable, '-B', g/'gen.py', g/'../xnu-cpu-metal/src/xnu-m2v-bridge/include/xnu_m2v.h', wire)
    for artifact in ('gen_client.inc', 'gen_ops.h', 'gen_render.h', 'gen_render.rs', 'gen_server.inc'):
        pin(wire/artifact, digest(fki/'pair'/artifact))
    with tarfile.open(bundle) as a:
        binary = a.extractfile('XnuCpuMetal.bundle/Contents/MacOS/XnuCpuMetal').read()
        need(hashlib.sha256(binary).hexdigest() == PLUGIN and
             struct.unpack_from('<III', binary)[:2] == (0xfeedfacf, 0x100000c)
             and struct.unpack_from('<I', binary, 8)[0] & 0xffffff == 2, 'Guest must be arm64e')
    stage.mkdir()
    shutil.copyfile(bundle, stage/BUNDLE)
    run('bash', src/'tools/prepare-release-assets.sh', stage/BUNDLE, stage/'release', cwd=src, env=env)
    (stage/'release/payload-meta.txt').unlink()
    check_list(stage/'release')
    meta = json.loads((stage/'release/MANIFEST.json').read_bytes())
    old = json.loads((guest/'build/guest.json').read_bytes())
    need({**old, 'graphics_source': env['GITHUB_SHA']} == meta, 'Guest payload or identity changed')
    (stage/'SHA256SUMS').write_text(f'{digest(bundle)}  {BUNDLE}\n')
    # No legacy kernel, modules, launcher or disk metadata may cross this boundary.
    archive = guest/'prepared/kit-ae78c75086c294d8.tar.gz'
    pin(archive, 'a7b8c97123d072419c5b0e3df59f4d13e8dd857c9ec7db5dd3d384e385f07cf2')
    with tarfile.open(archive) as a:
        for name in ('trustcache.bin', 'trustcache-manifest.json'):
            (private/name).write_bytes(a.extractfile('./firmware/'+name).read())
    print('Guest arm64e, signed payload, host-only header exception and 5 generated wire files verified')


def check_elf(runtime):
    libs = runtime/'lib'
    for path in [*(runtime/'bin').iterdir(), *libs.iterdir()]:
        need('AArch64' in read('readelf', '-h', path), f'Wrong architecture: {path.name}')
        for dep in re.findall(r'NEEDED.*\[(.*?)\]', read('readelf', '-d', path)):
            need((libs/dep).is_file() and dep == Path(dep).name, f'{path.name} missing {dep}')
        versions = read('readelf', '-V', path).partition('Version needs section')[2]
        for block in re.split(r'File: ', versions)[1:]:
            dep = block.split()[0]
            provided = read('readelf', '-V', libs/dep).partition('Version needs section')[0]
            for version in re.findall(r'Name: (\S+)', block):
                need('Name: '+version+'\n' in provided or 'Name: '+version+' ' in provided,
                     f'{dep} does not provide {version} for {path.name}')
    print('AArch64 ELF dependencies and version requirements verified')


def prepare_host(src, dest, ci, fki, tree, work, deps):
    runtime = work/'runtime'
    runtime.mkdir()
    run('tar', '-xzf', ci/'host'/HOST, '-C', runtime)
    need((runtime/'GRAPHICS').read_text().strip() == 'b13' and
         (runtime/'SOURCE-REVISION').read_text().strip() == COMPONENTS, 'Unexpected host')
    for name in ('xm2v-hostcall', 'libxnu_m2v.so'):
        target = runtime/('bin' if name == 'xm2v-hostcall' else 'lib')/name
        shutil.copyfile(fki/'pair'/name, target)
        target.chmod(0o755)
    for script in runtime.glob('*.sh'):
        shutil.copyfile(src/'tools/device-launch'/script.name, script)
        script.chmod(0o755)
    (runtime/'SOURCE-REVISION').write_text(tree+'\n')
    run(sys.executable, '-B', src/'tools/prepare-turnip-libs.py', runtime, deps)
    check_elf(runtime)
    dest.mkdir()
    run('tar', '--sort=name', '--owner=0', '--group=0', '--mtime=@0', '-czf', dest/HOST, '-C', runtime, '.')
    sums(dest)


def prepare_modules(ack, boot, mods, fki, tree):
    pin(boot, BOOT)
    image = ack/'arch/arm64/boot/Image'
    with boot.open('rb') as f:
        header = f.read(4096)
        size = struct.unpack_from('<I', header, 8)[0]
        need(header[:8] == b'ANDROID!' and struct.unpack_from('<I', header, 40)[0] == 4 and
             not any(header[44:1580]) and size == image.stat().st_size and
             hashlib.sha256(f.read(size)).hexdigest() == digest(image), 'Boot / ACK kernel mismatch')
    pin(ack/'Module.symvers', '437e515968a487b3e9ecda6b6290c9de64a0edbfc03693b079002204b333d1f0')
    pin(ack/'.config', '50c64d891479089b00910e70d837969274bbadacc62ccd16d6ab8c1078a6043e')
    mods.mkdir()
    shutil.copyfile(ack/'Module.symvers', mods/'Module.symvers')
    shutil.copyfile(ack/'.config', mods/'kernel.config')
    (mods/'KERNEL-REVISION').write_text(ACK+'\n')
    (mods/'SOURCE-REVISION').write_text(tree+'\n')
    for name in ('xnu.ko', 'yudi_dma16.ko', 'yudi_scanout.ko'):
        target = mods/name
        shutil.copyfile(fki/'modules'/name, target)
        need(read('modinfo', '-F', 'vermagic', target).startswith('5.10.272 '), 'Kernel release mismatch')
        versions = read('modprobe', '--dump-modversions', target)
        (mods/(name+'.versions')).write_text(versions)
    sums(mods)
    print('Verified no-reservation boot v4 against ACK Image', digest(image))


def build(a, work):
    src = export_source(a.tree, a.fki, work)
    env = dict(os.environ, GITHUB_SHA=a.tree, GITHUB_EVENT_NAME='local-offline',
               PYTHONDONTWRITEBYTECODE='1', YUDI_GRAPHICS='b13', LC_ALL='C.UTF-8')
    parts = work/'inputs'
    parts.mkdir()
    private = parts/'offline'
    private.mkdir()
    core = parts/'yudi-device-kit'
    core.mkdir()
    ci = a.ci
    pin(ci/'SHA256SUMS', '603591594633e57d0f2b8c556689fcd0f61275968708b1557f3dcc12b147da7a')
    runpy.run_path(str(src/'tools/prepare-kit.py'))['verify'](ci)
    pin(a.recovery, RECOVERY)
    prepare_modules(a.ack, a.boot, parts/'yudi-fki-5.10.272-modules', a.fki, a.tree)
    prepare_guest(src, core/'guest', a.guest, private, a.fki, env, work)
    shutil.copyfile(a.stock/CACHE, private/CACHE)
    for name in ('lzfse-linux-x86_64', 'LZFSE-LICENSE'):
        shutil.copyfile(ci/'kernel'/name, private/name)
    for name in ('network', 'anland'):
        dest = parts if name == 'network' else core
        shutil.copytree(ci/name, dest/name)
    shutil.copyfile(src/'tools/installer/network/runtime.sh', parts/'network/runtime.sh')
    (core/'components').mkdir()
    daemon = 'components/anland-daemon-linux-arm64.tar.gz'
    shutil.copyfile(ci/daemon, core/daemon)
    run('bash', '-n', parts/'network/runtime.sh')
    run('unzip', '-tq', next((core/'anland').glob('*.apk')))
    run('gzip', '-t', core/daemon)
    prepare_host(src, core/'host', ci, a.fki, a.tree, work, a.deps)
    (core/'SOURCE-REVISION').write_text(a.tree+'\n')
    write(dict(schema=1, type='offline-git-tree', tree=a.tree, fki_source_tree=FKI_TREE,
               turnip_wsi=json.loads((work/'runtime/share/turnip-libs.json').read_bytes()),
               kernel_revision=ACK, image_sha256=digest(a.ack/'arch/arm64/boot/Image'),
               android_boot=BOOT, recovery=RECOVERY, vendor_sample_sha256=digest(a.vendor_boot), modules_kc_host=digest(a.fki/'SHA256SUMS'),
               components_revision=COMPONENTS, components_action=50527972505,
               components_manifest=digest(ci/'SHA256SUMS'), guest_arm64e=PLUGIN,
               guest_build_inputs=digest(a.guest/'build/build-inputs.sha256'),
               guest_header_exception='xr_maps_open is only called by the recompiled host',
               reused=['display-bridge', 'libraries except libxnu_m2v.so and turnip_wsi', 'anland',
                       'network binaries', 'lzfse', 'verified arm64e guest bundle'],
               memory_profile=FX), core/'OFFLINE-ORIGINS.json')
    sums(core)
    kernel = parts/'yudi-guest-kernel-arm64e'
    shutil.copytree(a.fki/'kernel-package', kernel)
    meta = json.loads((kernel/'kernel.json').read_text())
    need(meta['memory_profile'] == FX and meta['source'] == 'offline-tree-'+FKI_TREE, 'Wrong guest build')
    pin(a.fki/'guest/kc-k27.bin', meta['result_sha256'])
    pin(a.stock/'kc27-original.bin', meta['stock_sha256'])
    # The selected source tree includes the verified, unchanged FKI build
    # inputs plus the current recovery launcher. Retain the original ID above.
    meta['offline_build_source'] = meta['source']
    meta['source'] = a.tree
    write(meta, kernel/'kernel.json')
    (kernel/'SOURCE-REVISION').write_text(a.tree+'\n')
    sums(kernel)
    kit = work/'kit'
    run('bash', '.github/scripts/install-kit.sh', parts, kit, cwd=src, env=env)
    # The archive must work after extraction, with no implicit access to the build directory.
    deliver = work/'delivery'
    deliver.mkdir()
    archive = deliver/'yudi-install-kit.zip'
    with zipfile.ZipFile(archive, 'x', zipfile.ZIP_DEFLATED, compresslevel=2) as z:
        for file in sorted(kit.rglob('*')):
            if file.is_file():
                need(file.name not in {'kc.bin', 'trustcache.bin', CACHE, 'boot.img', 'mac.img',
                                       'active.conf', 'session.json'}, 'Private input in installer')
                z.write(file, str(file.relative_to(kit)))
    run(sys.executable, '-B', src/'tools/boot-menu/check-runtime.py', archive, a.previous, '--qemu', a.qemu)
    run(sys.executable, '-B', src/'tools/boot-menu/check-vendor.py', a.vendor_boot, archive)
    fresh = work/'unpacked'
    run('unzip', '-q', archive, '-d', fresh)
    check_list(fresh)
    run(sys.executable, '-B', fresh/'prepare.py', '--check', cwd=fresh)
    pair = deliver/'PRIVATE.yudi-inputs.zip'
    state = work/'state'
    cli = [sys.executable, '-B', fresh/'yudi.py']
    run(*cli, 'pack', '--disk', a.disk, '--raw-sha256', a.raw_sha256, '--offline',
        '--firmware', private, '--stock-kc', a.stock/'kc27-original.bin', '--output', pair,
        '--state', state, cwd=fresh)
    with zipfile.ZipFile(pair) as z:
        m = json.loads(z.read('inputs.json'))
        need(m['disk_sha256'] == a.raw_sha256 and m['kc'] == meta['result_sha256'],
             'Private package is not bound to the selected disk and kernel')
    run(*cli, 'offline', '--disk', a.disk, '--firmware', pair, '--offline',
        '--state', work/'clean-state', cwd=fresh)
    shutil.copyfile(a.boot, deliver/'boot-no-reserve.img')
    shutil.copyfile(a.recovery, deliver/'recovery.img')
    pin(deliver/'boot-no-reserve.img', BOOT)
    pin(deliver/'recovery.img', RECOVERY)
    shutil.copyfile(core/'OFFLINE-ORIGINS.json', deliver/'OFFLINE-ORIGINS.json')
    shutil.copyfile(src/'docs/DUAL-BOOT-STUDY.md', deliver/'DUAL-BOOT-STUDY.md')
    sums(deliver)
    check_list(deliver)
    deliver.rename(a.output)
    print('YUDI_OFFLINE_KIT_READY', a.output, 'physical device binding still required')


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--tree', required=True, help='Reviewed Git tree object from the main repository')
    for name in ('ci', 'guest', 'fki', 'stock', 'deps', 'ack', 'boot', 'recovery', 'disk', 'output'):
        p.add_argument('--'+name, type=Path, required=True)
    p.add_argument('--qemu', type=Path, required=True)
    p.add_argument('--previous', type=Path, required=True, help='Old private companion for a rejection check')
    p.add_argument('--vendor-boot', type=Path, required=True)
    p.add_argument('--raw-sha256', required=True)
    a = p.parse_args()
    need(re.fullmatch('[0-9a-f]{64}', a.raw_sha256), 'Expected SHA-256 of the uncompressed disk')
    need(not a.output.is_symlink() and not a.output.exists(), 'Select a new output directory')
    for k, value in vars(a).items():
        if isinstance(value, Path):
            setattr(a, k, value.resolve(strict=k != 'output'))
    need(a.output.is_relative_to(ROOT/'out'), 'Keep local builds under out/')
    a.output.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=a.output.parent) as tmp:
        build(a, Path(tmp))


if __name__ == '__main__':
    main()
