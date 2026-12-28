#!/usr/bin/env python3
"""Bind an unpacked yudi host runtime to one offline build and one work disk."""
import argparse
from hashlib import sha256
import json
import mmap
from pathlib import Path
import re
from uuid import UUID


def digest(path):
    with path.open('rb') as stream:
        h = sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
        return h.hexdigest()


CONSUMERS = ('com.anland.consumer', 'com.anland.consumer.yudisafefence')


# A bare --check verifies the archive without requiring recovery to be running.
# The UI's --check recovery and the real launch must both match the live system.
REC_INPUT_CHECK = '''if [ "$#" != 1 ] || [ "$1" != --check ]; then
    if [ "$#" != 2 ] || [ "$2" != recovery ] || [ "$(getprop init.svc.recovery)" != running ]; then
        echo YUDI_REC_INPUT_REQUIRES_RECOVERY >&2
        exit 1
    fi
    sha256sum -c REC-INPUT.sha256 >/dev/null || {
        echo YUDI_REC_INPUT_MISMATCH >&2
        exit 1
    }
fi
'''


def paired_files(root, release, revision):
    common = ['bin/display-bridge', 'lib/ld-linux-aarch64.so.1', 'guest/MANIFEST.json', 'guest/guest-install.sh']
    marker = root / 'GRAPHICS'
    profile = release.get('graphics', 'legacy')
    legacy = ['bin/vgpu-daemon-m2v-fence', 'lib/libvirglrenderer.so.1']
    direct = ['bin/xm2v-hostcall', 'lib/libxnu_m2v.so']
    if profile == 'legacy':
        if marker.exists() or any((root / name).exists() for name in direct):
            raise ValueError('Direct runtime with legacy guest')
        return common + legacy
    if (profile != 'b13' or not marker.is_file() or marker.read_text().strip() != profile
            or release.get('graphics_source') != revision or any((root / name).exists() for name in legacy)
            or release.get('rust_runtime_sha256') != '' or release.get('vulkan_loader_sha256') is not None):
        raise ValueError('Mixed or unversioned B13 graphics components')
    records = release.get('guest_code_directories', [])
    if (len(records) != 1 or records[0].get('path') != 'Contents/MacOS/XnuCpuMetal'
            or records[0].get('sha256') != release['guest_metal_sha256']):
        raise ValueError('Unexpected B13 guest identity')
    return common + direct + ['GRAPHICS', 'lib/libdisplay_producer.so', 'lib/libvulkan.so.1',
                              'lib/libvulkan_freedreno.so', 'share/freedreno_icd.json']


def check_memory_profile(profile, direct, module, kernel=None, *, dma=None, renderer=None):
    """Require matching build metadata and components before any disk preparation."""
    if profile not in ('contiguous', 'fki-extents-v1', 'fki-loans-v1'):
        raise ValueError('Unknown FKI memory profile')
    split = profile != 'contiguous'
    loans = profile == 'fki-loans-v1'
    if split and not direct:
        raise ValueError('FKI extents require B13')
    marker = b'_linux64_fki_holes_v1\0'
    raw = module.read_bytes()
    fields = [marker, b'parmtype=ram_min_mb:uint\0', b'parmtype=host_guard_mb:uint\0']
    if any((token in raw) != split for token in fields):
        raise ValueError('FKI memory profile and xnu.ko disagree')
    if (b'parmtype=fki_loan:bool\0' in raw) != loans:
        raise ValueError('FKI loan profile and xnu.ko disagree')
    if loans and (kernel is None or dma is None or renderer is None):
        raise ValueError('Incomplete FKI loan components')
    for part, token in ((dma, b'yudi_export_guest_loan\0'), (renderer, b'fki-fence')):
        if part is not None:
            with part.open('rb') as data, mmap.mmap(data.fileno(), 0, access=mmap.ACCESS_READ) as image:
                if (image.find(token) >= 0) != loans:
                    raise ValueError('FKI loan profile and ' + part.name + ' disagree')
    if kernel is not None:
        with kernel.open('rb') as data, mmap.mmap(data.fileno(), 0, access=mmap.ACCESS_READ) as image:
            if (image.find(marker) >= 0) != split:
                raise ValueError('FKI memory profile and guest kernel disagree')
            if (image.find(b'_yudi_guest_loan_kick\0') >= 0) != loans:
                raise ValueError('FKI loan profile and guest kernel disagree')
    return split


