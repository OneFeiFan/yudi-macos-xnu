#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline pairing of an actual yudi recovery, Linux bridge, and pen + scan KC."""
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil
import stat
import struct
import subprocess
import tempfile
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
SCRIPT_MARKERS = {
    'yudi-native-display': (b'NVTCapacitivePenP81c', b'NVTCapacitivePenM80p', b'pmic_resin'),
    'yudi-recovery.sh': (b'YUDI_REC1', b'YUDI_RECOVERY_PRESENTED', b'yudi-storage.sh'),
    'yudi-select.sh': (b'restore-reviewed',), 'yudi-storage.sh': (b'YUDI_STORAGE1',),
    'yudi-launch.sh': (b'active.conf',), 'yudi-stop.sh': (b'xnu',), 'yudi-frames.sh': (b'YUDI_SHARED_FRAME',),
}
THEME = ('twres/pages/reboot.xml', 'twres/languages/en.xml', 'twres/languages/zh_CN.xml')
MARKERS = {'system/bin/recovery': (b'yudiStatus', b'.recovery-result', b'YUDI_REC1', b'yudiRestore',
                                    b'/system/bin/yudi-select.sh', b'restore-reviewed'),
           **{'system/bin/'+name: markers for name, markers in SCRIPT_MARKERS.items()},
           **{name: (b'yudi_status', b'yudi_restore') for name in THEME}}
RAM_FILES = tuple(MARKERS)
OFFER = 'system/bin/yudi-wifi-offers'
PICK_DIR = 'system/bin/yudi-files'
PICK_FILES = tuple(PICK_DIR+'/'+n for n in
                   ('ld-linux-aarch64.so.1','libc.so.6','libcrypto.so.3','yudi-file-picked'))
FIRST = (PICK_DIR+'/yudi-file-first', PICK_DIR+'/Yudi-Exchange.zip')
READ_ONLY = (*PICK_FILES[1:3],FIRST[1])
WIRE = dict(tablet_events=[13,14,15,16], record_bytes=8, records_per_sample=3, type=0x5950)
ANLAND = 'c1f3916fc10f1c13b862e0672b7d2ed5c7d7b80d'


def require(test, msg):
    if not test:
        raise ValueError('REC input: ' + msg)


def sha(path):
    require(path.is_file() and not path.is_symlink(), 'missing regular file ' + path.name)
    with path.open('rb') as f:
        h = hashlib.sha256()
        for chunk in iter(lambda: f.read(1024*1024), b''):
            h.update(chunk)
        return h.hexdigest()


def checksums(path, expected):
    entries = {}
    for row in path.read_text().splitlines():
        digest, sep, name = row.partition('  ')
        require(sep and name not in entries and name in expected and re.fullmatch('[a-f0-9]{64}', digest),
                'bad checksum row in ' + path.name)
        entries[name] = digest
    require(set(entries) == set(expected), 'incomplete ' + path.name)
    return entries


