# SPDX-License-Identifier: MIT
"""Support already-on SET_POWER in an opt-in 26B123 projection."""
from hashlib import sha256
from pathlib import Path
import runpy
import shutil

HERE=Path(__file__).resolve().parent
PARENT=runpy.run_path(str(HERE.parent/'logger/stage.py'))


def stage(output):
    folder=PARENT['stage'](output)
    cpp=folder/'controller-probe.cpp'
    if sha256(cpp.read_bytes()).hexdigest()!='ba3a56fe5a66492e9e8d3758f4ec5dfb3f4104421b56a8634812db10d857101c':
        raise ValueError('unexpected controller')
    signature='    IOReturn setPOWER(IO80211SkywalkInterface *, apple80211_power_data *) override'
    PARENT['edit'](cpp,signature+'\n        { return kIOReturnUnsupported; }',signature+';')
    shutil.copyfile(HERE/'already-on.inc',folder/'already-on.inc')
    marker='IOReturn YudiWifiAbi::getPOWER('
    PARENT['edit'](cpp,marker,'#include "already-on.inc"\n\n'+marker)
    return folder
