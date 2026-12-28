# SPDX-License-Identifier: MIT
"""Add the mandatory reporter to an isolated queue projection."""
from hashlib import sha256
from pathlib import Path
import runpy
import shutil

HERE = Path(__file__).resolve().parent
QUEUE = runpy.run_path(str(HERE.parent/'stage.py'))
edit = QUEUE['edit']
PINS = {
    'controller-probe.cpp': '892dd90a3a53dc979d952c58149010b285cf438a750ad9d760e79bd69c248e76',
    'controller-family.h': '03d4e27cdd8cde05898a7f4101507365dd91ff513442b912104e057db4d55919',
}


def stage(output):
    folder = QUEUE['stage'](output)
    for name, expected in PINS.items():
        if sha256((folder/name).read_bytes()).hexdigest() != expected:
            raise ValueError('changed queue source: ' + name)
    shutil.copyfile(HERE/'reporter.inc',folder/'queue-reporter.inc')
    edit(folder/'controller-family.h','    bool createWorkLoop() override;',
         '    CommonFaultReporter *getCommonFaultReporter();\n    bool createWorkLoop() override;')
    controller = folder/'controller-probe.cpp'
    edit(controller,'#include "queue-owner.inc"',
         '#include "queue-owner.inc"\n#include "queue-reporter.inc"')
    edit(controller,'    YwQueueOwner work;', '    YwQueueOwner work;\n    YwReportOwner reporter;')
    edit(controller,'*getFaultReporterFromDriver() override { return nullptr; }',
         '*getFaultReporterFromDriver() override { return reporter.forDriver(); }')
    edit(controller,'!= YW_READY || !IO80211Controller::start(provider))',
         '''!= YW_READY || !reporter.start(
            [this,provider]{ return IO80211Controller::start(provider); },
            [this]{ return getCommonFaultReporter(); },
            [this,provider]{ IO80211Controller::stop(provider); }))''')
    edit(controller,'    work.close();','    reporter.close();\n    work.close();')
    return folder
