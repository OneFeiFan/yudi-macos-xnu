#!/usr/bin/env python3
"""Local installer for an extracted yudi Actions kit. No partition writes."""
import argparse
import fcntl
import gzip
import ipaddress
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile

sys.dont_write_bytecode = True
KIT = Path(__file__).resolve().parent
PY = [sys.executable, '-B']
APP = 'com.anland.consumer'
LEGACY = APP + '.yudisafefence'
ROOT = '/data/adb/yudi-macos'
MODULE = '/data/adb/modules/yudi.macos.launcher/launch.sh'
IDLE = 'for m in xnu yudi_dma16 yudi_scanout; do test ! -d /sys/module/$m || { echo "busy: $m" >&2; exit 1; }; done'


def need(ok, message):
    if not ok:
        raise ValueError(message)


def release_pages(stream, offset, size):
    # Tell WSL/Linux we have finished streaming this part of a large input.
    if hasattr(os, 'posix_fadvise') and size:
        try:
            os.posix_fadvise(stream.fileno(), offset, size, os.POSIX_FADV_DONTNEED)
        except OSError:
            pass  # Filesystem may not implement cache hints.


def sha(file):
    h = hashlib.sha256()
    with file.open('rb') as stream:
        large = os.fstat(stream.fileno()).st_size > (256 << 20)
        start = 0
        for block in iter(lambda: stream.read(4 << 20), b''):
            h.update(block)
            if large and stream.tell() - start >= 64 << 20:
                release_pages(stream, start, stream.tell() - start)
                start = stream.tell()
        if large:
            release_pages(stream, start, stream.tell() - start)
    return h.hexdigest()


def private(folder):
    need(not folder.is_symlink() and not folder.resolve().is_relative_to(KIT), 'Use a private directory outside the kit')
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = folder.stat()
    need(info.st_uid == os.getuid() and not info.st_mode & 0o077,
         f'Use a private Linux directory (0700) for {folder}')


def replace(path, text):
    with tempfile.NamedTemporaryFile(dir=path.parent, mode='w', delete=False) as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    os.replace(f.name, path)


def run(cmd, **kwargs):
    return subprocess.run(cmd, check=True, **kwargs)


def tool(name):
    exe = shutil.which(name)
    need(exe, f'Missing tool: {name}')
    return exe


def sign(state):
    # The key stays on this computer. A missing half of the pair is a recovery
    # error, never a reason to silently rotate the app identity.
    signer = tool('apksigner')
    files = list((KIT / 'anland').glob('*.apk'))
    need(len(files) == 1, 'Expected one APK')
    keys = state/'identity'
    if not keys.exists():
        need(not (state/'anland.apk').exists(), 'Restore your original identity directory')
        with tempfile.TemporaryDirectory(dir=state) as tmp:
            stage = Path(tmp)/'identity'
            stage.mkdir(mode=0o700)
            (stage/'pass').write_text(secrets.token_hex(24) + '\n')
            run([tool('keytool'), '-genkeypair', '-keystore', stage/'anland.p12',
                 '-storetype', 'PKCS12', '-storepass:file', stage/'pass', '-keypass:file', stage/'pass',
                 '-alias', 'yudi', '-keyalg', 'RSA', '-keysize', '3072', '-validity', '10000',
                 '-dname', 'CN=Local yudi Anland', '-noprompt'])
            stage.rename(keys)
    private(keys)
    for file in ('anland.p12', 'pass'):
        f = keys/file
        need(f.is_file() and not f.is_symlink() and not f.stat().st_mode & 0o077,
             'Incomplete or public signing identity. Restore your original private directory.')
    with tempfile.TemporaryDirectory(dir=state) as tmp:
        out = Path(tmp)/'anland.apk'
        run([signer, 'sign', '--ks', keys/'anland.p12', '--ks-key-alias', 'yudi',
             '--ks-pass', 'file:' + str(keys/'pass'), '--out', out, files[0]])
        run([signer, 'verify', '--print-certs', out])
        out.replace(state/'anland.apk')
    print('Verified APK. Back up the complete private identity directory:', keys)
    return state/'anland.apk'


def verify_firmware(src):
    for name in ('trustcache.bin', 'trustcache-manifest.json'):
        need((src/name).is_file(), 'Missing private firmware input: ' + name)
    manifest = json.loads((src/'trustcache-manifest.json').read_text())
    need(sha(src/'trustcache.bin') == manifest['trustcache_sha256'], 'Private firmware checksum mismatch')
    guest = json.loads((KIT/'guest/release/MANIFEST.json').read_text())
    expected = {b['sha256'] for b in guest['guest_code_directories']}
    need(expected and expected <= {b['sha256'] for b in manifest['binaries']},
         'Private firmware does not match the guest in this kit')


def firmware(src, state, stock, offline):
    verify_firmware(src)
    meta = json.loads((KIT/'kernel/kernel.json').read_text())
    directory = state/'firmware'/meta['result_sha256']
    if src.parent == state and src.name.startswith('guest-pair-'):
        directory = directory/sha(src/'trustcache.bin')
    private(directory)
    built = directory/'kc.bin'
    if not built.exists():
        with tempfile.TemporaryDirectory(dir=directory) as tmp:
            cached = src/'kc.bin'
            if cached.is_file() and sha(cached) == meta['result_sha256']:
                shutil.copyfile(cached, Path(tmp)/'kc.bin')
            else:
                if stock is None:
                    stock = src/'kc27-original.bin'
                    if not stock.exists():
                        stock = state/'kc27-original.bin'
                if not stock.is_file():
                    need(not offline and stock == state/'kc27-original.bin',
                         'Supply a matching original KC or the exact assembled KC for offline mode')
                    from guest_pair import fetch_kc
                    fetch_kc(KIT, stock)
                run([*PY, KIT/'kernel/assemble-kernel.py', stock, Path(tmp)/'kc.bin'])
            need(sha(Path(tmp)/'kc.bin') == meta['result_sha256'], 'Unexpected KC result')
            (Path(tmp)/'kc.bin').rename(built)
    need(sha(built) == meta['result_sha256'], 'Bad cached KC')
    for name in ('trustcache.bin', 'trustcache-manifest.json'):
        shutil.copyfile(src/name, directory/(name + '.tmp'))
        (directory/(name + '.tmp')).replace(directory/name)
    return directory


def inputs_for(args, state):
    """An explicit input or companion wins. Never replace a broken pair silently."""
    source = args.firmware
    if source is None and args.disk is not None:
        sidecar = companion(args.disk)
        previous = args.disk.parent/'firmware'
        if sidecar.exists() or sidecar.is_symlink():
            source = sidecar
        elif previous.exists() or previous.is_symlink():
            source = previous
    if source is not None:
        return resolve_inputs(source, args.disk, state, args.raw_sha256)
    from guest_pair import prepare
    pair = prepare(KIT, state, args.offline or args.action == 'offline')
    print('Verified guest inputs against the Actions manifest.')
    return pair, args.raw_sha256


