# SPDX-License-Identifier: MIT
"""Reconcile split WCL scans on the private-address station, using its workloop."""
from pathlib import Path
from hashlib import sha256
import runpy

HERE=Path(__file__).resolve().parent
BASE=runpy.run_path(str(HERE.parent/'address/stage.py'))
PINS={
    'station-probe.cpp':'fc980cd21e7b6c5484fcc56ae9d54c5d208d515c7a027b0ba9d3a3b1a00f46e8',
    'decision.inc':'5599bbfa629a23472e512b8d9ee72af4aeadd9cafea23e0170e3ce210d762611',
    'menu.inc':'b073096a2d08c923cc437edf87d415a009a774870aab8b177af51b9d16c08aa9',
}


def stage(output):
    f=BASE['stage'](output)
    for name,pin in PINS.items():
        if sha256((f/name).read_bytes()).hexdigest()!=pin:
            raise ValueError('review prior station '+name)

    def edit(name,old,new):
        p=f/name
        s=p.read_text()
        if s.count(old)!=1:
            raise ValueError('unknown anchor '+name+' '+old)
        p.write_text(s.replace(old,new))

    with (f/'menu.inc').open('a') as file:
        file.write('\n'+(HERE/'segments.inc').read_text())
    u='station-probe.cpp'
    edit(u,'        YwMenu menu;', '        YwSegments menu;\n        UInt64 offeredScan;')
    edit(u,'    session->menu.clear();\n    session->scanned=0;',
         '    session->menu.begin(session->scanned);\n    session->scanned=0;')
    edit(u,'session->menu.record(session->cursor.request.record,bytes);',
         'session->menu.record(session->cursor.request.record,bytes,session->filter,session->message);')
    d='decision.inc'
    edit(d,'''        !session->scanned || !yw_same(session->lastScan,session->cursor.request.key) ||
        !session->menu.permits(session->target,session->cursor.total))
        return kIOReturnNotReady;''',
         '''        !session->scanned || !yw_same(session->lastScan,session->cursor.request.key)) {
        IOLog("YudiWifi: association unavailable owner=%u scan=%u\\n",
              (unsigned)(!matched || requested || path!=Path::idle || observedLink || netService),
              (unsigned)!!session->scanned);
        return kIOReturnNotReady;
    }
    const UInt64 seen=session->menu.visible(session->target,session->cursor.total,session->scanned);
    IOLog("YudiWifi: association rows=%u published=%u limited=%u source=%s\\n",
          session->cursor.total,session->menu.emitted,(unsigned)session->filter.limited,
          !seen ? "missing" : seen==session->scanned ? "current" : "split");
    if (!seen) return kIOReturnNotReady;''')
    edit(d,'now<session->scanned ||\n        now-session->scanned>=30*second',
         'now<seen || now<session->scanned ||\n        now-seen>=30*second')
    edit(d,'    session->prompt={now,','    session->offeredScan=seen;\n    session->prompt={now,')
    edit(d,'now<session->scanned || now-session->scanned>=30*second',
         '!session->offeredScan || now<session->scanned || now<session->offeredScan ||\n        now-session->offeredScan>=30*second')
    return f
