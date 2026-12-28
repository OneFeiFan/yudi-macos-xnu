# SPDX-License-Identifier: MIT
"""Let configd finish naming the first Skywalk endpoint before retiring it."""
from hashlib import sha256
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE.parent / 'init/stage.py'))
ATTACH = '121f6ce4677efc2889ffdb76a89db7db10fe05b02c1c23eab432c2dfedc067ec'


def stage(output):
    wifi = BASE['stage'](output)
    path = wifi / 'attach-port.inc'
    if sha256(path.read_bytes()).hexdigest() != ATTACH:
        raise ValueError('review changed Skywalk attachment before applying first-publication policy')
    edit = BASE['PARENT']['edit']
    edit(path, '''    bool stale=!session->accepting || isInactive() || !leaseTicks ||
        mach_continuous_time()-attachStart >= 2*leaseTicks ||''', '''    // During cold boot configd may name the interface after airportd starts.
    // A successful bind owns its queues until BSD arrives or we actually retire.
    // Never lease en0, synthesize an ifnet or let a later JOIN use this grace.
    const bool cold = registering == 1 && firstWindow && !requested;
    const UInt64 age = mach_continuous_time() - attachStart;
    const bool expired = leaseTicks && age >= (cold ? 45u : 2u) * leaseTicks;
    bool stale=!session->accepting || isInactive() || !leaseTicks || expired ||''')
    edit(path, '                    firstBudget=0;', '''                    if (cold) IOLog("YudiWifi: first BSD attached after %u s\\n",
                                    (unsigned)(age / leaseTicks));
                    firstBudget=0;''')
    edit(path, '            } else if (!ensureWakeTimer() && !wakeTimer->setTimeoutMS(20)) {',
         '''            } else if (!ensureWakeTimer() &&
                       !wakeTimer->setTimeoutMS(cold && age >= leaseTicks ? 250 : 20)) {''')
    edit(path, '    // Do not contend with an outstanding scan; its event source is distinct.',
         '''    if (cold) {
        IOLog("YudiWifi: first BSD retired expired=%u seen=%u stale=%u flags=%x\\n",
              (unsigned)expired,(unsigned)sawBSD,(unsigned)stale,(unsigned)radio.flags);
        if (expired) firstBudget=0;
    }
    // Do not contend with an outstanding scan; its event source is distinct.''')
    return wifi