def android_dns(dev):
    listing = dev.shell("dumpsys connectivity | grep -E 'Active default network:|DnsAddresses:'", True)
    active = re.search(r'Active default network:\s*(\d+)', listing)
    if active:
        for row in listing.splitlines():
            if 'network{' + active[1] + '}' not in row:
                continue
            match = re.search(r'DnsAddresses:\s*\[([^]]*)\]', row)
            if match:
                for entry in re.findall(r'(?<![\w:.])(?:\d+\.){3}\d+(?![\w:.])', match[1]):
                    dns = ipaddress.IPv4Address(entry)
                    if not (dns.is_unspecified or dns.is_loopback or dns.is_link_local or
                            dns.is_multicast or dns.is_reserved or dns in ipaddress.ip_network('192.168.77.0/24')):
                        return str(dns)
    raise ValueError('No usable IPv4 resolver on the active network. Supply --network-dns IPv4 or omit it.')


INPUT_FILES = ('kc.bin', 'trustcache.bin', 'trustcache-manifest.json')


def companion(disk):
    return disk.with_name(disk.name + '.yudi-inputs.zip')


def pairing():
    kernel = json.loads((KIT/'kernel/kernel.json').read_text())
    guest = json.loads((KIT/'guest/release/MANIFEST.json').read_text())
    return dict(schema=1, kc=kernel['result_sha256'], payload=guest['hostdisk_payload_sha256'])


def pack_inputs(src, out, raw_sha=None):
    """Preserve an existing, validated guest distribution privately, with no key material."""
    verify_firmware(src)
    need(not out.resolve().is_relative_to(KIT) and not out.exists() and not out.is_symlink(),
         'Use a new private ZIP outside the public kit')
    meta = pairing()
    need(not raw_sha or re.fullmatch('[a-f0-9]{64}', raw_sha), 'Invalid raw disk digest')
    meta.update(disk_sha256=raw_sha, hashes={name: sha(src/name) for name in INPUT_FILES})
    need(meta['kc'] == meta['hashes']['kc.bin'], 'Incorrect kernel collection')
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        archive = Path(tmp)/'private.zip'
        with zipfile.ZipFile(archive, 'x', compression=zipfile.ZIP_DEFLATED, compresslevel=1) as data:
            data.writestr('inputs.json', json.dumps(meta, sort_keys=True))
            for name in INPUT_FILES:
                data.write(src/name, name)
        archive.chmod(0o600)
        os.link(archive, out)
    print('Keep this private; do not upload:', out, 'SHA-256:', sha(out))


def resolve_inputs(source, disk, state, expected):
    if source is None:
        source = companion(disk)
        if not source.exists():
            source = disk.parent/'firmware'
    if source.is_dir():
        return source, expected
    need(source.is_file(), 'Missing matching private inputs. Supply --firmware or the companion ZIP beside the disk.')
    need(source.stat().st_size <= 192 << 20, 'Not an input archive')
    directory = state/'imported'/sha(source)
    private(directory.parent)
    with zipfile.ZipFile(source) as data:
        limits = {'inputs.json': 16384, 'kc.bin': 160 << 20,
                  'trustcache.bin': 8 << 20, 'trustcache-manifest.json': 2 << 20}
        need(len(data.infolist()) == len(limits) and set(data.namelist()) == set(limits),
             'Unexpected files in private inputs')
        for f in data.infolist():
            need(0 < f.file_size <= limits[f.filename], 'Invalid input size')
        meta = json.loads(data.read('inputs.json'))
        need(all(meta.get(k) == v for k, v in pairing().items()), 'Private inputs belong to a different guest build')
        raw = meta['disk_sha256']
        need(not raw or re.fullmatch('[a-f0-9]{64}', raw), 'Invalid backup digest')
        need(not expected or not raw or raw == expected, 'Conflicting backup digests')
        if not directory.exists():
            with tempfile.TemporaryDirectory(dir=directory.parent) as tmp:
                dest = Path(tmp)/'inputs'
                dest.mkdir(mode=0o700)
                for name in INPUT_FILES:
                    with data.open(name) as src, (dest/name).open('xb') as out:
                        shutil.copyfileobj(src, out)
                validate_import(dest, meta)
                dest.rename(directory)
    validate_import(directory, meta)
    return directory, raw or expected


def validate_import(directory, meta):
    private(directory)
    for name in INPUT_FILES:
        f = directory/name
        need(not f.is_symlink() and sha(f) == meta['hashes'][name], 'Private input mismatch: ' + name)
    need(meta['kc'] == meta['hashes']['kc.bin'], 'Wrong guest KC')
    verify_firmware(directory)


def disk_source(path, state, expected=None):
    """Never write to the original. Interrupted decompression is never reused."""
    path = path.resolve(strict=True)
    need(path.is_file(), 'Provide a local raw file, .gz or .zst')
    need(not expected or re.fullmatch('[0-9a-f]{64}', expected), 'Invalid raw SHA-256')
    if path.suffix in ('.zst', '.gz'):
        key = sha(path)
        output = state/('raw-' + key + '.img')
        receipt = output.with_suffix('.sha256')
        if not output.exists():
            print('Restoring local archive', flush=True)
            with tempfile.TemporaryDirectory(dir=state) as d:
                partial = Path(d)/'disk.partial'
                with partial.open('xb') as target:
                    if path.suffix == '.zst':
                        run([tool('zstd'), '-dc', '--long=31', path], stdout=target)
                    else:
                        with gzip.open(path) as source:
                            shutil.copyfileobj(source, target, 4 << 20)
                digest = sha(partial)
                need(not expected or expected == digest, 'Wrong uncompressed disk checksum')
                replace(receipt, digest)
                partial.rename(output)
        else:
            digest = sha(output)
            need(receipt.read_text() == digest, 'Local restored image has changed')
        path = output
    else:
        digest = sha(path)
    need(not expected or digest == expected, 'Wrong local disk checksum')
    return path, digest


def bind(raw, fw, disk, inode, consumer, out, dns=None, *, live=None):
    if live is not None:
        root, boot, preboot = live['uuids']
        layout = ['--disk-bytes', str(live['bytes']), '--root-uuid', root, '--boot-uuid', boot,
                  '--preboot-uuid', preboot]
    else:
        layout = ['--disk-bytes', str(raw.stat().st_size), '--disk-image', raw]
    run([*PY, KIT/'prepare.py', '--firmware', fw, '--disk', disk, '--disk-inode', str(inode),
         *layout, '--consumer', consumer, '--output', out,
         *(['--network-dns', dns] if dns else [])])
    config = dict(row.split('=', 1) for row in (out/'candidate.conf').read_text().splitlines())
    digest = config['launcher_sha256']
    need(re.fullmatch('[a-f0-9]{64}', digest) and config['revision'] == 'kit-' + digest[:16],
         'Bad selection metadata')
    return digest