def cpio_files(stream, names=RAM_FILES):
    """Read mkbootfs newc in memory. Never extract paths from the ramdisk."""
    entries = {}
    total = 0
    pick_dir = False
    while True:
        header = stream.read(110)
        require(len(header) == 110 and header[:6] == b'070701', 'expected a newc ramdisk')
        mode, size, n = (int(header[6+8*i:14+8*i], 16) for i in (1, 6, 11))
        total += 110 + n + size
        require(1 < n <= 4096 and 0 <= size and total <= 512*1024*1024, 'invalid entry length')
        raw = stream.read(n)
        require(raw.endswith(b'\0') and b'\0' not in raw[:-1], 'invalid filename')
        name = raw[:-1].decode('utf-8').removeprefix('./')
        stream.read(-(110+n) % 4)
        if name == 'TRAILER!!!':
            require(size == 0 and set(entries) == set(names), 'incomplete recovery')
            require(pick_dir == (PICK_FILES[0] in names), 'file controller directory mismatch')
            return entries
        if name==OFFER:
            require(name in names and not mode & 0o022 and
                    int(header[22:30],16)==0, 'untrusted recovery scan executable')
        if name==PICK_DIR or name.startswith(PICK_DIR+'/'):
            uid,gid = (int(header[6+8*i:14+8*i],16) for i in (2,3))
            mask = 0o050 if gid==2000 else 0o005
            require(uid==0 and not mode & 0o7022, 'unsafe file controller mode')
            if name==PICK_DIR:
                # mkbootfs uses 0751 for system/bin subdirectories. A named
                # executable needs search permission, no directory listing.
                require(not pick_dir and stat.S_ISDIR(mode) and mode & mask & 0o111,
                        'inaccessible file controller')
                pick_dir = True
            else:
                if name in FIRST:
                    expected = 0o644 if name==FIRST[1] else 0o755
                    require(gid==0 and stat.S_IMODE(mode)==expected and int(header[38:46],16)==1,
                            'wrong owner, mode or link count for first fetch')
                if name in READ_ONLY:
                    mask &= 0o444
                require(name in names and name in PICK_FILES + FIRST and mode & mask==mask,
                        'unpaired or unreadable helper')
        if name in names:
            require(name not in entries and stat.S_ISREG(mode) and 0 < size < 16*1024*1024,
                    'invalid or duplicate ' + name)
            if name.startswith('system/bin/') and name not in READ_ONLY:
                require(mode & 0o111, 'not executable ' + name)
            entries[name] = stream.read(size)
            require(len(entries[name]) == size, 'short ' + name)
        else:
            rest = size
            while rest:
                block = stream.read(min(rest, 65536))
                require(block, 'short ramdisk')
                rest -= len(block)
        stream.read(-size % 4)


def kit_names(recipe):
    menu, prefix = recipe["MENU"], recipe["RAMDISK"]
    expected = {"REVISIONS", menu["PATCH"], "yudi-device-menu.patch", "idle-mtp.patch"}
    expected.update(str(prefix/name) for name in (*recipe["SCRIPTS"], "yudi-native-display"))
    return expected


def kit_inputs(kit, *, dual=False):
    # The top level binds the kit's manifest. Verify every file it names
    # before using that manifest in a new export or binding a guest.
    recipe = runpy.run_path(str(HERE/'recovery-kit.py'))
    menu = recipe['MENU']
    prefix = recipe['RAMDISK']
    table = checksums(kit/'SHA256SUMS', kit_names(recipe))
    for name, digest in table.items():
        path = kit/name
        require(path.resolve() == kit.resolve()/name and sha(path) == digest, 'stale kit ' + name)
    pins = f"recovery={menu['FOX']}\ndevice={recipe['DEVICE']}\nvold={recipe['VOLD']}\n"
    patch = (kit/menu['PATCH']).read_bytes()
    require((kit/'REVISIONS').read_text() == pins and patch == menu['source_patch'](b'yudi_first_login' in patch)
            and table['idle-mtp.patch'] == sha(HERE/'idle-mtp.patch'), 'different recovery source')
    for name, path in recipe['SCRIPTS'].items():
        expected = sha(path)
        if dual and name=='yudi-recovery.sh':
            expected = switch_api()['select']('launcher', dual)['launcher']
        require(table[str(prefix/name)] == expected, 'different recovery script ' + name)
    return table


def first_actions(theme, binary, files, enabled, joint):
    markers = [name in binary for name in
               (b'yudi_onboard_review',b'onboard_accept',b'yudi-file-first',b'Yudi-Exchange.zip')]
    pages = theme.findall(".//page[@name='yudi_onboard_review']")
    if not enabled:
        require(not pages and not any(markers), 'first fetch missing resources')
        return []
    require(joint and all(markers) and len(pages)==1, 'incomplete first fetch menu')
    page = pages[0]
    require([x.text for x in page.findall(".//action[@function='yudiHost']")]==['onboard_accept'] and
            len(page.findall("slider/action[@function='yudiHost']"))==1 and
            [x.text for x in page.findall('text/text') if (x.text or '').startswith('YUDI_')]==
            ['YUDI_PRIVATE_NAME','YUDI_PRIVATE_CODE'], 'first fetch requires a separate confirmation')
    archive = files[FIRST[1]]
    runpy.run_path(str(HERE/'rec-files.py'))['has_client'](hashlib.sha256(archive).hexdigest())
    controller = files[FIRST[0]]
    require(controller.startswith(b'\x7fELF\x02\x01') and
            controller[18:20]==b'\xb7\0' and all(s in controller for s in
                (b'GET /get HTTP/1.1',b'first\0',b'Yudi-Exchange.zip',hashlib.sha256(archive).hexdigest().encode())),
            'wrong first fetch controller or Finder archive')
    return ['onboard','onboard_accept']


