# SPDX-License-Identifier: MIT
"""Select native WLAN for one reviewed KC. Edit only the disposable installer."""
from hashlib import sha256
from pathlib import Path

PANEL = Path('rec/tools/boot-menu')
BIND = Path('device-launch/bind-candidate.py')
CHECK = PANEL/'rec-local.py'
KC = '2da6c60fa8a5845152a3bf51e5d73bc26f2cb31f8d3f6054703dbde9d6fb090c'
CURRENT = """    # The family receipt is the only reviewed native station contract. Older
    # projections retain the host radio and ordinary Ethernet transport."""
EXPLICIT = '''    # Keep older selections intact. An unpaired ON image must not become
    # a successfully prepared host-only radio.
    native_on = required['firmware/kc.bin'] == '%s'
    if native_on and (not (root/'WIFI-ONCE').is_file() or not (root/'REC-INPUT.json').is_file()):
        raise ValueError('Missing ON native station inputs')''' % KC
OLD = """        if desktop.get('schema') == 'desktop-family-v1':
            lock = json.loads(pin.read_text())"""
ADD = """        if native_on or desktop.get('schema') == 'desktop-on-v1':
            pair = pin.with_name('paired.lock.json')
            pin = pin.parents[1]/'queue/assoc/on.lock.json'
            if (not native_on or digest(pin) != 'eab7cfacc52a1a7a777407d6766b649bef73c6dea510fed7b7fa9bd058ab8952'
                    or digest(pair) != 'f4d5f105efd2eb7efdc348cf933bbedbb2bf121a4b53d958bc99b31fb9a9b9c0'
                    or desktop != {**json.loads(pair.read_text()), **json.loads(pin.read_text())}):
                raise ValueError('Unexpected ON desktop receipt')
        if desktop.get('schema') in ('desktop-family-v1','desktop-on-v1'):
            lock = json.loads(pin.read_text())"""
ANCHOR = """    wifi = runpy.run_path(str(HERE/'rec-wlan.py'))['check_binding'](receipt,hashes)"""
GUARD = '''    if receipt['kc_sha256'] == '%s':
        marker = b'set -- "$@" rec_wifi=1 rec_wifi_native=1'
        probe = data['boot-probe.sh']
        need(receipt.get('desktop',{}).get('schema') == 'desktop-on-v1' and
             probe.count(b'rec_wifi_native=') == 1 and
             sum(line.strip()==marker for line in probe.splitlines()) == 1,
             'missing native station mode')''' % KC


def update(installer, hashes, pin, single):
    binder, local = installer/BIND, installer/CHECK
    pin(binder,'1ba58cc74c78aeae86fa64e1ff21037e4cc32b5dff9cd35ba3bcf884d6b22ae2')
    pin(local,'a55a20a5ba91a240a7b1b6cae531e7ad737b20b62c6fd2ba40bf58226ae031da')
    binder.write_text(single(single(binder.read_text(), CURRENT, EXPLICIT), OLD, ADD))
    local.write_text(single(local.read_text(), ANCHOR, GUARD+'\n'+ANCHOR))
    for name in (BIND,CHECK):
        hashes['./'+str(name)] = sha256((installer/name).read_bytes()).hexdigest()
