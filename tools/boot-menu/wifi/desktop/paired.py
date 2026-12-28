#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Link explicit foreground WLAN decisions with the already paired power and HID input."""
import argparse
from pathlib import Path
import runpy
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
WIFI = HERE.parent
POWER = WIFI.parent/'power-wake'
R = runpy.run_path(str(WIFI/'route-guest.py'))
P = runpy.run_path(str(POWER/'stage.py'))
PAIR = runpy.run_path(str(POWER/'pair.py'))
sha, need = R['sha'], R['require']
STATION = 'a2f67a530a4ad408e1d6a9f34e3ebd6adb942ba6c3e7fae335ace5b29f526af1'


def inputs():
    return {name:sha(HERE/name) for name in
            ('decision.h','decision.inc','station.patch','stage.py','paired.py')}


def link(kit,stock,tree,net,pen,route,power,output):
    need(ROOT/'out' in output.parents and not output.exists(),'choose a fresh path in out')
    kernel = kit/'kernel'
    base = R['verify'](kernel, route, pen, variant=R['RESUME'])
    sources = R['_sources'](R['RESUME'])
    before = inputs()
    parent = PAIR['verify'](kit,power)
    need(sources==base['inputs'] and base['kc']==parent['route'] and
         base['pair']==parent['pen'],'different WIFI-15 or input set')
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as temp:
        work = Path(temp)
        for n in ('input','network','pair'):
            (work/n).mkdir()
        obj, driver = P['guest'](work/'input', tree, net)
        need(driver==parent['input'],'different power and HID object')
        report = R['_compile'](kernel,stock,tree,net,pen,work/'network',R['RESUME'],
                               power_object=obj,desktop=True)
        expected = dict(base['objects'])
        expected['station-probe.o'] = STATION
        need(report['objects']==expected and report['transport']==base['transport'] and
             report['prelink_count']==base['prelink_count'] and
             report['prelink_personalities']==['XnuEthernet','YudiWifiAbi'] and
             report['vtable_report']==base['vtable_report'],'unexpected ABI or object change')
        pair = work/'pair'
        kc = pair/'kc.bin'
        (work/'network/test.kc').rename(kc)
        parser = runpy.run_path(str(kernel/'scripts/fileset_kc.py'))['Kernelcache']
        slots = R['inspect'](kernel,pair,power,parser)
        battery = P['check_battery'](kernel,kc)
        need(slots==base['slot_checks'] and battery==parent['fileset']['battery'],
             'HID, WLAN or battery ABI changed')
        data = kc.read_bytes()
        image = parser(data)
        def text(name):
            seg, = (s for s in image.macho(R['PREFIX']+name)['segments'] if s['name']=='__TEXT')
            return data[seg['fileoff']:seg['fileoff']+seg['filesize']]
        need(all(k in text('XnuEthernet') for k in (b'YudiWirelessPending\0',b'YudiWirelessDecision\0'))
             and all(k in text('XnuInput') for k in (b'YudiBatteryPercent\0',b'YudiPowerHostUTC\0')),
             'decision or power path missing')
        need(before==inputs() and sources==R['_sources'](R['RESUME']) and
             parent==PAIR['verify'](kit,power), 'input changed during link')
        result = dict(schema='desktop-power-v1', deployed=False, inputs=before,
                      parent=sha(power/'power.json'), parent_kc=parent['kc'],
                      bridge=parent['bridge']['bridge'], power_object=driver['object'],
                      wifi15=base['kc'], station=STATION, slots=slots, battery=battery,
                      kc=sha(kc), unchanged_drivers=R['DRIVERS'][:-2])
        (pair/'desktop.json').write_bytes(R['encoded'](result))
        pair.rename(output)
        print('desktop and power candidate',result['kc'],sha(output/'desktop.json'))


if __name__=='__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('kit','stock','tree','net','pen','route','power','output'):
        cli.add_argument(name,type=Path)
    args = cli.parse_args()
    need(not args.output.is_symlink(),'symlinked destination')
    link(**{k:v.resolve() for k,v in vars(args).items()})
