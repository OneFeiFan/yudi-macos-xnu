# SPDX-License-Identifier: MIT
"""Controller capability reply on top of the exact wireless media projection."""
from pathlib import Path
from hashlib import sha256
import runpy

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE.parent/'media/stage.py'))


def stage(output):
    wifi = BASE['stage'](output)
    unit = wifi/'controller-probe.cpp'
    source = unit.read_text()
    if sha256(unit.read_bytes()).hexdigest() != '87335ddea29a5cd046ba837b408ffe846a38aa15ea05cce7926b9558faf9c072':
        raise ValueError('review changed 26B123 controller')
    if (wifi/'station-probe.cpp').read_text().count('postMessage(YW_DONE_EVENT, &session->result, sizeof(session->result), true);') != 1:
        raise ValueError('missing scan-completion event')
    entry = 'IOReturn getCARD_CAPABILITIES(IO80211SkywalkInterface *, apple80211_capability_data *) override'
    decline = entry+'\n        { return kIOReturnUnsupported; }'
    if source.count(decline)!=1:
        raise ValueError('unexpected declaration')
    unit.write_text(source.replace(decline,entry+';')+'\n'+(HERE/'card.inc').read_text())
    return wifi
