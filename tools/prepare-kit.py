#!/usr/bin/env python3
"""Check the unzipped Actions kit and bind a new release without modifying the tablet."""
import argparse
from contextlib import ExitStack
import hashlib
import ipaddress
import json
from pathlib import Path
import re
import runpy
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
    # Recomputing SHA256SUMS over a partially refreshed installer can hide
    # a stale first-fetch receipt. Compare the inputs shipped in both sets.
    if (directory / 'rec-onboard').exists():
        receipt = directory / 'rec-onboard/onboard.json'
        if not receipt.is_file():
            raise ValueError('Missing first-fetch input receipt')
        data = json.loads(receipt.read_bytes())
        inputs = data.get('inputs') if isinstance(data, dict) else None
        if not isinstance(inputs, dict):
            raise ValueError('Invalid first-fetch input receipt')
        panel = directory / 'rec/tools/boot-menu'
        sources = {'rec-files.py': panel / 'rec-files.py',
                   'rec-files.h': directory / 'rec/tools/installer/network/rec-files.h',
                   'LICENSE': directory / 'rec/LICENSE',
                   'RUN.sha256': directory / 'rec-radio/station/RUN.sha256',
                   'sources/Yudi-Exchange.zip': directory / 'rec-files/Yudi-Exchange.zip'}
        for name in ('onboard/kit.py', 'flow.h', 'owner.h', 'Exchange.command', 'choose.pl', 'README.md'):
            sources[name] = panel / 'files' / name
        for name, path in sources.items():
            if not path.is_file() or sha(path) != inputs.get(name):
                raise ValueError(f'Inconsistent first-fetch input {name}. Rebuild the complete installer.')
    return (directory / 'SOURCE-REVISION').read_text().strip()


def runtime_files(runtime, meta, revision):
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


def stage_rec_wifi(runtime, build):
    """Add only the build's checked runtime, never saved networks or logs."""
    if not build:
        return
    if not (runtime / 'GRAPHICS').is_file() or (runtime / 'GRAPHICS').read_text().strip() != 'b13':
        raise ValueError('Recovery Wi-Fi needs the B13 independent launcher')
    names = set("""auto.sh busybox guest.sh ld-linux-aarch64.so.1 lease.sh libc.so.6 libcrypto.so.3
                   libglib-2.0.so.0 libm.so.6 libnl-3.so.200 libnl-genl-3.so.200 libpcre2-8.so.0
                   libslirp.so.0 link.sh radio.sh wpa_cli wpa_supplicant xnu-net""".split())
    src = build / 'run'
    if src.is_symlink() or {f.name for f in src.iterdir()} != names:
        raise ValueError('Unexpected recovery Wi-Fi file set')
    dst = runtime / 'rec-wifi'
    dst.mkdir(mode=0o700)
    rows = []
    for name in sorted(names):
        f = src / name
        if f.is_symlink() or not f.is_file() or not f.stat().st_size:
            raise ValueError('Invalid recovery Wi-Fi input ' + name)
        target = dst / name
        shutil.copyfile(f, target)
        target.chmod(0o700)
        rows.append(f'{sha(target)}  {name}\n')
    if (build / 'RUN.sha256').read_bytes() != ''.join(rows).encode():
        raise ValueError('Recovery Wi-Fi build checksum mismatch')


def check_scan_module(prior, module, exports):
    def info(f, field):
        return subprocess.check_output(['modinfo','-F',field,f], text=True)
    def versions(f):
        rows = subprocess.check_output(['modprobe','--show-modversions',f], text=True).splitlines()
        return {name:crc.lower() for crc,name in map(str.split,rows)}
    original, actual = versions(prior), versions(module)
    if ('rec_wifi:bool' not in info(module,'parmtype').splitlines()
            or info(module,'vermagic') != info(prior,'vermagic')
            or not original or not original.items() <= actual.items()
            or any(exports.get(name) != crc for name,crc in actual.items())):
        raise ValueError('Scan module does not match the tablet kernel and graphics exports')
    return len(actual)