def joint_actions(theme, binary, approval):
    # Either the whole optional joint review is present, or none of it is.
    actions=['combined_scan','combined_previous','combined_next','combined_accept']
    pages=theme.findall(".//page[@name='yudi_combined_review']")
    markers=[v.encode() in binary for v in ['yudi_combined_review', *actions]]
    if not pages and not any(markers):
        return []
    require(approval and all(markers) and len(pages)==1, 'mismatched joint menu')
    page=pages[0]
    def controls(element, tag):
        return [x.text for x in element.findall(tag+"/action[@function='yudiHost']")]
    fields=[x.text for x in page.findall('text/text') if (x.text or '').startswith('YUDI_')]
    require(controls(theme,".//page[@name='yudi_pick_review']/button").count(actions[0])==1 and
            controls(page,'button')==actions[1:3] and controls(page,'slider')==actions[3:] and
            fields==['YUDI_PRIVATE_OPERATION','YUDI_PRIVATE_NAME','YUDI_PRIVATE_CODE',
                     'YUDI_WIFI_LABEL','YUDI_WIFI_DETAIL'], 'incomplete joint confirmation')
    return actions


def switch_api():
    return runpy.run_path(str(HERE/'wifi/switch/menu/release.py'))


def check_image(folder):
    sums = checksums(folder/'SHA256SUMS', ('recovery.img', 'kit/SHA256SUMS', 'ramdisk.sha256'))
    for name, digest in sums.items():
        require(sha(folder/name) == digest, 'stale ' + name)
    extended = PICK_DIR.encode()+b'/' in (folder/'ramdisk.sha256').read_bytes()
    approval = OFFER.encode() in (folder/'ramdisk.sha256').read_bytes()
    onboard = any(n.encode() in (folder/'ramdisk.sha256').read_bytes() for n in FIRST)
    required = RAM_FILES+(PICK_FILES if extended else ()) + ((OFFER,) if approval else ()) + (FIRST if onboard else ())
    ram = checksums(folder/'ramdisk.sha256', required)
    image = folder/'recovery.img'
    runpy.run_path(str(HERE/'check-ramdisk.py'))['check_image'](image)
    with image.open('rb') as img, tempfile.TemporaryFile() as packed:
        header = img.read(4096)
        length = struct.unpack_from('<I', header, 12)[0]
        packed.write(img.read(length))
        packed.seek(0)
        with subprocess.Popen(['lz4','-dc'], stdin=packed, stdout=subprocess.PIPE) as task:
            try:
                files = cpio_files(task.stdout,required)
                require(not task.stdout.read(4097).strip(b'\0') and not task.stdout.read(1), 'ramdisk tail')
            finally:
                task.stdout.close()
            require(task.wait() == 0, 'LZ4 decode')
    for name in required:
        require(hashlib.sha256(files[name]).hexdigest() == ram[name], 'wrong ramdisk ' + name)
    for script in SCRIPT_MARKERS:
        name = 'system/bin/'+script
        require(sha(folder/'kit/device/xiaomi/yudi/recovery/root'/name) == ram[name], 'stale overlay ' + name)
    switch = switch_api()
    dual = switch['armed'](ram)
    require(not dual or (onboard and approval), 'incomplete dual Wi-Fi recovery')
    kit_inputs(folder/'kit',dual=ram[switch['LAUNCH']] if dual else False)
    for name, markers in MARKERS.items():
        require(all(m in files[name] for m in markers), 'missing feature in ' + name)
    # The previous opt-in build had the shortcut but no first-use captions.
    # Never advertise a shortcut that the actual ramdisk cannot provide.
    menu = runpy.run_path(str(HERE/'prepare.py'))
    guided = b'yudi_first_login' in (folder/'kit'/menu['PATCH']).read_bytes()
    if guided:
        require(b'YUDI_REC_ACCESSIBILITY=1' in files['system/bin/yudi-native-display'],
                'keyboard hint without chassis shortcut')
    theme = ET.fromstring(files[THEME[0]])
    menu['check_first_use'](theme, guided)
    picks = [x.text for x in theme.findall(".//action[@function='yudiHost']") if x.text!='start']
    require((b'yudi_pick_review' in files['system/bin/recovery'])==extended and
            (b'/system/bin/yudi-files' in files['system/bin/recovery'])==extended,
            'file chooser not linked to this recovery')
    actions = ['inbox','pick','select']
    binary = files['system/bin/recovery']
    joint = joint_actions(theme,binary,approval)
    actions.extend(joint)
    actions.extend(first_actions(theme,binary,files,onboard,joint))
    actions.extend(switch['actions'](theme,binary,ram,dual))
    require((b'yudi_wifi_review' in files['system/bin/recovery'])==approval and
            (b'allow-once' in files['system/bin/recovery'])==approval, 'wireless approval and scanner differ')
    if approval:
        actions.extend(['wifi_scan','wifi_previous','wifi_next','wifi_accept'])
        require(extended and files[OFFER][:4]==bytes.fromhex('7f454c46') and
                b'/tmp/yudi-wifi/ctrl/wlan0' in files[OFFER] and
                len(theme.findall(".//page[@name='yudi_wifi_review']/slider/action[@function='yudiHost']"))==1,
                'incomplete wireless approval menu')
    if extended:
        require(guided and sorted(picks)==sorted(actions) and
                len(theme.findall(".//page[@name='yudi_pick_review']/slider/action[@function='yudiHost']"))==1 and
                all(files[n][:4]==b'\x7fELF' for n in PICK_FILES), 'incomplete file menu or controller')
    else:
        require(not picks,'unexpected file menu')
    for lang in THEME[1:]:
        menu['check_translations'](files[lang].decode(), guided)
    return sums['recovery.img'], ram