def memory_plan(templates, split, loans=False, adjustment=""):
    if not split:
        return ('if [ -n "$single" ]; then ram=4200; else ram=6000; fi\n'
                'set -- "ram_mb=$ram"')
    desktop = '\nif [ -z "$single" ]; then set -- "$@" fki_loan=1; fi' if loans else ''
    return ((templates / 'fki-budget.sh').read_text() +
            'yudi_fki_budget "$1" /proc /sys/module/fki/parameters || fail "FKI memory preflight"\n'
            + adjustment + 'set -- "ram_mb=$ram" "ram_min_mb=$ram_min" "host_guard_mb=$host_guard"' + desktop)


def validate_disk(disk_inode, disk_bytes, *, disk, root_uuid, boot_uuid, preboot_uuid, consumer):
    if not re.fullmatch(r'/data/local/tmp/(?:[a-zA-Z0-9_-][a-zA-Z0-9._-]*/)+[a-zA-Z0-9_-][a-zA-Z0-9._-]*[.](?:img|raw)', disk):
        raise ValueError('Invalid work disk path')
    if disk == '/data/local/tmp/xnu/mac2.img' or consumer not in CONSUMERS:
        raise ValueError('Protected disk or unsupported consumer')
    uuids = [UUID(x) for x in (root_uuid, boot_uuid, preboot_uuid or boot_uuid)]
    if not all(x.int for x in uuids):
        raise ValueError('Empty volume UUID')
    if disk_inode <= 0 or disk_bytes <= 0 or disk_bytes % 512:
        raise ValueError('Invalid test disk identity')
    return uuids


