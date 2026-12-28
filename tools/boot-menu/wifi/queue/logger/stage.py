# SPDX-License-Identifier: MIT
"""Provide an actual CoreCapture log before the 26B123 IOReport monitor."""
from hashlib import sha256
from pathlib import Path
import runpy
import shutil

HERE = Path(__file__).resolve().parent
PARENT = runpy.run_path(str(HERE.parent/'publish/stage.py'))
edit = PARENT['edit']
PINS = {'controller-family.h':'e6321b3c5f53814f866946361fb3e7dbea4562a05341ebb0f1d2109d17ce39a0',
        'controller-probe.cpp':'279fa94a14d90903258a51227622629b102a625717e46e3a7246ac759dc06c3d'}


def stage(output):
    w = PARENT['stage'](output)
    for name,digest in PINS.items():
        if sha256((w/name).read_bytes()).hexdigest()!=digest:
            raise ValueError('unexpected initial publication input: '+name)
    src = w/'controller-probe.cpp'
    shutil.copyfile(HERE/'capture.inc',w/'queue-capture.inc')
    marker='    CommonFaultReporter *getCommonFaultReporter();'
    edit(w/'controller-family.h',marker,'''    static CCLogStream *getGlobalLogger();
    static IOReturn setGlobalLogger(CCLogStream *);
'''+marker)
    edit(src,'#include "queue-reporter.inc"','#include "queue-reporter.inc"\n#include "queue-capture.inc"')
    edit(src,'    YwReportOwner reporter;', '    YwReportOwner reporter;\n    YwControllerLog logger;')
    edit(src,'*getLogger() const override { return nullptr; }',
         '*getLogger() const override { return logger.get(); }')
    edit(src,'''!= YW_READY || !reporter.start(
            [this,provider]{ return IO80211Controller::start(provider); },
            [this]{ return getCommonFaultReporter(); },
            [this,provider]{ IO80211Controller::stop(provider); }))''',
         '''!= YW_READY || !logger.start(this,
            [this,provider](auto unwind) {
                return reporter.start([this,provider]{ return IO80211Controller::start(provider); },
                                      [this]{ return getCommonFaultReporter(); },unwind);
            },
            [this,provider]{ IO80211Controller::stop(provider); }))''')
    edit(src,'''    if (!station) {
        IO80211Controller::stop(provider);''','''    if (!station) {
        IOLog("YudiWifi: parent started, station setup failed\\n");
        IO80211Controller::stop(provider);
        logger.close();''')
    edit(src,'    IO80211Controller::stop(provider);\n    identity = {};',
         '    IO80211Controller::stop(provider);\n    logger.close();\n    identity = {};')
    edit(src,'    reporter.close();','    logger.close();\n    reporter.close();')
    return w