def export_joint(build, image, unpacked, verified_digest):
    """Publish only after build-recovery.sh verified AVB and unpacked the image."""
    output = build/'image'
    require(not output.exists() and not output.is_symlink(), 'output already exists')
    kit = build/'kit'
    table = kit_inputs(kit)
    ram = {name: sha(unpacked/name) for name in RAM_FILES}
    menu = runpy.run_path(str(HERE/'prepare.py'))
    expected = (Path('bootable/recovery')/menu['FILES'][1],
                Path('bootable/recovery')/menu['FILES'][2],
                Path('device/xiaomi/yudi/recovery/root')/RAM_FILES[-1])
    for name, source in zip(THEME, expected):
        require(ram[name] == sha(build/'inputs'/source), 'different prepared resource ' + name)
    with tempfile.TemporaryDirectory(dir=build, prefix='.pair-') as raw:
        stage = Path(raw)/'image'
        stage.mkdir()
        # Do not copy the build tree, unrelated outputs, keys or local records.
        for name in (*table, 'SHA256SUMS'):
            target = stage/'kit'/name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(kit/name, target)
        shutil.copyfile(image, stage/'recovery.img')
        require(sha(stage/'recovery.img') == verified_digest, 'image changed after verification')
        (stage/'ramdisk.sha256').write_text(''.join(f'{digest}  {name}\n' for name, digest in ram.items()))
        members = ('recovery.img', 'kit/SHA256SUMS', 'ramdisk.sha256')
        (stage/'SHA256SUMS').write_text(''.join(f'{sha(stage/name)}  {name}\n' for name in members))
        # Reopen the copied image using the exact same check as prepare-kit.
        require(check_image(stage) == (verified_digest, ram), 'export does not match verified image')
        stage.rename(output)
    print('YUDI_FOX_INPUT_READY', output, verified_digest)


