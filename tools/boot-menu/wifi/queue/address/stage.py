# SPDX-License-Identifier: MIT
"""26B123 single-link en2. Keep the immutable REC identity out of packet filters."""
from hashlib import sha256
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
PREVIOUS = runpy.run_path(str(HERE.parent / 'channels/stage.py'))
PINS = {
    'station-probe.cpp': '8fcc633420fe9c000b45f7bbad947d328f5cbea3722b2d3f7a63b582de935124',
    'controller-abi.py': 'decd5626f080aa0e510c7efe9cd1b23ea6cb92783b318e4b3383349c2a6799c3',
    'wifi-interface.inc': 'ca9a5dc5dd1982930585b18b819b6a4d1b7fb1b88579e053d5bf348481d36335',
    'skywalk-port.inc': '56240441b74b84eb7642cb0e67cd4a4914631aa0eeb10d0b939a067db7f34df4',
    'attach-port.inc': '075f917d50124c9d09ee10bfb3bfa61b1c14d8199560bfb218ed593534b0c3f5',
    'decision.inc': '35f443f5d36b57f5fdb089c8d96b97709139fb1f0402b387b7eac6671d5f2064',
}


def stage(output):
    f = PREVIOUS['stage'](output)
    for name, digest in PINS.items():
        if sha256((f / name).read_bytes()).hexdigest() != digest:
            raise ValueError('review address projection: ' + name)

    def edit(name, old, new, n=1):
        p = f / name
        s = p.read_text()
        if s.count(old) != n:
            raise ValueError('changed '+name+': '+old)
        p.write_text(s.replace(old, new))

    a = 'controller-abi.py'
    edit(a, '    declined = [', '    declined = [] if skywalk else [')
    edit(a, '192 if skywalk else 196', '191 if skywalk else 196', 2)
    edit(a, 'station_handlers=(9 if skywalk else 5)', 'station_handlers=(10 if skywalk else 5)')
    u = 'station-probe.cpp'
    edit(u, '        yw_station identity;', '        yw_station identity;\n        unsigned char endpoint[6];')
    edit(u, '    session->identity = identity;', '''    session->identity = identity;
    __builtin_memcpy(session->endpoint, identity.addr, 6);''')
    edit(u, 'enum class Action { decision,', 'IOReturn setEndpoint(const unsigned char *);\n    enum class Action { endpoint, decision,')
    edit(u, '#include "station-decline.inc"', '''#include "station-decline.inc"
    IOReturn setMacAddress(mloAddrArray &) override;''')
    edit(u, '    if (action==Action::decision)', '''    if (action==Action::endpoint)
        return station->setEndpoint(static_cast<const unsigned char *>(request));
    if (action==Action::decision)''')
    # getHW_ADDR stays the hardware identity. IO80211MacAddressAgent owns
    # the active BSD address. Keep queue re-creation and both directions
    # bound to that address even across a delayed BSD attach.
    edit('skywalk-port.inc', 'q.station.addr, sizeof q.station.addr', 'session->endpoint, sizeof session->endpoint')
    edit('attach-port.inc', 'session->identity.addr,6', 'session->endpoint,6')
    edit('wifi-interface.inc', 'session->identity.addr, 6', 'session->endpoint, 6', 4)
    # A private en2 address must not silently join via a globally addressed
    # REC station if the paired cold-start privacy step was unavailable.
    edit('decision.inc', '    else if (state==YW_READY && reply->action==YD_CONFIRM &&',
         '''    else if (reply->action==YD_CONFIRM && !(session->identity.addr[0] & 2) &&
             __builtin_memcmp(session->endpoint,session->identity.addr,6))
        rc=kIOReturnNotReady;
    else if (state==YW_READY && reply->action==YD_CONFIRM &&''')
    with (f/u).open('a') as out:
        out.write('\n'+(HERE/'station.inc').read_text())
    return f
