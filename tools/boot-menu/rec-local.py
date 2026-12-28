# SPDX-License-Identifier: MIT
"""Offline reuse of a private installation. Never source or extract an old launcher."""
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil
import stat
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
IDS = ('disk', 'disk_inode', 'disk_bytes', 'consumer', 'root_uuid', 'boot_uuid', 'preboot_uuid')
META = {'WORK-DISK', 'start.sh', 'boot-probe.sh', 'sha256.installed', 'GRAPHICS', 'MACOS-BUILD'}


def need(ok, message):
    if not ok:
        raise ValueError('REC local: ' + message)


def regular(path):
    need(stat.S_ISREG(path.lstat().st_mode), 'regular files required')
    return path


def sha(path):
    h = hashlib.sha256()
    with regular(path).open('rb') as f:
        for block in iter(lambda: f.read(1024*1024), b''):
            h.update(block)
    return h.hexdigest()


def small(path):
    need(regular(path).stat().st_size <= 65536, 'unexpected metadata size')
    return path.read_bytes()


def digest(data):
    return hashlib.sha256(data).hexdigest()


def metadata(path, expected, *, check_all=False):
    # Installation state reads only bounded metadata. Preflight additionally
    # streams file hashes. Neither path unpacks or runs any archived code.
    fields = META | ({'REC-INPUT.json', 'REC-INPUT.sha256'} if check_all else set())
    hashes = {}
    need(regular(path).stat().st_size <= 512 << 20 and sha(path) == expected, 'archive mismatch')
    result = {}
    with tarfile.open(path, 'r|gz') as archive:
        for n, item in enumerate(archive):
            name = item.name.removeprefix('./')
            need(n < 4096 and item.offset_data + item.size <= 1 << 30 and
                 (item.isdir() or item.isfile()) and not item.issparse() and
                 not Path(name).is_absolute() and '..' not in Path(name).parts, 'bad archive')
            if check_all and item.isfile():
                need(name not in hashes and str(Path(name)) == name and name != '.', 'ambiguous file')
                hashes[name] = None
            if name in fields:
                need(name not in result and item.isfile() and 0 <= item.size <= 1 << 20,
                     'ambiguous metadata')
                result[name] = archive.extractfile(item).read()
                if check_all:
                    hashes[name] = digest(result[name])
            elif check_all and item.isfile():
                h = hashlib.sha256()
                stream = archive.extractfile(item)
                for block in iter(lambda: stream.read(1024*1024), b''):
                    h.update(block)
                hashes[name] = h.hexdigest()
    need(result.keys() == fields, 'incomplete release metadata')
    return result, hashes


def verified_table(data, launcher):
    start = data['start.sh'].decode().splitlines()
    sums = data['sha256.installed']
    need(digest(data['start.sh']) == launcher and
         '''test "$(sha256sum sha256.installed | cut -d ' ' -f1)" = '''+digest(sums) in start,
         'launcher mismatch')
    table = {}
    for line in sums.decode().splitlines():
        value, sep, name = line.partition('  ')
        need(sep and name not in table and re.fullmatch('[0-9a-f]{64}', value), 'bad release table')
        table[name] = value
    return start, table


def previous(folder, kit, firmware):
    record = json.loads(small(folder/'session.json'))
    need(isinstance(record, dict) and record.get('stage') == 'started'
         and record.get('observed_tag') == record.get('tag')
         and re.fullmatch(r'zero-diag-installer-[0-9a-f]{16}', str(record.get('tag')))
         and re.fullmatch(r'/data/local/tmp/yudi-kit-[0-9a-f]{20}', str(record.get('dir'))),
         'use the original installation state after a confirmed desktop launch')
    launcher = record['launcher']
    need(isinstance(launcher, str) and re.fullmatch('[0-9a-f]{64}', launcher), 'launcher digest')
    revision = 'kit-'+launcher[:16]
    root = folder/'prepared'
    need(small(root/'candidate.conf') ==
         f'revision={revision}\nlauncher_sha256={launcher}\n'.encode(), 'selection mismatch')
    data, _ = metadata(root/(revision+'.tar.gz'), record['archive'])
    start, table = verified_table(data, launcher)
    need(all(table.get(k) == digest(data[k]) for k in META-{'sha256.installed', 'start.sh'})
         and data['GRAPHICS'] == b'b13\n' and data['MACOS-BUILD'] == b'26B123\n'
         and table.get('guest/yudi-payload.img') == sha(kit/'guest/release/yudi-payload.img')
         and table.get('firmware/trustcache.bin') == sha(firmware/'trustcache.bin'),
         'different original release, payload or firmware')
    disk = record.get('reuse', record['dir']+'/work.img')
    inode, size, app = record['inode'], record['bytes'], record['app']
    probe = data['boot-probe.sh'].decode()
    need(f'export YUDI_WORK_DISK={disk} YUDI_CONSUMER={app}' in start
         and data['WORK-DISK'].decode() == f'{disk}\n' and f'disk={disk}' in probe.splitlines()
         and f'''test "$(stat -c '%h %i %s' "$disk")" = "1 {inode} {size}" || fail ''' in probe,
         'disk or consumer identity differs')
    ids = dict(disk=disk, disk_inode=inode, disk_bytes=size, consumer=app)
    for key in ('root_uuid', 'boot_uuid', 'preboot_uuid'):
        values = re.findall(r'\b'+key+r'=([^\s]+)', probe)
        need(len(values) == 1, 'missing or ambiguous volume identity')
        ids[key] = values[0]
    return ids


