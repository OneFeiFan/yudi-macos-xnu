#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Link an isolated, non-installable A -> B decision probe against the paired desktop KC."""
import argparse
from pathlib import Path
import runpy
import tempfile

HERE = Path(__file__).resolve().parent
DESKTOP = HERE.parents[1] / 'desktop'
BASE = runpy.run_path(str(DESKTOP / 'paired.py'))
ROOT, PAIR, POWER, ROUTE = (BASE[k] for k in ('ROOT', 'PAIR', 'P', 'R'))
sha, need = ROUTE['sha'], ROUTE['require']


def inputs():
    return {n: sha(HERE / n) for n in ('link.py', 'stage.py', 'after-leave.patch')}


def link(kit, stock, tree, net, pen, route, power, desktop, app, output):
    need(ROOT / 'out' in output.parents and not output.exists(), 'use fresh out/ destination')
    output.parent.mkdir(parents=True, exist_ok=True)
    kernel = kit / 'kernel'
    radio = ROUTE['verify'](kernel, route, pen, variant=ROUTE['RESUME'])
    parent = PAIR['verify'](kit, power)
    pinned = PAIR['desktop_pair'](desktop, app)
    old = ROUTE['read'](desktop / 'desktop.json')
    before = inputs()
    need(old['inputs'] == BASE['inputs']() and old['station'] == BASE['STATION'] and
         radio['inputs'] == ROUTE['_sources'](ROUTE['RESUME']) and
         old['wifi15'] == radio['kc'] == parent['route'] and radio['pair'] == parent['pen'],
         'different base inputs')
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        for part in ('input', 'net', 'probe', 'recipe/desktop'):
            (work / part).mkdir(parents=True)
        obj, driver = POWER['guest'](work / 'input', tree, net)
        need(driver == parent['input'], 'input driver changed')
        # Scope only the choice of stage recipe to this private runpy instance.
        # All receipt, firmware, recipe, transport and fileset checks use their
        # original source roots, including the source verification below.
        (work / 'recipe/desktop/stage.py').symlink_to(HERE / 'stage.py')
        compile_one = runpy.run_path(str(DESKTOP.parent / 'route-guest.py'))['_compile']
        compile_one.__globals__['HERE'] = work / 'recipe'
        report = compile_one(kernel, stock, tree, net, pen, work / 'net', ROUTE['RESUME'],
                             power_object=obj, desktop=True)
        station = report['objects']['station-probe.o']
        expected = dict(radio['objects'])
        expected['station-probe.o'] = station
        need(station != old['station'] and report['objects'] == expected and
             report['transport'] == radio['transport'] and
             report['prelink_count'] == radio['prelink_count'] and
             report['prelink_personalities'] == ['XnuEthernet', 'YudiWifiAbi'] and
             report['vtable_report'] == radio['vtable_report'], 'unrelated driver or ABI delta')
        probe = work / 'probe'
        kc = probe / 'kc.bin'
        (work / 'net/test.kc').rename(kc)
        parser = runpy.run_path(str(kernel / 'scripts/fileset_kc.py'))['Kernelcache']
        slots = ROUTE['inspect'](kernel, probe, power, parser)
        battery = POWER['check_battery'](kernel, kc)
        need(slots == radio['slot_checks'] == old['slots'] and
             battery == parent['fileset']['battery'] == old['battery'], 'HID, WLAN or power ABI delta')
        data = kc.read_bytes()
        image = parser(data)
        def has(driver, *names):
            seg, = (s for s in image.macho(ROUTE['PREFIX'] + driver)['segments'] if s['name'] == '__TEXT')
            text = data[seg['fileoff']:seg['fileoff'] + seg['filesize']]
            return all(n in text for n in names)
        need(has('XnuEthernet', b'YudiWirelessPending\0', b'YudiWirelessDecision\0') and
             has('XnuInput', b'YudiBatteryPercent\0', b'YudiPowerHostUTC\0'), 'missing power or decision endpoint')
        need(pinned == PAIR['desktop_pair'](desktop, app) and parent == PAIR['verify'](kit, power)
             and before == inputs() and old['inputs'] == BASE['inputs']()
             and radio['inputs'] == ROUTE['_sources'](ROUTE['RESUME']), 'source changed during link')
        result = dict(schema='rec-switch-guest-probe-v1', deployed=False, inputs=before,
                      pinned=pinned, station=station, slots=slots, battery=battery, kc=sha(kc),
                      unchanged_input=driver['object'], unchanged_drivers=ROUTE['DRIVERS'][:-2],
                      prelink_count=report['prelink_count'], objects=expected)
        need(result['kc'] != pinned['kc_sha256'], 'unexpected unchanged KC')
        (probe / 'switch.json').write_bytes(ROUTE['encoded'](result))
        kc.rename(probe / 'switch.kc')
        probe.rename(output)
        print('switch diagnostic', result['kc'], 'station', station)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ('kit', 'stock', 'tree', 'net', 'pen', 'route', 'power', 'desktop', 'app', 'output'):
        parser.add_argument(name, type=Path)
    args = parser.parse_args()
    need(not args.output.is_symlink(), 'symlinked output')
    link(**{k: v.resolve() for k, v in vars(args).items()})