def embedded_radio(base, kit, profile, exports, *, check_module):
    if profile != 'fki-loans-v1':
        raise ValueError('Embedded REC radio requires a loans kit')
    helper = runpy.run_path(str(base/'boot-menu/rec-radio.py'))
    radio = kit/'rec-radio'
    helper['verify'](radio,kit)
    if check_module:
        count = check_scan_module(kit/'modules/xnu.ko', radio/'modules/xnu.ko', exports)
        print('REC radio verified, module symbols:', count)
    return radio


def stage_scan_probe(base, runtime, pair, radio, baseline, exports, *, kit=None, inputs=None, embedded=None):
    """Research only. Keep verified production graphics, firmware cache and payload."""
    guest, host = pair
    meta = json.loads((guest / 'probe.json').read_text())
    root = base / 'boot-menu/wifi'
    kc, module = guest / 'kc.bin', host / 'xnu.ko'
    if embedded is None:
        headers = list(host.glob('build.*/xnulinux/xnu-ko/scan-abi.h'))
        if len(headers) != 1 or not radio:
            raise ValueError('Need a single matching host build and REC station build')
        station = radio / 'wpa/wpa_supplicant/yudi'
    elif host != embedded/'modules' or radio != embedded/'station':
        raise ValueError('Use one complete matched REC radio')
    ref = sha(root / 'scan-abi.h')
    guest_inputs = [
        *(root/n for n in ('scan-client.c', 'scan-guest.cpp', 'scan-once.cpp',
                           'scan-abi.h', 'scan-client.h', 'wcl-scan.h')),
        *(base.parent/'source/xnulinux/kexts/XnuEthernet'/n
          for n in ('XnuEthernet.cpp', 'XnuEthernet.json')),
        base.parent/'source/xnulinux/xnu-patches/include/linux64.h',
        base.parent/'source/xnulinux/xnu-patches/include/linux64_abi.h',
    ]
    expected = {str(p.relative_to(base.parent)): sha(p) for p in guest_inputs}
    if meta.get('inputs') != expected:
        raise ValueError('REC scan KC was built from different guest inputs')
    stage = 'REC pen + scan offline' if inputs else 'REC scan only'
    if (meta.get('stage') != stage or meta.get('baseline') != baseline
            or meta.get('entries') != 83 or meta.get('kc') != sha(kc) or meta.get('abi') != ref
            or set(meta.get('objects', {})) != {'XnuEthernet.o','scan-once.o','scan-client.o','scan-guest.o'}):
        raise ValueError('Incompatible scan collection, host or station')
    if embedded is None:
        for folder, names in ((station, ('scan-abi.h','scan-run.inc','scan.c','scan.h')),
                              (headers[0].parent, ('scan-abi.h','scan-host.h','scan-slot.h'))):
            for name in names:
                if sha(folder/name) != sha(root/name):
                    raise ValueError('Unmatched REC source ' + name)
        if sha(headers[0].parent/'xnu.ko') != sha(module):
            raise ValueError('REC host module differs from its build')
    for name in ('guest.sh', 'auto.sh', 'lease.sh', 'link.sh', 'radio.sh'):
        if sha(root/name) != sha(runtime/'rec-wifi'/name):
            raise ValueError('Unmatched REC runtime ' + name)
    if (b'/dev/xnu-wifi\0' not in (runtime/'rec-wifi/wpa_supplicant').read_bytes() or
            b'--rec-dns\0' not in (runtime/'rec-wifi/xnu-net').read_bytes()):
        raise ValueError('Not a scan-capable radio and module pair')
    prior = runtime/'modules/xnu.ko'
    count = check_scan_module(prior, module, exports)
    if sha(runtime/'firmware/kc.bin') != baseline:
        raise ValueError('Unexpected original KC')
    if inputs:
        install = runpy.run_path(str(base/'boot-menu/input-pair.py'))['stage']
        install(kit, runtime, guest, inputs, meta)
    shutil.copyfile(kc, runtime/'firmware/kc.bin')
    shutil.copyfile(module, prior)
    if embedded is not None:
        # Match the bytes we will actually bind after copying.
        proof = json.loads((embedded/'radio.json').read_text())['files']
        if sha(prior) != proof['modules/xnu.ko'] or any(
                sha(f) != proof['station/run/'+f.name] for f in (runtime/'rec-wifi').iterdir()):
            raise ValueError('REC radio changed while staging')
    (runtime/'WIFI-ONCE').write_text(ref+'\n')
    print('REC scan pair checked, module symbols:',count)
    return meta['kc']