def names():
    recipe = runpy.run_path(str(HERE/'recovery-kit.py'))
    files = runpy.run_path(str(HERE/'input-pair.py'))['kit_names'](recipe)
    return {
        'firmware': ('kc.bin', 'trustcache.bin', 'trustcache-manifest.json'),
        'guest': ('kc.bin', 'probe.json'),
        'bridge': ('bridge.json', 'display-bridge'),
        'image': ('recovery.img', 'SHA256SUMS', 'ramdisk.sha256', 'kit/SHA256SUMS',
                  *('kit/'+name for name in sorted(files))),
        'pen': ('kc.bin', 'XnuInput.o', 'evidence.json'),
        'scan': ('kc.bin', 'probe.json'),
    }


def inventory(roots, output=None):
    table = {}
    for group, entries in names().items():
        root = roots[group].resolve(strict=True)
        for name in entries:
            src = regular(root/name)
            need(src.resolve() == src, 'symlinked input')
            rel = group+'/'+name
            if output:
                dst = output/rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(src, dst)
                dst.chmod(0o600)
                src = dst
            table[rel] = sha(src)
    return table


def configure(args, kit, stack, validate_disk):
    """Return a publisher to be called only after normal end-to-end verification."""
    src, dest = args.rec_local, args.save_rec_local
    need(args.output and (src or args.rec_guest) and not any((args.check, args.core_only, args.recovery_wifi,
         args.rec_scan_pair, args.network_dns)), 'requires full embedded REC preparation')
    if src or args.rec_state:
        need(not any(getattr(args, k) is not None for k in (*IDS, 'disk_image')),
             'do not override disk, volume or app identity')
    if src:
        need(not any((args.rec_state, dest, args.firmware, args.rec_guest, args.rec_inputs)),
             'do not mix saved and explicit inputs')
        need(src.is_dir() and not src.is_symlink() and not src.stat().st_mode & 0o077,
             'keep the local set in a private directory (0700)')
        raw = small(src/'local.json')
        need(small(src/'local.sha256') == (digest(raw)+'  local.json\n').encode(), 'receipt mismatch')
        record = json.loads(raw)
        need(isinstance(record, dict) and record.get('format') == 'yudi-rec-1'
             and record.get('kit') == sha(kit/'SHA256SUMS'), 'different installer')
        ids = record['binding']
        expected = names()
        need(all(not (src/k).is_symlink() for k in expected)
             and record.get('files') == inventory({k: src/k for k in expected}), 'changed local set')
    elif args.rec_state:
        args.firmware = args.firmware or args.rec_state/'firmware'
        ids = previous(args.rec_state, kit, args.firmware)
    else:
        ids = None
    if src or args.rec_state:
        need(isinstance(ids, dict) and set(ids) == set(IDS) and all(
             type(ids[k]) is (int if k in ('disk_inode','disk_bytes') else str) for k in IDS),
             'bad binding')
        validate_disk(**ids)
        for k, v in ids.items():
            setattr(args, k, v)
    if dest:
        need(args.firmware and args.rec_guest and args.rec_inputs, 'save the complete joint inputs')
        need(not dest.exists() and not dest.is_symlink() and not dest.resolve().is_relative_to(kit)
             and not args.output.resolve().is_relative_to(dest.resolve())
             and not dest.resolve().is_relative_to(args.output.resolve()), 'choose a separate new local directory')
        src = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=dest.parent, prefix='.rec-')))
        roots = dict(firmware=args.firmware, guest=args.rec_guest, **dict(zip(
            ('bridge', 'image', 'pen', 'scan'), args.rec_inputs)))
        table = inventory(roots, src)
    if src:
        args.firmware, args.rec_guest = src/'firmware', src/'guest'
        args.rec_inputs = tuple(src/k for k in ('bridge','image','pen','scan'))

    def publish():
        if dest:
            binding = {k: getattr(args, k) for k in IDS}
            binding['preboot_uuid'] = binding['preboot_uuid'] or binding['boot_uuid']
            record = dict(format='yudi-rec-1', kit=sha(kit/'SHA256SUMS'), binding=binding, files=table)
            receipt = src/'local.json'
            receipt.write_text(json.dumps(record, sort_keys=True, indent=2)+'\n')
            receipt.chmod(0o600)
            sums = src/'local.sha256'
            sums.write_text(sha(receipt)+'  local.json\n')
            sums.chmod(0o600)
            need(not dest.exists() and not dest.is_symlink(), 'destination exists')
            src.rename(dest)
    return publish