class Device:
    def __init__(self, serial):
        exe = os.environ.get('ADB') or shutil.which('adb.exe') or tool('adb')
        self.windows = str(exe).lower().endswith('.exe')
        if not serial:
            listing = run([exe, 'devices', '-l'], stdout=subprocess.PIPE, text=True).stdout
            connected = [row.split() for row in listing.splitlines() if row.split()[1:2] == ['device']]
            devices = [row[0] for row in connected if 'device:yudi' in row[2:]]
            if not devices and len(connected) == 1 and not any(x.startswith('device:') for x in connected[0][2:]):
                devices = [connected[0][0]]  # Older adb. preflight still checks the exact device property.
            need(len(devices) == 1, 'Connect one authorized yudi tablet or pass --serial')
            serial = devices[0]
        self.serial = serial
        self.cmd = [exe, '-s', serial]

    def local(self, file):
        return run(['wslpath', '-w', file], stdout=subprocess.PIPE, text=True).stdout.strip() if self.windows else str(file)

    def shell(self, script, root=False, data=None):
        if root:
            script = 'su -c ' + shlex.quote('set -e; ' + script)
        return run([*self.cmd, 'shell', script], stdout=subprocess.PIPE, input=data).stdout.decode().strip()

    def push(self, src, dst):
        run([*self.cmd, 'push', self.local(src), dst])

    def helper(self, name, *args):
        answer = self.shell('sh -s -- ' + shlex.join(args), True, (KIT/name).read_bytes())
        print(answer)
        return answer

    def preflight(self, install=False, preferred=None, *, graphics=False):
        need(self.shell('getprop ro.product.device') == 'yudi', 'Wrong tablet')
        need(self.shell('uname -r') == '5.10.272', 'Expected yudi FKI 5.10.272')
        need(self.shell('id -u', True) == '0', 'Android root required')
        if graphics:
            profile = json.loads((KIT/'guest/release/MANIFEST.json').read_bytes()).get('graphics')
            if profile == 'b13':
                # Check before staging or stopping an existing guest. Status,
                # restore and rollback must remain usable if the heap is absent.
                need(self.shell('test -c /dev/dma_heap/system && test -r /dev/dma_heap/system && echo ok || echo missing', True) == 'ok',
                     'B13 requires a readable /dev/dma_heap/system')
                memory = json.loads((KIT/'kernel/kernel.json').read_bytes()).get('memory_profile', 'contiguous')
                if memory != 'contiguous':
                    # Reject a fixed carve before staging or replacing an active guest.
                    # Its pages are still in use during upgrades, so only an idle
                    # installation can meaningfully check the free-memory budget.
                    policy = (KIT/'device-launch/fki-budget.sh').read_bytes()
                    check = b'yudi_fki_budget install' if install else b'yudi_fki_host'
                    self.shell('sh -s', True, policy + b'\n' + check + b' /proc /sys/module/fki/parameters\n')
        for sym in ('fki_file_sync', 'fki_net_recv', 'fki_net_send'):
            self.shell('grep -qw ' + sym + ' /proc/kallsyms || { echo "Missing ' + sym + '" >&2; exit 1; }', True)
        if install:
            self.shell(IDLE, True)
        apps = self.shell('pm list packages -e com.anland.consumer').splitlines()
        enabled = [a for a in (LEGACY, APP) if 'package:' + a in apps]
        if preferred:
            need(preferred in enabled, 'Selected Anland client is missing or disabled')
            return preferred
        if len(enabled) < 2:
            if not enabled:
                installed = self.shell('pm list packages com.anland.consumer').splitlines()
                need(not any('package:' + a in installed for a in (LEGACY, APP)),
                     'Existing client disabled. Enable it before continuing.')
            return enabled[0] if enabled else None
        # The package before "/" owns the surface. Both variants can refer
        # to the same Java activity, so matching the activity is ambiguous.
        layers = self.shell("dumpsys SurfaceFlinger --list | grep SurfaceView | grep -v '!handle' || true")
        visible = [a for a in enabled if a + '/' in layers]
        need(len(visible) <= 1, 'Both Anland surfaces are visible. Pass --consumer to select one.')
        return visible[0] if visible else LEGACY

def session_dir(record):
    name = record['dir']
    need(re.fullmatch('/data/local/tmp/yudi-kit-[0-9a-f]{20}', name), 'Invalid work directory')
    return name


def target(record):
    digest = record['launcher']
    need(re.fullmatch('[a-f0-9]{64}', digest), 'Invalid launcher digest')
    return ROOT + '/releases/kit-' + digest[:16]


def save(path, record, stage):
    record['stage'] = stage
    replace(path, json.dumps(record, indent=2) + '\n')
    print('YUDI_STEP', stage, flush=True)


def work_disk(record):
    if 'reuse' not in record:
        return session_dir(record) + '/work.img'
    disk = record['reuse']
    need(re.fullmatch(r'/data/local/tmp/(?:[a-zA-Z0-9_-][a-zA-Z0-9._-]*/)+[a-zA-Z0-9_-][a-zA-Z0-9._-]*\.(?:img|raw)', disk)
         and disk != '/data/local/tmp/xnu/mac2.img', 'Expected a non-protected yudi work disk')
    return disk


def running_disk(dev, fw, *, upgrade=False):
    """Pin layout to the live guest. Never read or transfer an OS image."""
    from uuid import UUID
    data = dev.shell('cd /sys/module/xnu/parameters; '
                     'for f in disk root_uuid boot_uuid preboot_uuid hostdisk hostdisk_rw; do cat "$f"; done; '
                     'cat /sys/module/firmware_class/parameters/path', True).splitlines()
    need(len(data) == 7, 'Expected a running kit guest')
    disk = work_disk({'reuse': data[0]})
    payload = disk + '.yudi/yudi-payload.img'
    need(data[4:6] == [payload, '0'], 'Expected read-only payload from this work disk')
    folder = data[6]
    need(re.fullmatch(ROOT + r'/releases/kit-[0-9a-f]{16}/firmware', folder), 'Unknown running kit')
    uuids = [str(UUID(x)) for x in data[1:4]]
    need(all(UUID(x).int for x in uuids), 'Invalid live volume IDs')
    actual = dev.shell(
        f'test "$(readlink -f {folder})" = {folder}; test "$(cat {folder}/../WORK-DISK)" = {disk}; '
        f'test "$(readlink -f {payload})" = {payload}; '
        f'stat -c "%h %i %s" {disk}; sha256sum {payload} {folder}/kc.bin {folder}/trustcache.bin '
        f'{folder}/trustcache-manifest.json; test "$(cat /sys/module/xnu/parameters/disk)" = {disk}', True).splitlines()
    need(len(actual) == 5, 'Incomplete live disk identity')
    links, inode, size = map(int, actual[0].split())
    need(links == 1 and inode > 0 and size > 0 and size % 512 == 0, 'Invalid running disk identity')
    expected = [pairing()['payload'], sha(fw/'kc.bin'), sha(fw/'trustcache.bin'), sha(fw/'trustcache-manifest.json')]
    current = [row.split()[0] for row in actual[1:]]
    if upgrade:
        return dict(reuse=disk, inode=inode, bytes=size, uuids=uuids, previous=folder.rsplit('/', 1)[0],
                    current=current, incoming=expected)
    need(current == expected,
         'Guest payload or firmware changed. Reuse cannot install a different guest.')
    return dict(reuse=disk, inode=inode, bytes=size, uuids=uuids, previous=folder.rsplit('/', 1)[0])