def recovery_commands(directory, launcher):
    """Ship exactly the matching offline controls, outside the payload and disk."""
    if not re.fullmatch('[0-9a-f]{64}', launcher):
        raise ValueError('Bad launcher digest')
    base = Path(__file__).resolve().parent
    name = 'kit-'+launcher[:16]
    config = directory/'candidate.conf'
    if config.read_text() != f'revision={name}\nlauncher_sha256={launcher}\n':
        raise ValueError('Selection changed before export')
    archive = directory/(name+'.tar.gz')
    if not archive.is_file() or archive.is_symlink():
        raise ValueError('Missing local archive')
    controls = (('stage-kit.sh', 'select-kit.sh') if Path(__file__).name == 'prepare.py' else
                ('device-launch/stage-kit.sh', 'installer/select-kit.sh'))
    hashes = {}
    for rel in controls:
        source = base/rel
        dest = directory/source.name
        with dest.open('xb') as f:
            f.write(source.read_bytes())
        dest.chmod(0o600)
        hashes[dest.name] = sha(dest)
    archive_sha = sha(archive)
    # Keep the verified selection usable even after freeing the transfer archive.
    # This launcher requires the operator to select each state change explicitly.
    entry = directory/'recovery.sh'
    with entry.open('x') as f:
        f.write(f'''#!/system/bin/sh
# Private, work-disk-specific package. No implicit activation or reboot.
set -eu
[ "$#" -le 1 ] || exit 2
cd "$(CDPATH= cd -P "$(dirname "$0")" && pwd)"
verify() {{
    [ -f "$1" ] && [ ! -L "$1" ] && [ "$(sha256sum "$1" | cut -d ' ' -f1)" = "$2" ] ||
        {{ echo "Wrong or missing $1" >&2; exit 1; }}
}}
target={launcher}
verify candidate.conf {sha(config)}
case "${{1:-check}}" in
    check)
        verify select-kit.sh {hashes['select-kit.sh']}
        verify stage-kit.sh {hashes['stage-kit.sh']}
        verify {archive.name} {archive_sha}
        echo "YUDI_REC_TRANSFER_OK {name}"
        exit 0;;
    stage|select|restore) ;;
    *) echo "usage: sh recovery.sh [check|stage|select|restore]" >&2; exit 2;;
esac
[ "$(getprop init.svc.recovery)" = running ] && [ "$(getprop ro.product.device)" = yudi ] &&
    [ "$(getprop twrp.user.0.decrypt)" = 1 ] || {{ echo "Need decrypted yudi recovery" >&2; exit 1; }}
if [ "$1" = stage ]; then
    verify stage-kit.sh {hashes['stage-kit.sh']}
    exec sh ./stage-kit.sh "$PWD" "$target" {archive_sha}
fi
verify select-kit.sh {hashes['select-kit.sh']}
exec sh ./select-kit.sh "$1" "$target"
''')
    entry.chmod(0o600)
    subprocess.run(['sh', entry, 'check'], check=True)


