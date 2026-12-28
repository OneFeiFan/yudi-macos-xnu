# SPDX-License-Identifier: MIT
"""Declare two reviewed station methods in the generated 26B123 protocol."""
from pathlib import Path
from hashlib import sha256
import runpy

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE.parent/'card/stage.py'))


def stage(output):
    wifi = BASE['stage'](output)
    unit, abi = wifi/'station-probe.cpp', wifi/'controller-abi.py'
    if (sha256(unit.read_bytes()).hexdigest() != '9e01d000598d49dced317807e8115362602bffe85f5fec56f4b35ed381d2b256'
            or sha256(abi.read_bytes()).hexdigest() != 'ecc49e1a8e48657e7984e81178f72c6d9d00d28c6f682ce1fe45794fe000ef3e'):
        raise ValueError('review 26B123 station projection')
    def edit(path, old, new):
        text = path.read_text()
        if text.count(old) != 1:
            raise ValueError('unexpected input '+path.name)
        path.write_text(text.replace(old, new))
    marker = "handled.update({603:"
    edit(abi, marker, "handled.update({488:'getOP_MODE', 490:'getSUPPORTED_CHANNELS', 603:")
    edit(abi, 'len(declined) == (194 if skywalk else 196)', 'len(declined) == (192 if skywalk else 196)')
    edit(abi, 'station_handlers=(7 if skywalk else 5)', 'station_handlers=(9 if skywalk else 5)')
    edit(abi, 'station_unimplemented=(194 if skywalk else 196)', 'station_unimplemented=(192 if skywalk else 196)')
    marker = '#include "station-decline.inc"'
    edit(unit, marker, marker+'''
    IOReturn getOP_MODE(apple80211_opmode_data *) override;
    IOReturn getSUPPORTED_CHANNELS(apple80211_sup_channel_data *) override;''')
    unit.write_text(unit.read_text()+'\n#ifndef YUDI_WIFI_LIFECYCLE_REPLAY\n'
                    +(HERE/'station.inc').read_text()+'#endif\n')
    return wifi