def reuse(dev, app, state, fw, args):
    path = state/'session.json'
    need(app and not path.exists(), 'Reuse needs an installed client and a fresh --state')
    record = dict(running_disk(dev, fw), app=app, serial=dev.serial, dns=args.network_dns,
                  dir='/data/local/tmp/yudi-kit-' + secrets.token_hex(10), kit=sha(KIT/'SHA256SUMS'))
    match_disk(dev, record)
    out = state/'prepared'
    record['launcher'] = bind(None, fw, work_disk(record), record['inode'], app, out, args.network_dns, live=record)
    release = target(record)
    archive = out/(release.split('/')[-1] + '.tar.gz')
    record['archive'] = sha(archive)
    folder = session_dir(record)
    dev.shell(f'umask 077; mkdir {folder}')
    save(path, record, 'bound')
    stage_archive(dev, record, path, out)
    save(path, record, 'reused')
    print('YUDI_REUSED_DISK', work_disk(record), release)
    print('No guest installation or disk upload. After a normal guest shutdown use start, not finish.')


def match_disk(dev, record):
    disk = work_disk(record)
    identity = dev.shell(f'test "$(readlink -f {disk})" = {disk} && stat -c "%h %i %s" {disk}', True)
    need(identity == f"1 {int(record['inode'])} {int(record['bytes'])}", 'Work disk replaced or linked')


CHUNK = 256 << 20


def compress_chunk(raw, offset, size, folder):
    file = folder / f'{offset}.gz'
    with raw.open('rb') as src, gzip.open(file, 'wb', compresslevel=1) as dst:
        src.seek(offset)
        left = size
        while left:
            data = src.read(min(left, 4 << 20))
            need(data, 'Short local disk read')
            dst.write(data)
            left -= len(data)
        release_pages(src, offset, size)
    return file


def upload_disk(dev, record, path, raw):
    """Only the disposable compressed piece is ever a target of adb push."""
    from concurrent.futures import ThreadPoolExecutor
    total = record['bytes']
    offset = record.get('confirmed', 0)
    need(0 <= offset <= total and (offset == total or offset % CHUNK == 0), 'Invalid transfer offset')
    folder = session_dir(record)
    # Serialize appends even if ADB disconnected while Android was decompressing.
    guard = (f'set -e; umask 077; cd {folder}; test "$(pwd -P)" = {folder}; '
             'test "$(stat -c %a .)" = 700; exec 9<.; flock -n 0 <&9; '
             'test ! -e work.img; test ! -L work.img; test ! -L work.img.partial; '
             'if test -e work.img.partial; then test -f work.img.partial; '
             'test "$(stat -c %h work.img.partial)" = 1; fi; ')
    with tempfile.TemporaryDirectory(dir=path.parent) as temp, ThreadPoolExecutor(max_workers=1) as pool:
        def prepare(pos):
            return pool.submit(compress_chunk, raw, pos, min(CHUNK, total - pos), Path(temp))
        if offset < total:
            pending = prepare(offset)
        while offset < total:
            piece = pending.result()
            end = min(offset + CHUNK, total)
            if end < total:
                pending = prepare(end)
            for attempt in range(3):
                try:
                    dev.shell(guard + 'test ! -L chunk.gz; if test -e chunk.gz; then '
                              'test -f chunk.gz; test "$(stat -c %h chunk.gz)" = 1; fi')
                    dev.push(piece, folder + '/chunk.gz')
                    break
                except subprocess.CalledProcessError:
                    if attempt == 2:
                        raise
                    time.sleep(5 * (attempt + 1))
            # An unacknowledged append can be partial or complete. Discard only
            # that tail and never extend a short file with zeroes on resume.
            dev.shell(guard + 'test -f chunk.gz; test ! -L chunk.gz; '
                      'size=0; if test -e work.img.partial; then size=$(stat -c %s work.img.partial); fi; '
                      # Android mksh numeric test wraps at 2 GiB. Keep byte
                      # offsets as strings in the shell and range-check in awk.
                      f"""awk -v n="$size" 'BEGIN {{exit !(n+0 >= {offset} && n+0 <= {end})}}'; """
                      f'if test "$size" != {offset}; then truncate -s {offset} work.img.partial; fi; '
                      'gzip -dc chunk.gz >>work.img.partial; '
                      f'test "$(stat -c %s work.img.partial)" = {end}; rm chunk.gz')
            offset = record['confirmed'] = end
            replace(path, json.dumps(record, indent=2) + '\n')
            piece.unlink()
            print(f'YUDI_TRANSFER {offset}/{total}', flush=True)


def copy_disk(dev, record, path, raw):
    folder = session_dir(record)
    disk = folder + '/work.img'
    part = disk + '.partial'
    if record['stage'] == 'new':
        free = dev.shell("df -k /data/local/tmp | tail -1 | awk '{print $4}'")
        need(int(free) * 1024 > record['bytes'] + (2 << 30), 'Not enough free storage on tablet')
        dev.shell(f'umask 077; mkdir {folder}')
        save(path, record, 'copy')
    if record['stage'] == 'copy':
        dev.shell(f'test "$(readlink -f {folder})" = {folder} && test "$(stat -c %a {folder})" = 700')
        if dev.shell(f'if test -e {disk}; then echo exists; fi') == 'exists':
            source = disk
        else:
            source = part
            dev.shell(f'test ! -L {part} && test ! -L {disk} && '
                      f'{{ test ! -e {part} || test "$(stat -c %h {part})" = 1; }}')
            if record.get('bytes', 0) > CHUNK:
                upload_disk(dev, record, path, raw)
            else:
                dev.push(raw, part)
        digest = dev.shell(f'sha256sum {source}').split()[0]
        need(digest == record['raw'], 'Tablet copy failed SHA-256 verification')
        if source == part:
            dev.shell(f'chmod 600 {part} && mv -n {part} {disk} && test ! -e {part}')
        record['inode'] = int(dev.shell(f'stat -c %i {disk}'))
        match_disk(dev, record)
        save(path, record, 'copied')


