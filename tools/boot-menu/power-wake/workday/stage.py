#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline host-only REC power change. No device, no changes to the release kit."""
import argparse
from pathlib import Path
import runpy
import shutil
import tempfile

HERE = Path(__file__).resolve().parent
POWER = HERE.parent
REL = Path('tools/boot-menu/power-wake')
ROOT = HERE.parents[3]
ORIGINAL = 'b9968cbb90ef075c4e5f6d3aa0e5184462598809ee6f10a7a5b2d84ed7da8017'
API = runpy.run_path(str(POWER/'stage.py'))
PAIR = runpy.run_path(str(POWER/'pair.py'))
encoded = runpy.run_path(str(POWER.parent/'wifi/route-guest.py'))['encoded']
require, sha, replace = API['require'], PAIR['sha'], API['replace']


def project():
    """Project the pinned host sampler. The wire and guest stay untouched."""
    require(sha(POWER/'host.h') == ORIGINAL, 'review changed sampler')
    s = (POWER/'host.h').read_text()
    s = replace(s, '    unsigned pending;', '''    unsigned pending;
    uint32_t wake_s; // Newest observed suspend, independent of the one-slot sample.''')
    s = replace(s, '        if (yp_stamp(', '''        int retry=0;
        if (yp_stamp(''')
    s = replace(s, '            yp_latest.sample=s;', '''            if (s.flags & YP_WAKE) {
                yp_latest.wake_s=s.boot_s;
                // One early fresh read if a resume interrupted or confused the gauge.
                retry=!yp_native(s);
            }
            yp_latest.sample=s;''')
    s = replace(s, '        boot.tv_sec+=YP_SECONDS;', '        boot.tv_sec+=retry ? 1 : YP_SECONDS;')
    s = replace(s, '    struct yp_sample s=yp_latest.sample;', '''    static uint32_t announced; // Only the single input writer touches this.
    const uint32_t wake=yp_latest.wake_s;
    struct yp_sample s=yp_latest.sample;''')
    s = replace(s, '    struct yp_record records[4];', '''    // Carry the notice once on a fresh sample. Never retry stale telemetry.
    s.flags&=~(unsigned)YP_WAKE;
    if (wake && wake!=announced && wake<=s.boot_s && t.tv_sec-wake<YP_TTL)
        s.flags|=YP_WAKE;
    struct yp_record records[4];''')
    return replace(s, '    (void)bridge_keyboard_append(k,fd,records,sizeof records);',
                   '''    if (bridge_keyboard_append(k,fd,records,sizeof records) && (s.flags&YP_WAKE))
        announced=wake;''')


def build(kit, power, anland, vulkan, out, desktop=None):
    """Compile only the bridge, prove the four-file delta in a temporary kit projection."""
    require(out.is_relative_to(ROOT/'out') and not out.exists(), 'choose new output under out/')
    r = PAIR['verify'](kit, power)
    old = r['bridge']
    with tempfile.TemporaryDirectory(dir=out.parent) as folder:
        tmp = Path(folder)
        rec = tmp/'rec'
        require(not any(f.is_symlink() for f in (kit/'rec').rglob('*')), 'unexpected linked installer')
        shutil.copytree(kit/'rec', rec)
        proj = rec/REL
        for f in ('joint.lock.json','pair.py','stage.py','host.h','wire.h'):
            require(sha(proj/f)==sha(POWER/f), 'installer differs: '+f)
        (proj/'host.h').write_text(project())
        # Reuse the exact linker/ABI closure against the main source checkout.
        src = tmp/'menu/power-wake'
        src.mkdir(parents=True)
        for f in ('host.h','wire.h'):
            shutil.copyfile(proj/f,src/f)
        (src.parent/'build-input-bridge.py').symlink_to(POWER.parent/'build-input-bridge.py')
        host = runpy.run_path(str(POWER/'stage.py'))['host']
        host.__globals__['HERE'] = src
        work = tmp/'link'
        work.mkdir()
        b = host(work,kit,anland,vulkan)
        for f in ('host.h','wire.h'):
            value = b['inputs'].pop(str((src/f).relative_to(ROOT)))
            require(value==sha(proj/f), 'cross-link input changed')
            b['inputs'][str(REL/f)] = value
        r['power']['host.h'] = sha(proj/'host.h')
        path = str(REL/'host.h')
        expected = dict(old, bridge=b['bridge'], inputs={**old['inputs'],path:r['power']['host.h']})
        require(expected==b and old['bridge']!=b['bridge'], 'unexpected bridge input or ABI delta')
        r['bridge'] = b
        folder = work/'power'
        (folder/'power.json').write_bytes(encoded(r))
        shutil.copyfile(power/'kc.bin', folder/'kc.bin')
        lock = dict(PAIR['locked'](),bridge_sha256=b['bridge'],receipt_sha256=sha(folder/'power.json'))
        (proj/'joint.lock.json').write_bytes(encoded(lock))
        check = runpy.run_path(str(proj/'pair.py'))
        require(check['verify'](kit,folder)==r,'projected kit failed')
        summary = dict(old=old['bridge'],new=b['bridge'],host=r['power']['host.h'],
                       base_kc=r['kc'],power=sha(folder/'power.json'),lock=sha(proj/'joint.lock.json'),
                       schema='workday-power-v1',installed=False,recipe=sha(HERE/'stage.py'))
        if desktop:
            summary['desktop_kc'] = check['desktop_pair'](*desktop)['kc_sha256']
        delta = tmp/'delta'
        for base,files in ((Path('rec')/REL,('host.h','joint.lock.json')),
                           (Path('power'),('display-bridge','power.json'))):
            (delta/base).mkdir(parents=True)
            for f in files:
                shutil.copy((folder if base==Path('power') else proj)/f, delta/base/f)
        (delta/'check.json').write_bytes(encoded(summary))
        delta.rename(out)
        print(encoded(summary).decode(),end='')


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ('kit','power','anland','vulkan','out'):
        parser.add_argument(arg,type=Path)
    parser.add_argument('--desktop',nargs=2,type=Path,metavar=('GUEST','UI'))
    a = parser.parse_args()
    build(a.kit.resolve(),a.power.resolve(),a.anland.resolve(),a.vulkan.resolve(),
          a.out.resolve(),a.desktop)
