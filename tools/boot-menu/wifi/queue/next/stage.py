# SPDX-License-Identifier: MIT
"""Constrain prompts to fresh, unambiguous WCL results in the selected station."""
from hashlib import sha256
from pathlib import Path
import runpy
import shutil

HERE=Path(__file__).resolve().parent
W=HERE.parent.parent
ON=runpy.run_path(str(HERE.parent/'assoc/stage.py'))
edit=ON['PARENT']['edit']
PERMIT=W/'approve/producer/permit.inc'
PINS={
    'station-probe.cpp':'0c489f02ccbad3c0df92d4ff057e938ce3f77abc695dc6cca405283b363e54a9',
    'decision.inc':'f1abdfe16c74914108c45e200c036b4ce3cfa6ad8ddb415ef65e645a1a683ddd',
    'leave-guest.inc':'eed9523e9a42ee425879273bcf35fac3ac2cda5fd7673d7638e6ba03a999fdbc',
    'wcl-scan.h':'2c992f0fdcaef0e31ae3faad089dbade1e562c80187b717f027c2a24ccc55a23',
    'scan-abi.h':'4ff989bdc4f4fb7f48122897c6141299185f0ede752dac63ab05575d1401b63b',
}


def predicate():
    # Share the real producer's open-BSS policy. Move its target comparison
    # to permits(), where the exact single-BSSID request is finally known.
    if sha256(PERMIT.read_bytes()).hexdigest()!='6a430e405926079c9b8bce7cbdd02116364eb8bff109bd5c82125a012adaba4e':
        raise ValueError('review updated REC producer')
    text=PERMIT.read_text()
    body=text[text.index('static int yw_open_record('):text.index('static void yw_permit_scan(')]
    old=' ||\n        b->name_len!=yw_once.ap.len || memcmp(b->name,yw_once.ap.name,b->name_len)'
    if body.count(old)!=1:
        raise ValueError('unexpected permit matcher')
    return body.replace(old,'').replace('yw_open_record','yw_menu_open').replace('memcmp(', '__builtin_memcmp(')


def stage(output):
    wifi=ON['stage'](output)
    for name,digest in PINS.items():
        if sha256((wifi/name).read_bytes()).hexdigest()!=digest:
            raise ValueError('changed station source '+name)
    (wifi/'menu-open.inc').write_text('// SPDX-License-Identifier: MIT\n'+predicate())
    shutil.copyfile(HERE/'menu.inc',wifi/'menu.inc')
    s=wifi/'station-probe.cpp'
    d=wifi/'decision.inc'
    edit(s,'#include "decision.h"','#include "decision.h"\n#include "menu-open.inc"\n#include "menu.inc"')
    edit(s,'        yw_filter filter;', '        yw_filter filter;\n        YwMenu menu;')
    edit(s,'        s->accepting = false;', '        s->accepting = false;\n        s->menu.clear();')
    edit(s,'    if (action==Action::join || action==Action::leave || action==Action::cancelJoin)\n        station->firstBudget=0;',
         '    if (action==Action::leave || action==Action::cancelJoin)\n        station->firstBudget=0;')
    edit(s,'    session->scanned=0;', '    session->menu.clear();\n    session->scanned=0;')
    edit(s,'        if (bytes) {\n            session->notifying = true;', '''        if (session->lastScan.serial)
            session->menu.record(session->cursor.request.record,bytes);
        if (bytes) {
            session->notifying = true;''')
    edit(s,'        session->result = status;\n        postMessage(YW_DONE_EVENT,', '''        else
            session->menu.clear();
        session->result = status;
        postMessage(YW_DONE_EVENT,''')
    edit(wifi/'leave-guest.inc','    session->scanned = 0;',
         '    session->menu.clear();\n    session->scanned = 0;')
    edit(d,'        !session->scanned || !yw_same(session->lastScan,session->cursor.request.key))',
         '''        !session->scanned || !yw_same(session->lastScan,session->cursor.request.key) ||
        !session->menu.permits(session->target,session->cursor.total))''')
    edit(d,'''    return kIOReturnSuccess;
}

void YudiStationProbe::closePrompt()''', '''    // Invalid or stale calls must not stop initial BSD publication.
    firstBudget=0;
    return kIOReturnSuccess;
}

void YudiStationProbe::closePrompt()''')
    edit(d,'        rc=submitChoice(true);','        session->menu.clear();\n        rc=submitChoice(true);')
    return wifi