def prepare(args):
    base = Path(__file__).resolve().parent
    kit = args.kit.resolve()
    if getattr(args, 'rec_guest', None) and (
            args.check or args.core_only or args.network_dns or args.rec_scan_pair or args.recovery_wifi):
        raise ValueError('Use --rec-guest only for a full build without separate radio or DNS options')
    if getattr(args, 'rec_inputs', None) and not getattr(args, 'rec_guest', None) and (
            args.core_only or args.check or not args.rec_scan_pair or not args.recovery_wifi):
        raise ValueError('Paired input requires a full build with --recovery-wifi and --rec-scan-pair')
    with tempfile.TemporaryDirectory() as temp, ExitStack() as stack:
        runtime = Path(temp) / 'runtime'
        runtime.mkdir(mode=0o700)
        rev = inspect_core(kit, runtime)
        publish = None
        if any(getattr(args, k, None) for k in ('rec_state','rec_local','save_rec_local')):
            root = base
            if Path(__file__).name == 'prepare.py':
                if base != kit or not (kit/'rec/tools/boot-menu/rec-local.py').is_file():
                    raise ValueError('Use a matched B13 loans installer with REC input support')
                root = kit/'rec/tools'
            configure = runpy.run_path(str(root/'boot-menu/rec-local.py'))['configure']
            validate = runpy.run_path(str(base/'device-launch/bind-candidate.py'))['validate_disk']
            publish = configure(args, kit, stack, validate)
        args.consumer = getattr(args, 'consumer', None) or 'com.anland.consumer'
        inputs = getattr(args, 'rec_inputs', None)
        rec_guest = getattr(args, 'rec_guest', None)
        wlan = getattr(args,'rec_wlan',None)
        files_enabled = getattr(args,'rec_files',False)
        rec_tune = getattr(args, 'rec_tune', False)
        rec_all_cpus = getattr(args, 'rec_all_cpus', False)
        rec_cache = getattr(args, 'rec_cache', None)
        if rec_cache and not rec_tune:
            raise ValueError('--rec-cache requires --rec-tune')
        if rec_all_cpus and not rec_tune:
            raise ValueError('--rec-all-cpus requires --rec-tune')
        if rec_tune and (not inputs or not rec_guest or args.check or args.core_only):
            raise ValueError('--rec-tune requires a full paired recovery build')
        power = getattr(args,'rec_power',None)
        desktop = getattr(args,'rec_desktop_wifi',None)
        switch = getattr(args,'rec_switch',None)
        if switch and (not desktop or not files_enabled or not inputs or args.check or args.core_only):
            raise ValueError('--rec-switch requires desktop Wi-Fi, files and the matching REC inputs')
        if desktop and not power:
            raise ValueError('--rec-desktop-wifi requires --rec-power and its complete wireless pair')
        if power and not wlan:
            raise ValueError('--rec-power requires --rec-wlan with matching diagnostic inputs')
        if files_enabled and not wlan:
            raise ValueError('--rec-files requires --rec-wlan with its paired recovery')
        if wlan and not (rec_guest and inputs and (kit/'rec-wlan').is_dir()):
            raise ValueError('--rec-wlan requires a matching WLAN kit and complete diagnostic inputs')
        embedded = None
        if rec_guest:
            embedded = kit/'rec-radio'
            if not embedded.is_dir():
                raise ValueError('No radio in this kit. Use a matched B13 loans build or separate local inputs.')
            args.rec_scan_pair = (rec_guest, embedded/'modules')
            args.recovery_wifi = embedded/'station'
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
        # Never load verification code outside the checked installer.
        pair_base = base
        # The normal Android path never selects REC or needs the kmod CLI.
        with_files = files_enabled or (args.check and (kit/'rec-files').exists())
        with_wlan = with_files or wlan or (args.check and (kit/'rec-wlan').exists())
        with_radio = with_wlan or embedded is not None or (args.check and (kit/'rec-radio').exists())
        if (with_radio or getattr(args,'rec_scan_pair',None)) and Path(__file__).name == 'prepare.py':
            if base != kit or not (kit/'rec/tools/boot-menu/input-pair.py').is_file():
                raise ValueError('Use the matching B13 loans kit with REC verification inputs')
            pair_base = kit/'rec/tools'
        if with_radio:
            checked = embedded_radio(pair_base, kit, profile, exports, check_module=args.check)
            verify_memory(profile, scanout_only, checked/'modules/xnu.ko',
                          kernel/'kernel-k27.macho', dma=modules/'yudi_dma16.ko',
                          renderer=runtime/'lib/libxnu_m2v.so')
        if with_wlan:
            service = runpy.run_path(str(pair_base/'boot-menu/rec-wlan.py'))
            host = service['verify'](kit/'rec-wlan',kit)
            writer = kit/'rec-wlan/xnu.ko'
            count = check_scan_module(modules/'xnu.ko',writer,exports)
            verify_memory(profile, scanout_only, writer, kernel/'kernel-k27.macho',
                          dma=modules/'yudi_dma16.ko', renderer=runtime/'lib/libxnu_m2v.so')
            print('REC WLAN host verified, module symbols:',count)
        if with_files:
            file_api = runpy.run_path(str(pair_base/'boot-menu/rec-files.py'))
            files = file_api['verify'](kit)
            bundled_client = file_api['has_client'](files['finder'])
            if bundled_client and (not (kit/'rec-onboard').is_dir() or (not args.check and not desktop)):
                raise ValueError('Bundled Wi-Fi client requires first fetch and --rec-desktop-wifi')
            print('REC file station and Finder helper verified')
            if (kit/'rec-onboard').exists():
                runpy.run_path(str(pair_base/'boot-menu/files/onboard/kit.py'))['verify'](kit)
        if power:
            power_api = runpy.run_path(str(pair_base/'boot-menu/power-wake/pair.py'))
            if args.check:
                power_api['verify'](kit,power)
                if desktop:
                    power_api['desktop_pair'](*desktop)
        if args.check:
            return
        if args.disk_image:
            if any((args.root_uuid, args.boot_uuid, args.preboot_uuid)):
                raise ValueError('Choose --disk-image or explicit UUIDs, not both')
            # Keep the verified kit free of generated __pycache__ files.
            sys.dont_write_bytecode = True
            read_layout = runpy.run_path(str(base/"disk_layout.py"))["read_layout"]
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
        stage_rec_wifi(runtime, getattr(args, 'recovery_wifi', None))
        if getattr(args, 'rec_scan_pair', None):
            if args.network_dns or profile != 'fki-loans-v1':
                raise ValueError('Scan probe is restricted to dedicated REC loans kits')
            info['result_sha256'] = stage_scan_probe(pair_base, runtime, args.rec_scan_pair,
                args.recovery_wifi, info['result_sha256'], exports, kit=kit, inputs=inputs, embedded=embedded)
        if wlan:
            info['result_sha256'] = service['stage'](kit,runtime,wlan,inputs[2],host,info['result_sha256'])
        if inputs:
            if files_enabled:
                file_api['stage'](kit,runtime,True)
                if b'/system/bin/yudi-files/yudi-file-first' in (runtime/'REC-INPUT.sha256').read_bytes():
                    api = runpy.run_path(str(pair_base/'boot-menu/files/onboard/kit.py'))
                    first = api['verify'](kit)
                    ram = (runtime/'REC-INPUT.sha256').read_text().splitlines()
                    if not all(digest+'  /'+key in ram for key,digest in first['ram'].items()):
                        raise ValueError('First fetch controller does not match this recovery')
            elif b'/system/bin/yudi-files/' in (runtime/'REC-INPUT.sha256').read_bytes():
                raise ValueError('File menu recovery requires --rec-wlan and --rec-files')
        if power:
            info['result_sha256'] = power_api['stage'](kit,runtime,power,info['result_sha256'],desktop)
        if files_enabled and bundled_client:
            receipt = json.loads((runtime/'REC-INPUT.json').read_text())
            ram = {name:h for h,name in (row.split('  /',1) for row in
                                        (runtime/'REC-INPUT.sha256').read_text().splitlines())}
            hashes = {n:sha(runtime/n) for n in ('firmware/kc.bin','rec-wifi/guest.sh','rec-wifi/xnu-net')}
            file_api['binding'](receipt, hashes, ram)
        if inputs:
            runpy.run_path(str(pair_base/'boot-menu/wifi/switch/menu/release.py'))['stage'](runtime,switch)
        paired = runtime_files(runtime, json.loads((runtime/'guest/MANIFEST.json').read_text()), rev)
        manifest = dict(kc=dict(kc_sha256=info['result_sha256'], memory_profile=profile), graphics_source=rev,
                        android_module_sha256={f.name: sha(f) for f in modules.glob('*.ko')},
                        paired_runtime_sha256={f: sha(runtime / f) for f in paired})
        if getattr(args, 'rec_scan_pair', None):
            manifest['android_module_sha256']['xnu.ko'] = (host['files']['xnu.ko'] if wlan else
                sha(args.rec_scan_pair[1] / 'xnu.ko'))
        if rec_tune:
            manifest['rec_tune'] = True
            if rec_all_cpus:
                manifest['rec_all_cpus'] = True
            if rec_cache:
                stage_memory = runpy.run_path(str(pair_base/'boot-menu/rec-memory.py'))['stage_account']
                manifest['rec_account_sha256'] = stage_memory(runtime, rec_cache, pair_base.parent, sha)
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
        if inputs:
            recovery_commands(args.output, digest)
        if publish:
            publish()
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
    p.add_argument('--recovery-wifi', type=Path, help='Opt in to the local recovery radio build (no network saved)')
    p.add_argument('--rec-guest', type=Path, metavar='KC_DIR',
                   help='Use the embedded independent-boot radio with a matching local diagnostic KC')
    p.add_argument('--rec-tune', action='store_true',
                   help='Use measured boot size and cooperative scheduling for the paired REC desktop')
    p.add_argument('--rec-all-cpus', action='store_true',
                   help='Opt in to eight shared vCPUs on the tuned REC desktop only')
    p.add_argument('--rec-cache', type=Path, metavar='BUILD',
                   help='Measure startup and advise release of verified B13 debug pages once per REC launch')
    p.add_argument('--rec-files', action='store_true',
                   help='Bind a single-file recovery to the optional WLAN experiment')
    p.add_argument('--rec-switch',type=Path,metavar='DIR',
                   help='Pair the two-choice OrangeFox menu with its verified station')
    p.add_argument('--rec-desktop-wifi', nargs=2, type=Path, metavar=('WCL_DIR','CLIENT_DIR'),
                   help='Experimental explicit Wi-Fi confirmation. Verify the Mac client separately. Does not install it.')
    p.add_argument('--rec-power', type=Path, metavar='PAIR_DIR',
                   help='Experimental battery status. Requires the WIFI-15 host, guest and a matched power pair.')
    p.add_argument('--rec-wlan', type=Path, metavar='ROUTE_KC_DIR',
                   help='Experimental WLAN guest with the embedded route host. Requires a complete REC pair.')
    p.add_argument('--rec-scan-pair', nargs=2, type=Path, metavar=('KC_DIR','MODULE_DIR'),
                   help='One-shot REC scan research only. Needs matched local KC, module and station builds.')
    p.add_argument('--rec-inputs', nargs=4, type=Path, metavar=('BRIDGE', 'IMAGE', 'PEN_LINK', 'SCAN_ONLY'),
                   help='Bind the matching REC input stack to a combined pen + scan KC (local experiment)')
    p.add_argument('--network-dns', help='Enable xnu0 with Android DNS at launch (auto) or a fixed IPv4 resolver')
    p.add_argument('--consumer')
    p.add_argument('--rec-state', type=Path, help='Read disk and app identity from a confirmed original installation')
    p.add_argument('--save-rec-local', type=Path, help='Keep checked joint inputs in a new private directory')
    p.add_argument('--rec-local', type=Path, help='Reuse the private joint inputs with this exact installer')
    try:
        prepare(p.parse_args())
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError, tarfile.TarError, zipfile.BadZipFile) as e:
        p.error(str(e))
