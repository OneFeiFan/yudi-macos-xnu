#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pack public REC verification inputs only. Never traverse an SDK or a build tree."""
from pathlib import Path
import argparse
import json
import runpy
import shutil
import tempfile

ROOT = Path(__file__).resolve().parents[2]

# Keep the original paths. Bridge and KC receipts use source-relative names.
FILES = {
    '': 'LICENSE',
    'vendor/anland': 'LICENSE SOURCE.md common/protocol.h',
    'manifests': 'rec-inputs.json',
    'magisk': 'launch.sh',
    'tools': 'build-kmods.sh',
    'tools/installer/network': 'xnu_net.c rec-files.h',
    'tools/boot-menu/files': '''pick.hpp pick-ui.py pick-net.h pick-stage.py build-pick.sh
        owner.h flow.h exchange.c authorize.c rec-files-route.patch xnu-net-flow.patch
        Exchange.command choose.pl README.md''',
    'tools/installer': 'select-kit.sh stop-guest.sh',
    'tools/boot-menu': '''input-pair.py rec-local.py rec-memory.py rec-radio.py rec-wlan.py rec-files.py prepare.py check-ramdisk.py recovery-kit.py
        orangefox.patch first-use.patch idle-mtp.patch yudi-once.hpp yudi-recovery.sh frames.sh
        storage/preflight.sh build-input-bridge.py check-runtime.py''',
    'tools/boot-menu/memory': 'build.sh account.c',
    'tools/boot-menu/power-wake': 'pair.py joint.lock.json host.h guest.h wire.h stage.py joint.py',
    'tools/boot-menu/files/onboard': 'kit.py desktop.md desktop.lock.json',
    'tools/boot-menu/wifi/switch/menu': 'release.py release.lock.json rescan.lock.json family.lock.json',
    'tools/boot-menu/wifi/desktop': 'paired.lock.json rescan.lock.json family.lock.json decision.h',
    'tools/boot-menu/wifi/approve': 'start.patch yudi-approve.hpp',
    'tools/boot-menu/wifi/approve/producer': 'stage.py permit.patch permit.inc',
    'tools/boot-menu/wifi/approve/scan': 'build.sh offers.c',
    'tools/boot-menu/wifi/lease': 'hook.sh lease.patch supervisor.inc base.json stage.py',
    'tools/boot-menu/wifi': '''scan-client.c scan-guest.cpp scan-once.cpp scan-abi.h
        build.sh scan-host.patch scan-station.patch ubuntu-arm64.sha256 wpa.config
        scan-client.h wcl-scan.h scan-run.inc scan.c scan.h scan-host.h scan-slot.h
        guest.sh auto.sh lease.sh link.sh radio.sh build-scan-kc.py controller-abi.py
        leave-slot.h leave.patch leave-radio.inc leave-producer.inc leave-stage.py leave-pair.py after-disk.patch
        xnu-net-route.patch route-guest.py route-guest.lock.json''',
    'source/xnulinux/kexts/XnuEthernet': 'XnuEthernet.cpp XnuEthernet.json',
    'source/xnulinux/kexts/XnuInput': '''XnuInput.cpp XnuInput.json YudiPenHID.h
        YudiKeyboardHID.h YudiPenWire.h''',
    'source/xnulinux/xnu-patches/include': 'linux64.h linux64_abi.h',
    'source/graphics/display-bridge': '''anland_device.h bridge-idle.h bridge-input.h bridge-keyboard.h
        bridge-pen.h display_gpu.c display_gpu.h display_viewport.h mac-anland-fixed-shared.c
        shared_scanout.h yudi_dma16_ioctl.h''',
}


def pack(dest):
    if dest.exists() or dest.is_symlink():
        raise ValueError('Use a new REC input directory')
    paths = {Path(folder)/name for folder, names in FILES.items() for name in names.split()}
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp)/'rec'
        for rel in sorted(paths):
            src = ROOT/rel
            if not src.is_file() or src.resolve() != src:
                raise ValueError(f'Missing or linked REC source {rel}')
            out = stage/rel
            out.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(src,out)
        menu = stage/'tools/boot-menu'
        recipe = runpy.run_path(str(menu/'recovery-kit.py'))
        for item in recipe['SCRIPTS'].values():
            if item.relative_to(stage) not in paths:
                raise ValueError('Installer is missing '+item.name)
        recipe['MENU']['source_patch'](True)
        scanner = runpy.run_path(str(menu/'wifi/build-scan-kc.py'))
        scanner['input_sources']()
        pair = runpy.run_path(str(menu/'input-pair.py'))
        pins = json.loads((stage/'manifests/rec-inputs.json').read_text())['pen_input_sha256']
        for name, expected in pins.items():
            if Path(name) not in paths or pair['sha'](stage/name) != expected:
                raise ValueError('Stale REC source '+name)
        stage.rename(dest)
    print('Independent recovery verification inputs:',len(paths))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    pack(parser.parse_args().output.absolute())
