# SPDX-License-Identifier: MIT
"""Apply only the PHY and subfamily corrections to the cold-attachment station."""
from pathlib import Path
import runpy
from hashlib import sha256

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE.parent/'bsd/stage.py'))


def stage(output):
    wifi = BASE['stage'](output)
    unit, port = wifi/'station-probe.cpp', wifi/'skywalk-port.inc'
    if (sha256(unit.read_bytes()).hexdigest() != '317bb875560bea95135407a796ef5d187e64b8934f86d47f675073120a06c59a' or
            sha256(port.read_bytes()).hexdigest() != '97a7443817298813fcb1da59944faa5abd75c736d9fc4f26d3944f36b4c54c6b'):
        raise ValueError('review changed controller and port')
    edit = BASE['BASE']['PARENT']['edit']
    signature = 'class YudiStationProbe final : public IO80211InfraProtocol {'
    edit(unit,signature,(HERE/'medium.inc').read_text()+'\n'+signature)
    edit(unit,'    if (!IO80211InfraProtocol::initRadio(parent, &address) ||',
         '    if (!ywPublishMedia(parent) || !IO80211InfraProtocol::initRadio(parent, &address) ||')
    copy = '    __builtin_memcpy(q.registration + YW_REG_MAC, q.station.addr, sizeof q.station.addr);'
    edit(port,copy,'    if (!ywStationMedia(q.registration)) return kIOReturnBadArgument;\n'+copy)
    return wifi