def install(dev, app, state, raw, digest, fw, args):
    path = state/'session.json'
    identity = {'serial': dev.serial, 'kit': sha(KIT/'SHA256SUMS'), 'raw': digest,
                'bytes': raw.stat().st_size, 'app': app or APP, 'dns': args.network_dns, 'firmware': sha(fw/'trustcache.bin')}
    if path.exists():
        record = json.loads(path.read_text())
        need(all(record.get(k) == v for k, v in identity.items()),
             'Existing session uses different inputs. Choose a fresh --state directory.')
    else:
        record = dict(identity, dir='/data/local/tmp/yudi-kit-' + secrets.token_hex(10))
        save(path, record, 'new')
    folder = session_dir(record)
    disk = folder + '/work.img'
    need(record['stage'] in ('new', 'copy', 'copied', 'bound', 'staged', 'installed', 'started'),
         'Previous operation has an uncertain result. Inspect session.json and the device before continuing.')
    if not app:
        need(getattr(args, 'action', 'install') != 'stage', 'Install Anland before staging alongside a running guest')
        apk = sign(state)
        run([*dev.cmd, 'install', dev.local(apk)])
        need(dev.preflight(install=True) == APP, 'Anland was not installed')
    copy_disk(dev, record, path, raw)
    match_disk(dev, record)
    prepared = state/'prepared'
    if record['stage'] == 'copied':
        with tempfile.TemporaryDirectory(dir=state) as tmp:
            out = Path(tmp)/'release'
            record['launcher'] = bind(raw, fw, disk, record['inode'], record['app'], out, args.network_dns)
            archive = out/('kit-' + record['launcher'][:16] + '.tar.gz')
            record['archive'] = sha(archive)
            out.rename(prepared)
        save(path, record, 'bound')
    release = target(record)
    stage_archive(dev, record, path, prepared)
    if record['stage'] == 'staged':
        if getattr(args, 'action', 'install') == 'stage':
            print('Verified and staged.', release, 'Stop the existing guest normally before finish.')
            return
        return finish(dev, path, record, args.no_start)
    if record['stage'] == 'installed' and not args.no_start:
        start(dev, path, record)
    print('Independent installation:', release, disk, 'Default selection unchanged.')


def stage_archive(dev, record, path, prepared):
    release = target(record)
    folder = session_dir(record)
    if record['stage'] == 'bound':
        archive = prepared/(release.split('/')[-1] + '.tar.gz')
        need(sha(archive) == record['archive'], 'Local archive changed')
        if dev.shell(f'if test -e {release}; then echo staged; fi', True) != 'staged':
            dev.push(archive, folder + '/' + archive.name)
            base = [record['previous_sha']] if record.get('upgrade') else []
            result = dev.helper('stage-kit.sh', folder, record['launcher'], record['archive'], *base)
            need('YUDI_KIT_STAGED ' + release in result, 'No staging receipt')
        check_release(dev, record)
        save(path, record, 'staged')
    if record['stage'] == 'staged':
        archive_path = prepared/(release.split('/')[-1] + '.tar.gz')
        expected = sha(archive_path)
        need(expected == record['archive'], 'Unexpected staging archive')
        dev.shell(f'if test -f {folder}/{archive_path.name}; then '
                  f'test "$(sha256sum {folder}/{archive_path.name} | cut -d " " -f1)" = {expected} && '
                  f'rm {folder}/{archive_path.name}; fi')
        check_release(dev, record)


def finish(dev, path, record, no_start):
    need('reuse' not in record, 'Never reinstall a guest on a reused disk')
    check_release(dev, record)
    dev.shell(IDLE, True)
    save(path, record, 'installing')
    reply = dev.helper('install-kit-guest.sh', record['launcher'])
    need(re.search(r'(?m)^YUDI_GUEST_INSTALLED [a-f0-9]{32}$', reply), 'No guest receipt')
    save(path, record, 'installed')
    if not no_start:
        start(dev, path, record)
    print('Independent installation:', target(record), 'Default selection unchanged.')


def check_release(dev, record):
    r = target(record)
    match_disk(dev, record)
    result = dev.shell(f'test "$(sha256sum {r}/start.sh | cut -d " " -f1)" = {record["launcher"]}; '
                       f'test "$(cat {r}/WORK-DISK)" = {work_disk(record)}; sh {r}/start.sh --check', True)
    need('YUDI_RELEASE_VERIFIED' in result, 'Release integrity error')


def start(dev, path, record):
    check_release(dev, record)
    tag = 'zero-diag-installer-' + secrets.token_hex(8)
    record['tag'] = tag
    save(path, record, 'starting')
    reply = dev.shell(f'test ! -d /sys/module/xnu; sh {target(record)}/start.sh {tag} observe', True)
    print(reply)
    save(path, record, 'launched')
    status(dev, record, wait=True)
    record['observed_tag'] = tag
    save(path, record, 'started')


def report_selection(dev, record):
    """Read the button's default without selecting, launching or stopping a guest."""
    live = target(record).rsplit('/', 1)[-1]
    cfg = f'{ROOT}/active.conf'
    try:
        data = dev.shell(f'if test -e {ROOT}/.upgrade-pending; then echo pending; '
                         f'elif test -L {cfg}; then echo invalid; '
                         f'elif test -f {cfg}; then cat {cfg}; '
                         f'elif test ! -e {cfg}; then echo none; else echo invalid; fi', True)
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError):
        data = 'invalid'
    if data == 'pending':
        print(f'YUDI_SELECTION pending live={live}. Finish or roll back the upgrade first.')
        return
    match = re.fullmatch(r'revision=([A-Za-z0-9_-][A-Za-z0-9_.-]*)\nlauncher_sha256=([a-f0-9]{64})', data)
    if not match and data != 'none':
        print(f'YUDI_SELECTION unknown live={live}. Check the module configuration before using Action.')
        return
    selected = match[1] if match else 'none'
    if match and selected == live:
        if match[2] == record['launcher']:
            print(f'YUDI_SELECTION match live={live} default={selected}')
        else:
            print(f'YUDI_SELECTION unknown live={live}. Launcher digest mismatch. Check active.conf before using Action.')
        return
    print(f'YUDI_SELECTION {"different" if match else "unset"} live={live} default={selected}')
    print('The module Action does not point to this runtime. After checking Finder, shut down macOS, '
          'enable the module and use select --confirmed-desktop with the same kit and --state.')