def bind(root, inputs, disk_inode, disk_bytes, *, disk, root_uuid, boot_uuid,
         preboot_uuid=None, consumer=CONSUMERS[0]):
    uuids = validate_disk(disk_inode, disk_bytes, disk=disk, root_uuid=root_uuid,
                          boot_uuid=boot_uuid, preboot_uuid=preboot_uuid, consumer=consumer)
    if (root / 'start-main.sh').exists() or (root / 'sha256.installed').exists():
        raise ValueError('Use an unpacked runtime, not a bound release')
    for p in root.rglob('*'):
        if p.is_symlink() or not (p.is_file() or p.is_dir()):
            raise ValueError(f'Expected a clean archive with regular files: {p.name}')
    if set(inputs['android_module_sha256']) != {'xnu.ko', 'yudi_dma16.ko', 'yudi_scanout.ko'}:
        raise ValueError('Incomplete module identity')
    firmware = root / 'firmware'
    cache = json.loads((firmware / 'trustcache-manifest.json').read_text())
    required = {'firmware/kc.bin': inputs['kc']['kc_sha256'],
                'firmware/trustcache.bin': cache['trustcache_sha256']}
    required.update({'modules/' + k: v for k, v in inputs['android_module_sha256'].items()})
    release = json.loads((root / 'guest/MANIFEST.json').read_text())
    direct = release.get('graphics') == 'b13'
    for name in paired_files(root, release, inputs['graphics_source']):
        required[name] = inputs['paired_runtime_sha256'][name]
    if (root / 'SOURCE-REVISION').read_text().strip() != inputs['graphics_source']:
        raise ValueError('Unexpected graphics revision')
    for name, expected in required.items():
        if digest(root / name) != expected:
            raise ValueError('Mismatched component: ' + name)
    for name in ['start.sh', 'run-startup-worker.sh', 'bridge-runtime.sh',
                 'capture-startup-kernel.sh', 'watch-iosurface-import.sh', 'pool-watch.sh']:
        if not (root / name).is_file():
            raise ValueError('Missing ' + name)
    templates = Path(__file__).parent
    probe = (templates / 'boot-probe.sh').read_text()
    profile = inputs['kc'].get('memory_profile', 'contiguous')
    split = check_memory_profile(profile, direct, root / 'modules/xnu.ko', firmware / 'kc.bin',
                                 dma=root / 'modules/yudi_dma16.ko',
                                 renderer=root / 'lib/libxnu_m2v.so' if direct else None)
    # The family receipt is the only reviewed native station contract. Older
    # projections retain the host radio and ordinary Ethernet transport.
    if (root / 'WIFI-ONCE').is_file() and (root / 'REC-INPUT.json').is_file():
        pin = templates.parent/'boot-menu/wifi/desktop/family.lock.json'
        if not pin.is_file():
            pin = templates.parent/'rec/tools/boot-menu/wifi/desktop/family.lock.json'
        desktop = json.loads((root/'REC-INPUT.json').read_text()).get('desktop', {})
        if desktop.get('schema') == 'desktop-family-v1':
            lock = json.loads(pin.read_text())
            flags = 'set -- "$@" rec_wifi=1'
            if (not direct or required['firmware/kc.bin'] != lock['kc_sha256']
                    or not all(desktop.get(k)==v for k,v in lock.items())
                    or probe.count(flags) != 1):
                raise ValueError('Unpaired native station')
            probe = probe.replace(flags, flags + ' rec_wifi_native=1')
    tune = inputs.get('rec_tune', False)
    all_cpus = inputs.get('rec_all_cpus', False)
    if type(all_cpus) is not bool or (all_cpus and not tune):
        raise ValueError('All CPUs require a tuned REC build')
    account = inputs.get('rec_account_sha256')
    meter = root / 'bin/yudi-rec-mem'
    if account is not None or meter.exists():
        if not tune or not meter.is_file() or digest(meter) != account:
            raise ValueError('Unpaired REC memory helper')
    main = (templates / 'start.sh').read_text()
    adjustment = ''
    if tune:
        if (tune is not True or not direct or not split or profile != 'fki-loans-v1' or
                not (root / 'REC-INPUT.sha256').is_file()):
            raise ValueError('Tuning needs a paired B13 REC release with FKI loans')
        import runpy
        helper = templates.parent / 'boot-menu/rec-memory.py'
        if not helper.is_file():
            helper = templates.parent / 'rec/tools/boot-menu/rec-memory.py'
        rec = runpy.run_path(str(helper))
        adjustment = rec['desktop_adjustment'](root, probe)
        if all_cpus:
            probe = rec['all_cpu_probe'](root, probe)
        if account:
            main, probe = rec['account_hooks'](main, probe)
    fields = {
        'MEMORY_PLAN': memory_plan(templates, split, profile == 'fki-loans-v1', adjustment),
        'WORK_DISK': disk, 'DISK_ID': f'{disk_inode} {disk_bytes}',
        'KC_SHA': required['firmware/kc.bin'],
        'CACHE_SHA': required['firmware/trustcache.bin'],
        'MODULE_SHA': required['modules/xnu.ko'],
        'ROOT_UUID': str(uuids[0]).upper(), 'BOOT_UUID': str(uuids[1]).upper(),
        'PREBOOT_UUID': str(uuids[2]).upper(),
    }
    for key, value in fields.items():
        token = '@' + key + '@'
        if probe.count(token) != 1:
            raise ValueError('Unknown boot probe template: ' + key)
        probe = probe.replace(token, value)
    if 'yudi-commit-rollout-' in probe or 'yudi-shared-copy-only=1' not in probe:
        raise ValueError('Unknown boot probe layout')
    if 'hostdisk="$s/yudi-payload.img" hostdisk_rw=0' not in probe:
        raise ValueError('The guest payload must be read-only')
    guest = root / 'guest'
    if digest(guest / 'yudi-payload.img') != release['hostdisk_payload_sha256']:
        raise ValueError('Mismatched guest payload')
    signed = {b['sha256'] for b in cache['binaries']}
    if not release['guest_code_directories'] or any(b['sha256'] not in signed for b in release['guest_code_directories']):
        raise ValueError('Guest bundle is not paired with this build manifest')
    keys = ['hostdisk_payload_sha256', 'guest_metal_sha256']
    if not direct:
        keys.append('rust_runtime_sha256')
    elif 'M2V_SHA256=\n' not in (guest / 'guest-install.sh').read_text():
        raise ValueError('B13 needs the single-plugin installer')
    for key in keys:
        if release[key] not in (guest / 'guest-install.sh').read_text():
            raise ValueError('Wrong guest installer')
    # The pinned early host archive included a network helper tied to a
    # different tablet disk. Do not ship or run it in a bound installation.
    (root / 'start-network.sh').unlink(missing_ok=True)
    (root / 'start.sh').write_text(main)
    for file in ['host-runtime.sh', 'bridge-runtime.sh',
                 'capture-startup-kernel.sh', 'watch-iosurface-import.sh', 'pool-watch.sh']:
        (root / file).write_bytes((templates / file).read_bytes())
    (root / 'boot-probe.sh').write_text(probe)
    # Zip extraction and some archive hosts lose POSIX executable modes.
    for p in [*root.glob('*.sh'), root / 'bin/display-bridge',
              root / ('bin/xm2v-hostcall' if direct else 'bin/vgpu-daemon-m2v-fence'), root / 'lib/ld-linux-aarch64.so.1']:
        p.chmod(0o700)
    (root / 'start.sh').rename(root / 'start-main.sh')
    (root / 'WORK-DISK').write_text(disk + '\n')
    files = sorted(p for p in root.rglob('*') if p.is_file())
    sums = root / 'sha256.installed'
    sums.write_text(''.join(f'{digest(p)}  {p.relative_to(root)}\n' for p in files))
    launcher = '''#!/system/bin/sh
set -eu
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
test "$(sha256sum sha256.installed | cut -d ' ' -f1)" = @CHECKSUM@
sha256sum -c sha256.installed >/dev/null
@PREFLIGHT@if [ "${1:-}" = --check ]; then echo YUDI_RELEASE_VERIFIED; exit 0; fi
export YUDI_MODULES_DIR="$here/modules" YUDI_RUNTIME_DIR="$here"
umask 077
export YUDI_STATE_DIR=@WORK_DISK@.yudi
if [ ! -e "$YUDI_STATE_DIR" ]; then mkdir -m 700 "$YUDI_STATE_DIR"; fi
test "$(readlink -f "$YUDI_STATE_DIR")" = "$YUDI_STATE_DIR"
test "$(stat -c '%u:%g:%a' "$YUDI_STATE_DIR")" = 0:0:700
export YUDI_WORK_DISK=@WORK_DISK@ YUDI_CONSUMER=@CONSUMER@
export VIRGL_FKI_VIDEO_GROUP_FIRST=0
exec /system/bin/sh "$here/start-main.sh" "$@"
'''
    # Keep integrity-only checks usable during staging, even with a running guest.
    # Re-read MemFree at boot. Never use the early sample as an allocation ticket.
    preflight = '''if [ "${1:-}" = --check ]; then
    if [ "${2:-}" = recovery ]; then
        sh "$here/boot-probe.sh" desktop --check-host
        echo YUDI_RECOVERY_READY=1
    elif [ "${2:-}" = host ]; then
        sh "$here/boot-probe.sh" desktop --check-host
        echo YUDI_HOST_READY consumer=@CONSUMER@
        echo "YUDI_FOX_SESSION=zero-diag-fox-$(cat /proc/sys/kernel/random/boot_id)"
    elif [ "$#" -gt 1 ]; then
        sh "$here/boot-probe.sh" "$2" --check-memory
    fi
else
    sh "$here/boot-probe.sh" desktop --check-memory
    if [ "${YUDI_FOX_ONCE:-}" = 1 ] && [ "$#" = 0 ]; then
        boot=$(cat /proc/sys/kernel/random/boot_id)
        test -n "$boot"
        set -- "zero-diag-fox-$boot" observe
        unset YUDI_FOX_ONCE
    fi
fi
''' if split else ''
    if (root / 'REC-INPUT.sha256').is_file():
        if not split or not (root / 'WIFI-ONCE').is_file() or not (root / 'REC-INPUT.json').is_file():
            raise ValueError('Unpaired recovery input configuration')
        preflight = REC_INPUT_CHECK + preflight
    if tune:
        preflight += 'if [ "${2:-}" = recovery ]; then export YUDI_M2V_TUNE=coop; fi\n'
    launcher = launcher.replace('@PREFLIGHT@', preflight)
    launcher = launcher.replace('@WORK_DISK@', disk).replace('@CONSUMER@', consumer)
    start = root / 'start.sh'
    start.write_text(launcher.replace('@CHECKSUM@', digest(sums)))
    start.chmod(0o700)
    print('Launcher SHA-256', digest(start))


if __name__ == '__main__':
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument('runtime', type=Path)
    ap.add_argument('manifest', type=Path)
    ap.add_argument('--disk-inode', type=int, required=True)
    ap.add_argument('--disk-bytes', type=int, required=True)
    ap.add_argument('--disk', required=True)
    ap.add_argument('--root-uuid', required=True)
    ap.add_argument('--boot-uuid', required=True)
    ap.add_argument('--preboot-uuid', help='defaults to boot UUID')
    ap.add_argument('--consumer', choices=CONSUMERS, default=CONSUMERS[0])
    args = ap.parse_args()
    bind(args.runtime.resolve(), json.loads(args.manifest.read_text()), args.disk_inode, args.disk_bytes,
         disk=args.disk, root_uuid=args.root_uuid, boot_uuid=args.boot_uuid,
         preboot_uuid=args.preboot_uuid, consumer=args.consumer)
