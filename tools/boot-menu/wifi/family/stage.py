# SPDX-License-Identifier: MIT
"""Build on the pinned rescan source, leaving its reproducible recipe intact."""
import hashlib
from pathlib import Path
import runpy
import shutil

HERE = Path(__file__).resolve().parent
SOURCE = {
    'controller-abi.py': 'ba331465e358dc283cb5edd70baaeda597ff9d38310feb9563afc5964297b5fe',
    'controller-family.h': '33362aec24a526a0f9c70c6f501f7843f49145dfea9473e52409b57626aa87b8',
    'station-probe.cpp': '3e37e2b2cd378a5440a397c65a443bfeae879b74265a7e4e35871a57143213e6',
}


def stage(output):
    root = runpy.run_path(str(HERE.parent/'switch/guest/stage.py'))['stage'](output)
    for name, digest in SOURCE.items():
        if hashlib.sha256((root/name).read_bytes()).hexdigest() != digest:
            raise ValueError('unexpected rescan source ' + name)
    shutil.copyfile(HERE/'declarations.py', root/'declarations.py')

    def edit(name, old, new):
        path = root/name
        src = path.read_text()
        if src.count(old) != 1:
            raise ValueError('ambiguous family projection ' + name)
        path.write_text(src.replace(old, new))

    hook = "    (include.parent/'station-extra.inc').write_text("
    edit('controller-abi.py', hook,
         "    model = runpy.run_path(str(Path(__file__).with_name('declarations.py')))\n"
         "    model['project'](include.parent,wlan,protocol,names,addresses,symbols)\n"+hook)
    header = 'class IO80211Controller : public IOEthernetController {'
    edit('controller-family.h', header, '#include "controller-types.inc"\n'+header)
    edit('station-probe.cpp','class IO80211InfraProtocol : public IOService {',
         '#include "station-parents.inc"\nclass IO80211InfraProtocol : public IO80211InfraInterface {')
    edit('station-probe.cpp','#include "station-extra.inc"',
         '#include "station-extra.inc"\npublic:\n'
         '    void *bsdInterface() const { return getBSDInterface(); }\n'
         '    bool initRadio(IOService *service, ether_addr *mac) {\n'
         '        return IO80211SkywalkInterface::init(service, mac);\n    }')
    return root

