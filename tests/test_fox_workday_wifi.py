#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline wake replay through the projected station and existing lease harness."""
from contextlib import contextmanager
from pathlib import Path
import os
import runpy
import subprocess
import tempfile

TEST=Path(__file__).resolve().parent
ROOT=TEST.parent
OUT=ROOT/'out/rec-workday-wifi-1228'
W=ROOT/'tools/boot-menu/wifi'
PROJECT=runpy.run_path(str(W/'workday/stage.py'))
LEASE=runpy.run_path(str(TEST/'test_fox_wifi_return_path.py'))
LEASE['Lease'].setUp.__globals__['OUT']=OUT
READY, WAIT, FAIL=1,2,4


def build(folder, before):
    # Both revisions contain return-path validation. Use that exact harness
    # and its slot receiver, changing only the tested producer projection.
    context=LEASE['compile_one'].__globals__
    context['PROJECT']={'stage':lambda output,ignored:PROJECT['stage'](output,before)}
    exe=LEASE['compile_one'](folder,False)
    tree=exe.parent
    s=(tree/'scan-run.inc').read_text()
    sup=(tree/'supervisor.inc').read_text()
    select=lambda text,a,b:text[text.index(a):text.index(b,text.index(a))]
    offer=select(sup,'static unsigned long long yw_seconds(', 'static int yw_lease_valid(')
    offer+=select(s, 'static int ys_scan_match(', '\n}')+'\n}\n'
    offer+=select(s, 'static int yw_open_record(', 'static void yw_permit_join(')
    offer+=select(s, 'static void yw_drop(', 'static struct yw_receipt ack;')
    (tree/'offer.inc').write_text(offer)
    flags=['cc','-std=gnu11','-O1','-Wall','-Wextra','-Werror','-Wno-unused-parameter',
           '-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie',
           '-fno-omit-frame-pointer','-I',tree,'-I',W]
    scan=tree/'scan-proof'
    subprocess.run([*flags,TEST/'test_fox_workday_wifi.c','-o',scan],check=True,timeout=30)
    subprocess.run([scan,'before' if before else 'after'],check=True,timeout=5)
    return exe


def replay(exe,before):
    busy=(READY,WAIT,0,0,0,1,0)
    accepted=(READY,READY,0,0,0,1,1)
    expired=(FAIL,FAIL,1,0,0,1,0)
    with LEASE['session'](exe) as (_,turn):
        assert turn(11,'busy')==busy
        assert turn(38)==(accepted if before else expired)
        if not before:
            assert turn(39,'exit')==(FAIL,FAIL,1,0,1,1,0)
            assert turn(40)==(FAIL,FAIL,1,0,1,0,0)
    if before:
        print('before: first JOIN accepted at the 28 s cutoff after EAGAIN',flush=True)
        return
    with LEASE['session'](exe) as (_,turn):
        assert turn(11,'busy')==busy
        assert turn(37)==accepted
        assert turn(60)==accepted
    with LEASE['session'](exe) as (_,turn):
        assert turn(11,'busy')==busy
        assert turn(9)==expired
    print('after: no late/rolled-back first JOIN, child and key released; '
          'accepted at 27 s remains connected at 50 s',flush=True)


@contextmanager
def private_access():
    mask=os.umask(0o077)
    try:
        yield
    finally:
        os.umask(mask)


def test_suspend_at_write():
    """Inject a suspend just inside yw_device(), after validation and before write()."""
    assert __debug__
    OUT.mkdir(parents=True,exist_ok=True)
    with private_access(), tempfile.TemporaryDirectory(dir=OUT) as td:
        tmp=Path(td)
        code=(TEST/'test_fox_wifi_return_path.c').read_text()
        injected=PROJECT['replace'](code, '#define yw_device(mode) open(".",O_RDONLY|O_DIRECTORY)',
                                    """static int yw_device(int mode)
{
    assert(mode==O_WRONLY);
    ticks=!strcmp(fault,"short") ? 25 : 38;
    return open(".",O_RDONLY|O_DIRECTORY);
}""")
        (tmp/'test_fox_wifi_return_path.c').write_text(injected)
        fixture=runpy.run_path(str(TEST/'test_fox_wifi_return_path.py'))
        fixture['Lease'].setUp.__globals__['OUT']=OUT
        context=fixture['compile_one'].__globals__
        context['TEST']=tmp
        for name in ('before','after'):
            context['PROJECT']={'stage':lambda out,ignored:PROJECT['stage'](out,name=='before')}
            exe=fixture['compile_one'](tmp/name,False)
            for fault in ('long','short'):
                with fixture['session'](exe) as (t,turn):
                    if fault=='short':
                        short=t.base/'lease.ready'
                        key,end=short.read_text().split()
                        assert end=='70'
                        short.write_text(key+' 25\n')
                    result=turn(11,fault)
                    assert result==((READY,READY,0,0,0,1,1) if name=='before'
                                            else (READY,FAIL,1,0,0,1,0)),(name,fault,result)
    print('write boundary: sleep during open rejected for initial JOIN and shorter DHCP lease')


def test_workday_wifi():
    assert __debug__
    OUT.mkdir(parents=True,exist_ok=True)
    mask=os.umask(0o077)
    try:
        with tempfile.TemporaryDirectory(dir=OUT) as td:
            for name in ('before','after'):
                replay(build(Path(td)/name,name=='before'),name=='before')
    finally:
        os.umask(mask)


if __name__=='__main__':
    test_workday_wifi()
    test_suspend_at_write()