def status(dev, record, wait=False):
    tag = record.get('tag', '')
    need(re.fullmatch('zero-diag-installer-[0-9a-f]{16}', tag), 'No recorded launch')
    base = work_disk(record) + '.yudi/visible-ab/' + tag
    for _ in range(60 if wait else 1):
        lines = dev.shell(f'test "$(cat /sys/module/xnu/parameters/disk)" = {work_disk(record)}; '
                          f'tail -n 1 {base}.frames.csv 2>/dev/null || true; '
                          f'tail -n 1 {base}.bridge.log 2>/dev/null || true', True).splitlines()
        if len(lines) == 2 and shared(*lines):
            # A stale log from an older launch on the same disk is insufficient.
            release = target(record)
            dev.shell(f'set -eu; test "$(cat /sys/module/firmware_class/parameters/path)" = {release}/firmware; '
                      f'pid=$(cat {base}.insmod.pid); case "$pid" in ""|*[!0-9]*) exit 1;; esac; '
                      f'test "$(cut -d " " -f22 /proc/$pid/stat)" = "$(cat {base}.insmod.starttime)"; '
                      f'tr "\\000" "\\n" </proc/$pid/cmdline | grep -Fxq {release}/modules/xnu.ko; '
                      f'if test -f {release}/GRAPHICS; then set -eu; test "$(cat {release}/GRAPHICS)" = b13; '
                      f'pid=$(cat {base}.host.pid); case "$pid" in ""|*[!0-9]*) exit 1;; esac; '
                      f'test "$(cut -d " " -f22 /proc/$pid/stat)" = "$(cat {base}.host.starttime)"; '
                      f'grep -Fxq "M2V multi-session endpoint ready" {base}.host.log; '
                      f'grep -Fq " {release}/bin/xm2v-hostcall" /proc/$pid/maps; '
                      f'grep -Fq " {release}/lib/libxnu_m2v.so" /proc/$pid/maps; fi', True)
            print('YUDI_SHARED_FRAME', *lines)
            if record.get('dns'):
                ready = dev.shell(f'if grep -q YUDI_NET_READY {base}.net.log && '
                                  f'kill -0 "$(cat {base}.net.pid)" 2>/dev/null; then echo ready; fi', True)
                need(ready == 'ready', f'Network worker is not ready. Inspect {base}.net.log')
                print('Network worker started. Internet connectivity has not been tested.')
            if record.get('upgrade'):
                print('Confirm a usable Finder desktop before selecting this version.')
            else:
                report_selection(dev, record)
            return
        if wait:
            time.sleep(2)
    raise ValueError('Shared single-copy frame not confirmed. Inspect ' + base + '.bridge.log; no auto-retry.')


# Explicit desktop action only. The guest installer runs before the GUI
# services exist. Never change the timezone during install, status or boot.
_ZONE = r'[A-Za-z][A-Za-z0-9_+-]*(?:/[A-Za-z0-9_+-]+)*'

# Only the existing administrator console may run systemsetup. No credentials
# or background jobs. A probe cannot write, even if the console is busy and
# receives it after the caller has stopped waiting.
_TZ_GUEST = r"""
export LC_ALL=C
done_tz() { /usr/bin/printf '\nYUDI_TZ_%s %s %s\n' "$token" "$1" "${2:--}"; exit 0; }
sys=/usr/sbin/systemsetup
[ -x "$sys" ] && [ "$(/usr/bin/id -u)" = 0 ] || done_tz unavailable
owner=$(/usr/bin/stat -f %u /dev/console)
[ "$owner" -gt 0 ] && /usr/bin/pgrep -u "$owner" -x Finder >/dev/null || done_tz no-desktop
read_tz() { "$sys" -gettimezone 2>/dev/null | /usr/bin/sed -n 's/^Time Zone: *//p'; }
current=$(read_tz)
[ -n "$current" ] || done_tz unreadable
[ "$current" != "$zone" ] || done_tz current "$current"
"$sys" -listtimezones 2>/dev/null | /usr/bin/grep -Fxq "$zone" || done_tz unsupported
[ -n "$previous" ] || done_tz ready "$current"
[ "$previous" = "$current" ] && [ "$(/bin/date +%s)" -le "$deadline" ] || done_tz stale
"$sys" -settimezone "$zone" >/dev/null 2>&1 || done_tz failed
done_tz readback "$(read_tz)"
"""

_TZ_HOST = r"""
set -eu
disk=$1
release=$2
base=$disk.yudi/visible-ab/$3
console=$disk.yudi/console
test "$(cat /sys/module/xnu/parameters/disk)" = "$disk"
test "$(cat /sys/module/firmware_class/parameters/path)" = "$release/firmware"
test "$(cat /sys/module/xnu/parameters/console_in)" = "$console"
test -f "$console" && test "$(readlink -f "$console")" = "$console" || exit 1
test "$(cat "$base.boot-id")" = "$(cat /proc/sys/kernel/random/boot_id)"
pid=$(cat "$base.insmod.pid")
case "$pid" in ''|*[!0-9]*) exit 1;; esac
test "$(cut -d ' ' -f22 /proc/$pid/stat)" = "$(cat "$base.insmod.starttime")"
tr '\000' '\n' </proc/$pid/cmdline | grep -Fxq "$release/modules/xnu.ko"
test "$(getprop persist.sys.timezone)" = "$4"
diag=/data/local/tmp/xnu-native-e2e-test
if test -f "$diag/.guest-console.lock"; then
    exec 9<"$diag/.guest-console.lock"
    flock -n 0 <&9
    test ! -e "$diag/.guest-console-incomplete"
fi
{
    printf '\n(\nzone=%s previous=%s token=%s deadline=%s\n' "$4" "$5" "$6" "$(( $(date +%s) + 15 ))"
    cat <<'TZ_GUEST'
""" + _TZ_GUEST + r"""
)
TZ_GUEST
} >>"$console"
for i in $(seq 1 20); do
    line=$(dmesg | grep -aF "darwin console: YUDI_TZ_$6 " | tail -1)
    if [ -n "$line" ]; then printf '%s\n' "${line##*YUDI_TZ_$6 }"; exit 0; fi
    sleep 1
done
echo 'timeout -'
"""


def sync_timezone(dev, record):
    tag = record.get('tag', '')
    need(record.get('stage') == 'started' and record.get('observed_tag') == tag
         and re.fullmatch('zero-diag-installer-[0-9a-f]{16}', tag),
         'Use the original installation state after the first desktop launch')
    zone = dev.shell('getprop persist.sys.timezone')
    need(len(zone) <= 96 and re.fullmatch(_ZONE, zone), 'No usable Android time zone')

    def request(previous=''):
        args = work_disk(record), target(record), tag, zone, previous, secrets.token_hex(12)
        result = dev.shell('sh -s -- ' + shlex.join(args), True, _TZ_HOST.encode())
        match = re.fullmatch(r'([a-z-]+) (' + _ZONE + r'|-)', result)
        need(match and len(match[2]) <= 96, 'Unrecognized time zone receipt. Check macOS settings.')
        return match[1], match[2]

    state, value = request()
    if state == 'ready' and value != '-':
        print('Previous macOS time zone:', value, flush=True)
        state, value = request(value)
    need(state in ('current', 'readback') and value == zone,
         f'Time zone not confirmed ({state}). Check the macOS desktop and Date & Time settings.')
    print('YUDI_TIMEZONE', state, zone)