def check_pair(image, prepared):
    """Check a private preparation before changing recovery. Report no work disk IDs."""
    pair = runpy.run_path(str(HERE/'input-pair.py'))
    match = re.fullmatch(rb'revision=kit-([0-9a-f]{16})\nlauncher_sha256=([0-9a-f]{64})\n',
                         small(prepared/'candidate.conf'))
    need(match and match[1] == match[2][:16], 'invalid candidate selection')
    name = 'kit-'+match[1].decode()+'.tar.gz'
    control = small(prepared/'recovery.sh').decode()
    need(control.splitlines().count('target='+match[2].decode()) == 1, 'wrong recovery control')
    def expected(file):
        values = re.findall(r'(?m)^[ \t]*verify '+re.escape(file)+r' ([0-9a-f]{64})$', control)
        need(len(set(values)) == 1, 'missing or ambiguous transfer checksum')
        return values[0]
    for file in ('candidate.conf', 'stage-kit.sh', 'select-kit.sh'):
        need(sha(prepared/file) == expected(file), 'changed transfer input '+file)
    data, hashes = metadata(prepared/name, expected(name), check_all=True)
    _, table = verified_table(data, match[2].decode())
    hashes.pop('start.sh')
    hashes.pop('sha256.installed')
    need(table == hashes and data['GRAPHICS'] == b'b13\n' and data['MACOS-BUILD'] == b'26B123\n',
         'runtime inventory or profile mismatch')
    receipt = json.loads(data['REC-INPUT.json'])
    need(isinstance(receipt, dict) and receipt.get('schema') == 1 and
         receipt.get('protocol') == pair['WIRE'] and
         receipt.get('kc_sha256') == hashes['firmware/kc.bin'] and
         receipt.get('bridge_sha256') == hashes['bin/display-bridge'], 'incompatible KC or bridge')
    wifi = runpy.run_path(str(HERE/'rec-wlan.py'))['check_binding'](receipt,hashes)
    image_sha, ram = pair['check_image'](image)
    extras = pair['PICK_FILES'] if pair['PICK_FILES'][0] in ram else ()
    approval = pair['OFFER'] in ram
    if approval:
        need(wifi=='route-v2','wireless menu without a managed station')
        extras += (pair['OFFER'],)
    onboard = pair['FIRST'][0] in ram
    if onboard:
        need(approval and all(k in ram for k in pair['FIRST']), 'incomplete first fetch resources')
        extras += pair['FIRST']
    api = runpy.run_path(str(HERE/'rec-files.py'))
    exchange = api['binding'](receipt,hashes,ram)
    companion = onboard and api['has_client'](ram[pair['FIRST'][1]])
    ordered = pair['switch_api']()['binding'](receipt,hashes,ram)
    need(receipt.get('recovery_sha256') == image_sha and
         data['REC-INPUT.sha256'] == ''.join(ram[k]+'  /'+k+'\n' for k in pair['RAM_FILES']+extras).encode(),
         'wrong recovery image for this startup package')
    binary = image/'kit/device/xiaomi/yudi/recovery/root/system/bin/yudi-native-display'
    need(sha(binary) == ram['system/bin/yudi-native-display'], 'display overlay differs')
    feature = b'YUDI_REC_ACCESSIBILITY=1' in binary.read_bytes()
    return dict(archive=name, wifi=wifi, desktop=receipt.get('desktop',{}).get('schema','off'),
                power=receipt.get('power',{}).get('schema','off'),
                bundled_wifi_client=companion,
                onboard='finder-once-v1' if onboard else 'off', approval='two-open' if ordered else 'one-open' if approval else 'off',
                exchange=exchange, recovery=image_sha, files=len(table), ramdisk=len(ram),
                shortcut='compiled' if feature else 'absent')


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Check local image and prepared kit. No tablet access.')
    parser.add_argument('--check-pair',nargs=2,metavar=('IMAGE_DIR','PREPARED_DIR'),type=Path,required=True)
    try:
        print('YUDI_REC_PAIR_OK',json.dumps(check_pair(*parser.parse_args().check_pair),sort_keys=True))
    except (OSError,ValueError,KeyError,EOFError,tarfile.TarError) as error:
        parser.error(str(error))
