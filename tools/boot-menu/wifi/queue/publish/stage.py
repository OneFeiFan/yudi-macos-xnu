# SPDX-License-Identifier: MIT
"""Project just the station's first-publication transaction in a fresh tree."""
from hashlib import sha256
from pathlib import Path
import runpy
import shutil

HERE = Path(__file__).resolve().parent
PARENT = runpy.run_path(str(HERE.parent/'reporter/stage.py'))
edit = PARENT['edit']
PINS = {
    'station-probe.cpp':'35470d1a0336f02086c743904f39e710aeab347906ad1226d4d1c21eec766725',
    'wifi-interface.inc':'ac41fa1d355057d6392e78e4852fe500d9d2e5f783d82e0981dac5ad1e8e4e9b',
    'attach-port.inc':'6bc086e3f610e403c8b7f1dd27060b7825745d24526e051bdd0bef7aa229b8bc',
    'skywalk-workloop.inc':'b072b1c4bd2a2498dda512c801d43cabdbc16cbb44b377e54900f87a343fee10',
}


def stage(output):
    w = PARENT['stage'](output)
    for name, digest in PINS.items():
        if sha256((w/name).read_bytes()).hexdigest()!=digest:
            raise ValueError('unexpected reporter projection: '+name)
    shutil.copyfile(HERE/'initial.inc',w/'initial.inc')
    s = w/'station-probe.cpp'
    marker='    UInt64 registering = 0, attachStart = 0;'
    edit(s,marker,'''    unsigned firstBudget = 0;
    UInt64 firstStarted = 0, firstWindow = 0;
    void awaitFirstInterface();
    void retryFirstInterface();
    IOReturn firstInterface(yw_transfer &);
''' + marker)
    edit(s,'#include "skywalk-port.inc"', '#include "skywalk-port.inc"\n#include "initial.inc"')
    marker='        if (station->wakeTimer) station->wakeTimer->cancelTimeout();'
    edit(s,marker,'        station->firstBudget=0;\n'+marker)
    marker='    if (action==Action::decision) return station->decide('
    edit(s,marker,'''    if (action==Action::join || action==Action::leave || action==Action::cancelJoin)
        station->firstBudget=0;
''' + marker)
    marker='    if (!station->session->accepted && !station->session->ending) {'
    edit(s,marker,marker+'''
#ifdef YUDI_WIFI_SKYWALK
        if (station->firstBudget && !station->network.holder) {
            station->retryFirstInterface();
            return;
        }
#endif''')
    wi=w/'wifi-interface.inc'
    edit(wi,'''    if (r.op == yw_io::match) {
        if (matched || network.holder) return kIOReturnBusy;
        matched = true;
        return provision(r);
    }''','''    if (r.op == yw_io::match) return firstInterface(r);''')
    marker='    if (timer && session->accepting && !isInactive() && lostEndpoint()) return;'
    edit(wi,marker,'''    if (firstBudget && !network.holder) {
        awaitFirstInterface();
        return;
    }
'''+marker)
    edit(wi,'        matched = false;','        firstBudget=0;\n        matched = false;')
    edit(w/'attach-port.inc','                    disabled=false;',
         '                    firstBudget=0;\n                    disabled=false;')
    marker='        if (departure.abi && closeAttempts) pollDeparture();'
    edit(w/'skywalk-workloop.inc',marker,marker+'\n        if (firstBudget) awaitFirstInterface();')
    return w