def check_bridge(kit, runtime, folder):
    meta = json.loads((folder/'bridge.json').read_text())
    require(meta.get('schema') == 1 and meta.get('pen') is True and meta.get('protocol') == WIRE
            and meta.get('anland_commit') == ANLAND and meta.get('anland_tablet_sha256') ==
            '78f90046f878afc202cf31e5fe34490f4613f8fd922d9f64751bee439cb11bbf', 'wire protocol')
    original = sha(runtime/'bin/display-bridge')
    require(meta.get('original_sha256') == original and meta.get('bridge_sha256') != original
            and meta.get('bridge_sha256') == sha(folder/'display-bridge')
            and meta.get('runtime_sha256') == sha(kit/'host/yudi-host-runtime-linux-arm64.tar.gz'),
            'unexpected display bridge or runtime')
    pin = json.loads((ROOT/'manifests/rec-inputs.json').read_text())['pen_input_sha256']
    required = {'source/graphics/display-bridge/'+name for name in
                ('mac-anland-fixed-shared.c','display_gpu.c','bridge-pen.h','bridge-keyboard.h','anland_device.h')}
    required.update(('source/xnulinux/kexts/XnuInput/YudiPenWire.h', 'vendor/anland/common/protocol.h'))
    required.update(('tools/boot-menu/build-input-bridge.py', 'tools/boot-menu/check-runtime.py'))
    builder = runpy.run_path(str(HERE/'build-input-bridge.py'))
    require(required <= meta['inputs'].keys() and
            {'lib/'+name for name in builder['LIBS']} == meta['libs'].keys(), 'incomplete bridge inputs')
    for root, table in ((runtime, meta['libs']), (ROOT, meta['inputs']), (ROOT, pin)):
        for name, expected in table.items():
            path = root/name
            require(not Path(name).is_absolute() and '..' not in Path(name).parts
                    and path.resolve().is_relative_to(root.resolve()) and sha(path) == expected, 'changed ' + name)
    # Re-read the actual files from this kit. A receipt alone cannot establish
    # that the bridge still uses the pen path and resolves its versioned imports.
    abi = builder['verify_abi'](runtime, folder/'display-bridge')
    require(all(meta.get(key) == value for key, value in abi.items()), 'bridge ABI receipt')
    return meta['bridge_sha256']


def stage(kit, runtime, guest, inputs, probe):
    bridge, image, pen, scan = inputs
    image_sha, ram = check_image(image)
    bridge_sha = check_bridge(kit, runtime, bridge)
    k = kit/'kernel'
    metadata = json.loads((k/'kernel.json').read_text())
    scanner = runpy.run_path(str(HERE/'wifi/build-scan-kc.py'))
    with tempfile.TemporaryDirectory() as tmp:
        pair = scanner['paired_input'](k, metadata, Path(tmp), pen, scan, probe['objects'], probe['inputs'])
    parser = runpy.run_path(str(k/'scripts/fileset_kc.py'))['Kernelcache']
    data = (guest/'kc.bin').read_bytes()
    require(hashlib.sha256(data).hexdigest() == probe['kc'] and b'YUDI_WLAN_RADIO' in data and
            b'YUDI_WLAN_ADDRESS' in data and
            b'YudiStationProbe' not in data and b'YudiWifiAbi' not in data, 'KC contents')
    scanner['verify_pair'](parser, data, scan, pair, metadata)
    require(probe.get('pair') == pair, 'stale input driver or radio object')
    shutil.copyfile(bridge/'display-bridge', runtime/'bin/display-bridge')
    require(sha(runtime/'bin/display-bridge') == bridge_sha, 'changed bridge during staging')
    receipt = dict(schema=1, recovery_sha256=image_sha, bridge_sha256=bridge_sha,
                   protocol=WIRE, kc_sha256=probe['kc'], **pair)
    (runtime/'REC-INPUT.json').write_text(json.dumps(receipt, sort_keys=True, indent=2)+'\n')
    (runtime/'REC-INPUT.sha256').write_text(''.join(ram[name]+'  /'+name+'\n' for name in (*RAM_FILES,*PICK_FILES,OFFER,*FIRST) if name in ram))
    print('REC input pair checked, recovery', image_sha[:12], 'bridge', bridge_sha[:12], 'KC', probe['kc'][:12])


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Internal export step for build-recovery.sh export-joint')
    for arg in ('build', 'image', 'unpacked'):
        parser.add_argument(arg, type=Path)
    parser.add_argument('digest')
    args = parser.parse_args()
    export_joint(args.build, args.image, args.unpacked, args.digest)
