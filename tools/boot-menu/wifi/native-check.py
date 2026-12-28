#!/usr/bin/env python3
"""Offline 26B123 experiment. Keep Apple's WLAN family in a temporary KC.
No device access, no modification to the release recipe or its expected digest.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import runpy
import subprocess
import sys
import tempfile

FAMILY = 'com.apple.iokit.IO80211Family'
CLASSES = ('IO80211Controller', 'IO80211InfraInterface', 'IO80211SkywalkInterface',
           'IO80211InfraProtocol', 'IO80211ScanManager')


def check(kernel, stock, current):
    meta = json.loads((kernel / 'kernel.json').read_text())
    def read(path, expected):
        data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != expected:
            raise ValueError('Wrong KC for this kit: ' + path.name)
        return data

    parse = runpy.run_path(str(kernel / 'scripts/fileset_kc.py'))['Kernelcache']
    current_entries = set(parse(read(current, meta['result_sha256'])).entries)
    original = parse(read(stock, meta['stock_sha256']))
    if FAMILY not in original.entries or FAMILY in current_entries:
        raise ValueError('Expected original Wi-Fi family absent only in the hosted KC')
    flags = {'fki-extents-v1': ['--fki-extents'],
             'fki-loans-v1': ['--fki-extents', '--fki-loans']}[meta['memory_profile']]
    with tempfile.TemporaryDirectory() as tmp:
        result = Path(tmp) / 'offline-only.kc'
        for cmd in (['scripts/kc-build.py', stock, 'kernel-k27.macho', result,
                     '--keep', *meta['keep'], FAMILY, '--native',
                     *['drivers/' + name + '.json' for name in meta['drivers']]],
                    ['scripts/verify-hosted-kc.py', result, *flags]):
            subprocess.run([sys.executable, '-B', *cmd], cwd=kernel, check=True, stdout=sys.stderr)
        data = result.read_bytes()
    rebuilt = parse(data)
    extra = set(rebuilt.entries) - current_entries
    if extra != {FAMILY, 'com.apple.driver.corecapture'} or current_entries - set(rebuilt.entries):
        raise ValueError('Unexpected change in KC entries')
    # Check definitions rather than imported names. No assumptions about older
    # Intel Wi-Fi interfaces or vtable layout across releases.
    def definitions(kc):
        return {s for s, t, _, _, v in kc.symbols(kc.macho(FAMILY)) if t & 14 == 14 and v}
    symbols = definitions(rebuilt)
    if symbols != definitions(original):
        raise ValueError('Wi-Fi family definition set changed')
    interfaces = [n for n in CLASSES if f'__ZTV{len(n)}{n}' in symbols]
    if 'IO80211Controller' not in interfaces or 'IO80211InfraInterface' not in interfaces:
        raise ValueError('Missing WLAN controller or infrastructure interface')
    # Inventory candidate entry points only. Symbol presence does not prove an ABI.
    methods = sorted(s for s in symbols if s.startswith('__ZN') and re.search(
        r'IO80211(Controller|InfraInterface|InfraProtocol|SkywalkInterface|ScanManager)\d+'
        r'(attachInterface|getScanResult|getScanManager|setScanningState|getAssocState|setPowerState|getSSIDData)', s))
    return dict(base=meta['result_sha256'], experiment=hashlib.sha256(data).hexdigest(),
                before=len(current_entries), after=len(rebuilt.entries), added=sorted(extra),
                classes=interfaces, methods=methods, tested='offline link only')


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for arg in ('kernel', 'stock', 'current'):
        p.add_argument(arg, type=Path)
    a = p.parse_args()
    print(json.dumps(check(a.kernel.resolve(), a.stock.resolve(), a.current.resolve()), indent=2))
