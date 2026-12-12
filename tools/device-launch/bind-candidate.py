#!/usr/bin/env python3
"""Bind an unpacked yudi host runtime to one offline build and one work disk."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re


def digest(path):
    with path.open('rb') as stream:
        h = sha256()
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(block)
        return h.hexdigest()


def bind(root, inputs, disk_inode, disk_bytes):
    if disk_inode <= 0 or disk_bytes <= 0 or disk_bytes % 512:
        raise ValueError('Invalid test disk identity')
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
    for name in ('bin/display-bridge', 'bin/vgpu-daemon-m2v-fence', 'lib/libvirglrenderer.so.1',
                 'lib/ld-linux-aarch64.so.1', 'guest/MANIFEST.json', 'guest/guest-install.sh'):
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
    # An archive may still contain a legacy probe. Render from the checked
    # out template, and fail before writing if its layout changes.
    for field, value in (
        ('phase=preconditions', 'here=$(cd "$(dirname "$0")" && pwd)\nphase=preconditions'),
        ('/data/local/tmp/yudi-commit-rollout-20261206/firmware', '"$here/firmware"'),
        ('/data/local/tmp/yudi-redeploy-20261207/xnu.ko', '"$here/modules/xnu.ko"'),
        ('923406 50000000000', f'{disk_inode} {disk_bytes}'),
        ('hostdisk="$s/desktop-zero/m2v.img"', 'hostdisk="$here/guest/yudi-payload.img"'),
    ):
        if field not in probe:
            raise ValueError('Missing boot probe field: ' + field)
        probe = probe.replace(field, value)
    for name in ('firmware/kc.bin', 'firmware/trustcache.bin', 'modules/xnu.ko'):
        probe, count = re.subn(r'(?m)^(test .*sha256sum .*' + re.escape(Path(name).name)
                               + r'.* = )[a-f0-9]{64} ', lambda m: m[1] + required[name] + ' ', probe)
        if count != 1:
            raise ValueError('Unknown boot probe template: ' + name)
    if 'yudi-commit-rollout-' in probe or 'yudi-shared-copy-only=1' not in probe:
        raise ValueError('Unknown boot probe layout')
    if 'hostdisk="$here/guest/yudi-payload.img" hostdisk_rw=0' not in probe:
        raise ValueError('The guest payload must be read-only')
    guest = root / 'guest'
    release = json.loads((guest / 'MANIFEST.json').read_text())
    if digest(guest / 'yudi-payload.img') != release['hostdisk_payload_sha256']:
        raise ValueError('Mismatched guest payload')
    signed = {b['sha256'] for b in cache['binaries']}
    if not release['guest_code_directories'] or any(b['sha256'] not in signed for b in release['guest_code_directories']):
        raise ValueError('Guest bundle is not paired with this build manifest')
    for key in ['hostdisk_payload_sha256', 'guest_metal_sha256', 'rust_runtime_sha256']:
        if release[key] not in (guest / 'guest-install.sh').read_text():
            raise ValueError('Wrong guest installer')
    (root / 'host-runtime.sh').write_bytes((templates / 'host-runtime.sh').read_bytes())
    (root / 'boot-probe.sh').write_text(probe)
    # Zip extraction and some archive hosts lose POSIX executable modes.
    for p in [*root.glob('*.sh'), root / 'bin/display-bridge',
              root / 'bin/vgpu-daemon-m2v-fence', root / 'lib/ld-linux-aarch64.so.1']:
        p.chmod(0o700)
    (root / 'start.sh').rename(root / 'start-main.sh')
    files = sorted(p for p in root.rglob('*') if p.is_file())
    sums = root / 'sha256.installed'
    sums.write_text(''.join(f'{digest(p)}  {p.relative_to(root)}\n' for p in files))
    launcher = '''#!/system/bin/sh
set -eu
here=$(cd "$(dirname "$0")" && pwd)
cd "$here"
test "$(sha256sum sha256.installed | cut -d ' ' -f1)" = @CHECKSUM@
sha256sum -c sha256.installed >/dev/null
if [ "${1:-}" = --check ]; then echo YUDI_RELEASE_VERIFIED; exit 0; fi
export YUDI_MODULES_DIR="$here/modules" YUDI_RUNTIME_DIR="$here"
export VIRGL_FKI_VIDEO_GROUP_FIRST=0
# The old network helper only recognises a different disk. The tested
# candidate supplies its own isolated network during browser validation.
export YUDI_RECOVERED_NETWORK=${YUDI_RECOVERED_NETWORK:-0}
exec /system/bin/sh "$here/start-main.sh" "$@"
'''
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
    args = ap.parse_args()
    bind(args.runtime.resolve(), json.loads(args.manifest.read_text()), args.disk_inode, args.disk_bytes)
