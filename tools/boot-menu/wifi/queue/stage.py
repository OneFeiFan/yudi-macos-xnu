# SPDX-License-Identifier: MIT
"""Add slots 401/403 to an isolated, verified family projection."""
from hashlib import sha256
from pathlib import Path
import runpy
import shutil

HERE = Path(__file__).resolve().parent
FAMILY = HERE.parent / 'family'
PINS = {
    'controller-probe.cpp': '1847d2fd599dbf78567582742f8e9d5c4251fd9fbc1b954d2acb482f949d2d37',
    'controller-family.h': 'e2a8b417c0f622fb6bafa4a61df3abbe3322bcf17a7516b868f3ee594f3aa4d4',
    'declarations.py': '2387724f61e70e22a134a283068ff9fad048f2155244aafe7fff970eed9c77c0',
}


def edit(path, old, new):
    text = path.read_text()
    if text.count(old) != 1:
        raise ValueError('unreviewed queue source: ' + path.name)
    path.write_text(text.replace(old, new))


def stage(output):
    folder = runpy.run_path(str(FAMILY/'stage.py'))['stage'](output)
    for name, expected in PINS.items():
        if sha256((folder/name).read_bytes()).hexdigest() != expected:
            raise ValueError('changed family source: ' + name)
    shutil.copyfile(HERE/'owner.inc',folder/'queue-owner.inc')
    marker = '    old.insert(0,'
    edit(folder/'declarations.py', marker, '''    for i, signature, result in ((401,'createWorkQueue()','bool'),
                                 (403,'getWorkQueue() const','IO80211WorkQueue *')):
        if names([wlan[i]]) != ['IO80211Controller::'+signature] or (
                old[i-400] != 'private: virtual YwAddressOnly '+signature+';'):
            raise ValueError('changed 26B123 work queue API')
        old[i-400]='public: virtual '+result+' '+signature+';'
''' + marker)
    marker = '#include "controller-types.inc"'
    edit(folder/'controller-family.h', marker, '''#include <IOKit/IOWorkLoop.h>
struct IO80211WorkQueue : public IOWorkLoop {
    static IO80211WorkQueue *workQueue();
    static IO80211WorkQueue *getDefaultWorkQueue();
    static void setDefaultWorkQueue(IO80211WorkQueue *);
};
''' + marker)
    controller = folder/'controller-probe.cpp'
    edit(controller, 'class YudiWifiAbi final :', '#include "queue-owner.inc"\nclass YudiWifiAbi final :')
    edit(controller, '    bool configured = false;', '''    bool configured = false;
    YwQueueOwner work;
    bool createWorkQueue() override { return work.create(); }
    IO80211WorkQueue *getWorkQueue() const override { return work.get(); }''')
    edit(controller, '    IO80211Controller::free();',
         '    work.close();\n    IO80211Controller::free();')
    return folder