def shared(frame, line):
    if not re.fullmatch(r'[0-9]+,[1-9][0-9]*,shared,1,0', frame):
        return False
    fields = dict(re.findall(r'(\w+)=([^,\s]+)', line))
    return (fields.get('source') == 'shared' and fields.get('snapshot') == '0' and
            fields.get('host_uploads') == '0' and fields.get('presented', '0').isdigit()
            and int(fields.get('presented', '0')) > 0)


def update_app(dev, state):
    """Opt-in upgrade of the original Anland package with its saved identity."""
    dev.shell(IDLE, True)
    need(dev.preflight() == APP, 'This APK cannot replace a different Anland variant')
    paths = dev.shell('pm path '+APP).splitlines()
    need(len(paths) == 1 and paths[0].startswith('package:/data/app/') and paths[0].endswith('/base.apk'),
         'Expected one ordinary Anland APK')
    need((state/'identity/anland.p12').is_file(), 'Use the original --state that signed the installed app')
    aapt = tool('aapt')
    def signing_id(file):
        info = run([tool('apksigner'), 'verify', '--print-certs', file], stdout=subprocess.PIPE, text=True).stdout
        found = re.findall(r'certificate SHA-256 digest: ([0-9a-f]{64})', info)
        need(len(found) == 1, 'Expected one application signer')
        return found[0]
    with tempfile.TemporaryDirectory(dir=state) as temp:
        src = Path(temp)/'previous.apk'
        run([*dev.cmd, 'pull', paths[0][8:], dev.local(src)])
        old = signing_id(src)
        apk = sign(state)
        desc = run([aapt,'dump','badging',apk],stdout=subprocess.PIPE,text=True).stdout
        need(desc.startswith("package: name='" + APP + "' ") and old == signing_id(apk),
             'Package or signing certificate mismatch. Existing app untouched.')
        if sha(src) == sha(apk):
            print('YUDI_APP_CURRENT')
            return
        backup = state/('anland-before-'+sha(src)+'.apk')
        if not backup.exists():
            os.link(src,backup)
        need(not backup.is_symlink() and sha(backup)==sha(src), 'APK backup mismatch')
        run([*dev.cmd,'install','-r',dev.local(apk)])
        print('YUDI_APP_UPDATED',APP,'Previous APK:',backup)


# Pin all managed files in order. A matching module version alone is insufficient.
MODULE_FILES = ('launch.sh', 'action.sh', 'module.prop', 'version.sh',
                'webroot/index.html', 'webroot/channel.js', 'webroot/app.js', 'webroot/style.css')
PREVIOUS_MODULES = {
    '0b9a2c1babc0f7cd7dc5bd8e1ec9fb915b5221842c410556148107bb0f30ec44',  # 0.1.0-alpha.1
    '92207bec05829984a8e93b40365837843effa8e583592c6161096579377fc428',  # 0.2.0-alpha.1
    'b2d801549e4a167b68fddafaca8068dd92abbfea5b28fde29cf45ca866d3711c',  # 0.2.0-alpha.2
}


def add_module(dev, update=False):
    package = KIT/'components/yudi-macos-magisk.zip'
    with zipfile.ZipFile(package) as zipped:
        names = MODULE_FILES
        expected = [hashlib.sha256(zipped.read(name)).hexdigest() for name in names]
    module_dir = MODULE.rsplit('/',1)[0]
    present = dev.shell(f'if test -f {MODULE}; then echo yes; fi', True) == 'yes'
    if present:
        actual = dev.shell(f'cd {module_dir}; for f in {" ".join(names)}; do '
                           'if test -f "$f"; then sha256sum "$f"; else echo missing; fi; done', True)
        hashes = [line.split()[0] for line in actual.splitlines()]
        if hashes == expected:
            print('Matching launcher and WebUI already present. The default work disk is unchanged.')
            return
        need(update, 'Module differs. Use module-update explicitly or update in the manager.')
        fingerprint = hashlib.sha256('\n'.join(hashes).encode('utf-8')).hexdigest()
        need(fingerprint in PREVIOUS_MODULES, 'Unrecognized module. Preserving it. Use the manager.')
    else:
        need(not update, 'No installed module. Use module for first installation.')
    manager = dev.shell('if command -v ksud >/dev/null; then echo kernelsu; '
                        'elif command -v magisk >/dev/null; then echo magisk; fi', True)
    need(manager in ('kernelsu', 'magisk'), 'No supported module manager found')
    command = 'ksud module install' if manager == 'kernelsu' else 'magisk --install-module'
    dev.shell(('test ! -e /data/adb/modules/yudi.macos.launcher; ' if not present else '') +
              'test ! -e /data/adb/modules_update/yudi.macos.launcher', True)
    out = '/data/local/tmp/yudi-module-' + secrets.token_hex(10) + '.zip'
    dev.push(package, out)
    print(dev.shell(f'test "$(sha256sum {out} | cut -d " " -f1)" = {sha(package)}; '
                    f'{command} {out}; rm {out}', True))
    print(manager, 'module submitted. The default work disk is unchanged. Reboot Android when ready.')


