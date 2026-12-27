#!/usr/bin/env python3
"""Check the unzipped Actions kit and bind a new release without modifying the tablet."""
import argparse
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

DRIVERS = {'XnuCPU', 'XnuCpuMetal', 'XnuDisk', 'XnuDisplay', 'XnuDrm',
           'XnuEAN', 'XnuEthernet', 'XnuInput'}
FKI_SERVICES = {'fki_file_sync', 'fki_net_send', 'fki_net_recv'}


def sha(path):
    h = hashlib.sha256()
    with path.open('rb') as f:
        for block in iter(lambda: f.read(1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def android_owner(member):
    # A WSL user's UID 1000 is Android's system account, not root.
    member.uid = member.gid = 0
    member.uname = member.gname = 'root'
    return member


def verify_selection(kit, runtime, scratch, name, config):
    """Exercise the shipped Magisk check without touching any active installation."""
    root = scratch / 'selection'
    root.mkdir(mode=0o700)
    release = root / 'releases' / name
    release.mkdir(parents=True, mode=0o700)
    shutil.copy2(runtime / 'start.sh', release / 'start.sh')
    (root / 'active.conf').write_text(config)
    (root / 'active.conf').chmod(0o600)
    module = scratch / 'launch.sh'
    with zipfile.ZipFile(kit / 'components/yudi-macos-magisk.zip') as package:
        module.write_bytes(package.read('launch.sh'))
    subprocess.run(['sh', module, '--check', root], check=True)


def verify(directory):
    seen = set()
    for line in (directory / 'SHA256SUMS').read_text().splitlines():
        digest, sep, name = line.partition('  ')
        rel = Path(name)
        if not sep or rel.is_absolute() or '..' in rel.parts or rel in seen:
            raise ValueError(f'Invalid checksum entry: {name}')
        file = directory / rel
        if (not file.is_file() or file.resolve() != file or
                sha(file) != digest):
            raise ValueError(f'Invalid file or checksum: {name}')
        seen.add(rel)
    actual = {p.relative_to(directory) for p in directory.rglob('*')
              if p.is_file() and p != directory / 'SHA256SUMS'}
    if any(p.is_symlink() for p in directory.rglob('*')):
        raise ValueError('Unexpected symlink in the kit')
    if not seen or seen != actual:
        raise ValueError('Unexpected or missing files. Extract into an empty directory.')
    return (directory / 'SOURCE-REVISION').read_text().strip()


def runtime_files(runtime, meta, revision):
    import runpy
    binder = Path(__file__).resolve().parent / 'device-launch/bind-candidate.py'
    return runpy.run_path(str(binder))['paired_files'](runtime, meta, revision)


def inspect_core(root, runtime):
    revision = verify(root)
    with tarfile.open(root / 'host/yudi-host-runtime-linux-arm64.tar.gz') as archive:
        if any(not (f.isdir() or f.isfile()) for f in archive):
            raise ValueError('Unexpected file type in host bundle')
        archive.extractall(runtime, filter='data')
    if not re.fullmatch('[0-9a-f]{40}', revision) or (runtime / 'SOURCE-REVISION').read_text().strip() != revision:
        raise ValueError('Host revision mismatch')
    guest = root / 'guest/release'
    meta = json.loads((guest / 'MANIFEST.json').read_text())
    for file, field in [(guest / 'yudi-payload.img', 'hostdisk_payload_sha256'),
                        (root / 'guest/XnuCpuMetal-arm64e.bundle.tar.gz', 'bundle_archive_sha256')]:
        if sha(file) != meta[field]:
            raise ValueError(f'Guest component mismatch: {file.name}')
    for name in runtime_files(runtime, meta, revision):
        if not name.startswith('guest/') and not (runtime / name).is_file():
            raise ValueError('Missing runtime input: ' + name)
    print('Graphics and app kit verified', revision, meta.get('graphics', 'legacy'))
    return revision


def stage_network(kit, runtime, policy):
    """No networking by default. Keep auto in the release so the NIC can follow Android."""
    if policy:
        if policy == 'auto':
            dns = 'auto'
            if 'YUDI_AUTO_DNS_V1' not in (kit / 'network/runtime.sh').read_text():
                raise ValueError('Automatic DNS needs a matching network package')
        else:
            dns = ipaddress.IPv4Address(policy)
            if (dns.is_multicast or dns.is_unspecified or dns.is_loopback or dns.is_link_local
                    or dns.is_reserved or dns in ipaddress.ip_network('192.168.77.0/24')):
                raise ValueError('Choose a reachable external IPv4 DNS server')
        network = runtime / 'network'
        shutil.copytree(kit / 'network', network)
        (network / 'dns').write_text(str(dns) + '\n')
        for name in ('xnu-net', 'ld-linux-aarch64.so.1', 'runtime.sh'):
            (network / name).chmod(0o700)


def prepare(args):
    base = Path(__file__).resolve().parent
    kit = args.kit.resolve()
    with tempfile.TemporaryDirectory() as temp:
        runtime = Path(temp) / 'runtime'
        runtime.mkdir(mode=0o700)
        rev = inspect_core(kit, runtime)
        if args.core_only:
            return
        modules = kit / 'modules'
        kernel = kit / 'kernel'
        info = json.loads((kernel / 'kernel.json').read_text())
        versions = json.loads((kit / 'REVISIONS.json').read_text())
        if (runtime/'GRAPHICS').exists() and not all(versions[k] == rev for k in ('installer', 'components', 'modules', 'kernel')):
            raise ValueError('B13 requires one revision for installer, modules, guest kernel and graphics')
        # Check the module itself. A legacy kit must never inherit B13's
        # scanout-only ioctl surface when rebuilding from shared assets.
        scanout_only = b'yudi_profile=b13\0' in (modules / 'yudi_dma16.ko').read_bytes()
        if scanout_only != (runtime / 'GRAPHICS').exists():
            raise ValueError('DMA16 module and graphics profile do not match')
        import runpy
        profile = info.get('memory_profile', 'contiguous')
        verify_memory = runpy.run_path(str(base / 'device-launch/bind-candidate.py'))['check_memory_profile']
        verify_memory(profile, scanout_only, modules / 'xnu.ko',
                      kernel / 'kernel-k27.macho' if profile != 'contiguous' else None,
                      dma=modules / 'yudi_dma16.ko',
                      renderer=runtime / 'lib/libxnu_m2v.so' if scanout_only else None)
        for part, folder in [('modules', modules), ('kernel', kernel)]:
            if (folder / 'SOURCE-REVISION').read_text().strip() != versions[part]:
                raise ValueError(f'Unexpected source revision for {part}')
        if (versions['components'] != rev or info['source'] != versions['kernel'] or
                len(info['drivers']) != len(DRIVERS) or set(info['drivers']) != DRIVERS or
                (modules / 'KERNEL-REVISION').read_text().strip() != versions['fki']):
            raise ValueError('Inconsistent build metadata')
        missing = FKI_SERVICES.difference((modules / 'xnu.ko.versions').read_text().split())
        if missing:
            raise ValueError('Missing disk or Ethernet imports: ' + ', '.join(sorted(missing)))
        exports = {line.split()[1]: line.split()[0].lower()
                   for line in (modules / 'Module.symvers').read_text().splitlines() if line.strip()}
        for row in (modules / 'peers.versions').read_text().splitlines():
            crc, symbol = row.split()
            if symbol in exports:
                raise ValueError('Conflicting kernel export ' + symbol)
            exports[symbol] = crc.lower()
        count = 0
        for name in ('xnu', 'yudi_dma16', 'yudi_scanout'):
            rows = (modules / (name + '.ko.versions')).read_text().splitlines()
            if not rows:
                raise ValueError('Missing module symbol versions: ' + name)
            for row in rows:
                crc, symbol = row.split()
                if exports.get(symbol) != crc.lower():
                    raise ValueError(f'Android kernel ABI mismatch: {name} / {symbol}')
                count += 1
        print('FKI modules and guest build metadata verified, ABI entries:', count)
        if args.check:
            return
        if args.disk_image:
            if any((args.root_uuid, args.boot_uuid, args.preboot_uuid)):
                raise ValueError('Choose --disk-image or explicit UUIDs, not both')
            # Keep the verified kit free of generated __pycache__ files.
            sys.dont_write_bytecode = True
            from disk_layout import read_layout
            layout = read_layout(args.disk_image, args.disk_bytes)
            args.root_uuid = layout['root_uuid']
            args.boot_uuid = layout['boot_uuid']
            args.preboot_uuid = layout['preboot_uuid']
            print('Matched a single System/Data volume group in the local image')
        for key in ('output', 'firmware', 'disk', 'disk_inode', 'disk_bytes', 'root_uuid', 'boot_uuid'):
            if not getattr(args, key):
                raise ValueError('Missing --' + key.replace('_', '-'))
        if args.output.exists() or args.output.resolve().is_relative_to(kit):
            raise ValueError('Choose a new output directory outside the kit')
        for sub, src, files in [
            ('modules', modules, ['xnu.ko', 'yudi_dma16.ko', 'yudi_scanout.ko']),
            ('guest', kit / 'guest/release', ['MANIFEST.json', 'guest-install.sh', 'yudi-payload.img']),
            ('firmware', args.firmware, ['kc.bin', 'trustcache.bin', 'trustcache-manifest.json']),
        ]:
            (runtime / sub).mkdir()
            for name in files:
                shutil.copyfile(src / name, runtime / sub / name)
        (runtime/'INSTALLER-REVISION').write_text(versions['installer'] + '\n')
        (runtime/'MACOS-BUILD').write_text('26B123\n')
        stage_network(kit, runtime, args.network_dns)
        paired = runtime_files(runtime, json.loads((runtime/'guest/MANIFEST.json').read_text()), rev)
        manifest = dict(kc=dict(kc_sha256=info['result_sha256'], memory_profile=profile), graphics_source=rev,
                        android_module_sha256={f.name: sha(f) for f in modules.glob('*.ko')},
                        paired_runtime_sha256={f: sha(runtime / f) for f in paired})
        report = Path(temp) / 'manifest.json'
        report.write_text(json.dumps(manifest, indent=2))
        subprocess.run([sys.executable, '-B', base / 'device-launch/bind-candidate.py', runtime, report,
                        '--disk', args.disk, '--disk-inode', str(args.disk_inode),
                        '--disk-bytes', str(args.disk_bytes), '--consumer', args.consumer,
                        '--root-uuid', args.root_uuid, '--boot-uuid', args.boot_uuid,
                        '--preboot-uuid', args.preboot_uuid or args.boot_uuid], check=True)
        subprocess.run(['sh', runtime / 'start.sh', '--check'], check=True)
        digest = sha(runtime / 'start.sh')
        name = 'kit-' + digest[:16]
        selection = f'revision={name}\nlauncher_sha256={digest}\n'
        verify_selection(kit, runtime, Path(temp), name, selection)
        args.output.mkdir(mode=0o700)
        with tarfile.open(args.output / (name + '.tar.gz'), 'x:gz') as archive:
            archive.add(runtime, arcname='.', filter=android_owner)
        config = args.output / 'candidate.conf'
        config.write_text(selection)
        config.chmod(0o600)
        print('Prepared', name, 'without activating it')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--kit', type=Path, default=Path(__file__).resolve().parent)
    modes = p.add_mutually_exclusive_group()
    modes.add_argument('--check', action='store_true', help='verify the full kit only')
    modes.add_argument('--core-only', action='store_true', help='verify the graphics and app package only')
    p.add_argument('--firmware', type=Path)
    p.add_argument('--output', type=Path)
    p.add_argument('--disk')
    p.add_argument('--disk-inode', type=int)
    p.add_argument('--disk-bytes', type=int)
    p.add_argument('--disk-image', type=Path, help='Read volume IDs from the same offline raw image transferred to Android')
    p.add_argument('--root-uuid')
    p.add_argument('--boot-uuid')
    p.add_argument('--preboot-uuid')
    p.add_argument('--network-dns', help='Enable xnu0 with Android DNS at launch (auto) or a fixed IPv4 resolver')
    p.add_argument('--consumer', default='com.anland.consumer')
    try:
        prepare(p.parse_args())
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError, tarfile.TarError, zipfile.BadZipFile) as e:
        p.error(str(e))