def main():
    os.umask(0o077)
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('action', choices=('upgrade', 'apply', 'confirm', 'rollback', 'app-update', 'module-update', 'plan', 'inputs', 'offline', 'reuse', 'stage', 'finish', 'install', 'pack', 'sign', 'kernel', 'module', 'start',
                                      'status', 'select', 'restore', 'sync-timezone'), nargs='?', default='plan')
    p.add_argument('--state', type=Path, default=Path.home()/'.local/share/yudi-kit/current')
    p.add_argument('--disk', type=Path)
    p.add_argument('--raw-sha256')
    p.add_argument('--firmware', type=Path, help='Private input directory or paired ZIP')
    p.add_argument('--output', type=Path, help='Private ZIP destination (pack only)')
    p.add_argument('--stock-kc', type=Path)
    p.add_argument('--offline', action='store_true', help='never fetch Apple inputs or the KC extraction tool')
    p.add_argument('--serial', default=os.environ.get('ANDROID_SERIAL'))
    p.add_argument('--network-dns', help='Opt into NAT and DHCP. Supply auto for Android DNS at each launch or a fixed IPv4 address')
    p.add_argument('--consumer', choices=(APP, LEGACY), help='Use an already installed Anland variant')
    p.add_argument('--no-start', action='store_true')
    p.add_argument('--tag', help='specific Android kernel project release')
    p.add_argument('--shutdown-guest', action='store_true', help='After saving work, stop only the bound macOS guest')
    p.add_argument('--confirmed-desktop', action='store_true')
    args = p.parse_args()
    need(not args.shutdown_guest or args.action in ('apply','rollback'), 'Only apply or rollback can stop a guest')
    run([*PY, KIT/'prepare.py', '--check'])
    state = args.state.absolute()
    private(state)
    with (state/'installer.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        path = state/'session.json'
        if args.action == 'app-update':
            return update_app(Device(args.serial), state)
        if args.action == 'sign':
            return sign(state)
        if args.action == 'kernel':
            from kernel_release import download
            need(not args.offline, 'Kernel download requires a network connection')
            return download(state, args.tag)
        if args.action in ('apply', 'confirm', 'rollback', 'module-update', 'module', 'finish', 'start', 'status', 'select', 'restore', 'sync-timezone'):
            dev = Device(args.serial)
            if args.action in ('module','module-update'):
                dev.preflight(preferred=args.consumer)
                return add_module(dev, args.action == 'module-update')
            record = json.loads(path.read_text())
            need(dev.serial == record['serial'] and record['kit'] == sha(KIT/'SHA256SUMS'), 'Wrong device or kit')
            if args.action in ('apply','rollback','confirm'):
                import runtime_update
                dev.preflight(preferred=record['app'], graphics=args.action == 'apply')
                return runtime_update.run(dev,path,record,args)
            if record.get('upgrade'):
                need(args.action in ('status','start'), 'Use apply, confirm or rollback for this upgrade')
                if args.action == 'status':
                    need(record['stage'] in ('launched','started','committed','starting'), 'No active trial')
            if args.action == 'restore':
                need(dev.shell('getprop ro.product.device') == 'yudi', 'Wrong tablet')
                target(record)
                return dev.helper('select-kit.sh', 'restore', record['launcher'])
            dev.preflight(install=args.action == 'finish', preferred=record['app'],
                          graphics=args.action in ('finish', 'start', 'select'))
            if args.action == 'finish':
                need(record['stage'] == 'staged', 'Expected an uninstalled staged release')
                return finish(dev, path, record, args.no_start)
            check_release(dev, record)
            if args.action == 'sync-timezone':
                return sync_timezone(dev, record)
            if args.action == 'status':
                status(dev, record)
                if record.get('stage') == 'committed':
                    return
                record['observed_tag'] = record['tag']
                return save(path, record, 'started')
            if args.action == 'select':
                need(record['stage'] == 'started' and record.get('observed_tag') == record.get('tag')
                     and args.confirmed_desktop, 'Confirm Finder first with --confirmed-desktop')
                return dev.helper('select-kit.sh', 'select', record['launcher'])
            need(record['stage'] in ('installed', 'reused', 'started', 'trial'), 'Guest installation not complete')
            return start(dev, path, record)
        if args.network_dns == 'auto':
            need(args.action in ('plan', 'install', 'stage', 'reuse', 'upgrade'), 'Automatic DNS needs a connected yudi tablet')
            dev = Device(args.serial)
            need(dev.shell('getprop ro.product.device') == 'yudi', 'Wrong tablet')
            args.serial = dev.serial
            # Preflight must not freeze today's Wi-Fi resolver into the next boot.
            print('Guest resolver will follow Android at launch. Current resolver:', android_dns(dev))
            need((KIT/'network/xnu-net').is_file(), 'Missing optional network package')
        elif args.network_dns:
            dns = ipaddress.IPv4Address(args.network_dns)
            need((KIT/'network/xnu-net').is_file() and not (
                dns.is_multicast or dns.is_loopback or dns.is_reserved or dns.is_unspecified or dns.is_link_local
                or dns in ipaddress.ip_network('192.168.77.0/24')), 'Invalid DNS or missing optional network package')
        if args.action == 'inputs':
            need(not args.disk and not args.output and not args.raw_sha256, 'inputs does not read a disk')
            src, _ = inputs_for(args, state)
            result = firmware(src.resolve(), state, args.stock_kc, args.offline)
            print('YUDI_INPUTS_READY', result)
            return
        if args.action in ('reuse','upgrade'):
            need(not args.disk and not args.raw_sha256 and not args.output,
                 'Use reuse without a local disk')
            dev = Device(args.serial)
            app = dev.preflight(preferred=args.consumer, graphics=True)
            src, _ = inputs_for(args, state)
            fw = firmware(src.resolve(), state, args.stock_kc, args.offline)
            if args.action == 'upgrade':
                import runtime_update
                return runtime_update.prepare(dev, app, state, fw, args)
            return reuse(dev, app, state, fw, args)
        need(args.disk, 'Provide --disk local.img[.zst|.gz]')
        need(args.disk.is_file(), 'Only an existing local image is accepted')
        if args.action == 'pack':
            out = args.output or companion(args.disk)
            need(not out.exists() and not out.is_symlink(), 'Private ZIP already exists')
            source, raw_sha = inputs_for(args, state)
            src = firmware(source.resolve(), state, args.stock_kc, args.offline)
            return pack_inputs(src, out, raw_sha)
        need(not args.output, 'Use --output with pack only')
        args.firmware, args.raw_sha256 = inputs_for(args, state)
        verify_firmware(args.firmware)
        if args.action != 'offline':
            dev = Device(args.serial)
            preferred = args.consumer
            if path.exists():
                session = json.loads(path.read_text())
                need(session['serial'] == dev.serial and session['kit'] == sha(KIT/'SHA256SUMS'),
                     'Existing session uses a different device or kit. Choose a new --state directory.')
                need(not preferred or session['app'] == preferred, 'Existing session uses another client.')
                if session['stage'] != 'new':
                    preferred = session['app']
            app = dev.preflight(install=args.action == 'install', preferred=preferred, graphics=True)
            if not app:
                tool('keytool')
                tool('apksigner')
            print('Client:', app or 'will sign and install locally')
            if args.action == 'plan':
                print('Preflight only. Storage (KiB):', dev.shell('df -k /data/local/tmp'))
                return
        fw = firmware(args.firmware.resolve(), state, args.stock_kc, args.offline or args.action == 'offline')
        raw, digest = disk_source(args.disk, state, args.raw_sha256)
        sys.path.insert(0, str(KIT))
        from disk_layout import read_layout
        read_layout(raw, raw.stat().st_size)
        if args.action == 'offline':
            with tempfile.TemporaryDirectory(dir=state) as temp:
                bind(raw, fw, '/data/local/tmp/yudi-check/work.img', 1, args.consumer or APP, Path(temp)/'preview', args.network_dns)
            print('Offline assembly verified. No device or image download.')
            return
        install(dev, app, state, raw, digest, fw, args)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, KeyError, subprocess.CalledProcessError, zipfile.BadZipFile) as e:
        sys.exit(f'YUDI_STOP: {e}')
