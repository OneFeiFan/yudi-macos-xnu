#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pair the projected station with its real lease hook and synthetic Linux inputs."""
from contextlib import contextmanager
from pathlib import Path
import fcntl
import os
import runpy
import select
import subprocess as sp
import tempfile

ROOT=Path(__file__).resolve().parents[1]
OUT=ROOT/'out/rec-wifi-path-1228'
TEST=ROOT/'tests'
W=ROOT/'tools/boot-menu/wifi'
PROJECT=runpy.run_path(str(W/'return-path/stage.py'))
legacy=runpy.run_path(str(TEST/'test_fox_wifi_lease.py'))
Lease=legacy['Lease']
Lease.setUp.__globals__['OUT']=OUT
READY, WAIT, FAIL=1,2,4
ROUTE='Iface\tDestination\tGateway \tFlags\tRefCnt\tUse\tMetric\tMask\t\tMTU\tWindow\tIRTT\n'
DEFAULT='wlan0\t00000000\t0100000A\t0003\t0\t0\t23771\t00000000\t0\t0\t0\n'
LOCAL='wlan0\t0000000A\t00000000\t0001\t0\t0\t0\t00FFFFFF\t0\t0\t0\n'


def compile_one(folder,before):
    tree=PROJECT['stage'](folder,before)
    text=(tree/'scan-run.inc').read_text()
    (tree/'line.inc').write_text(text[text.index('static int yw_line('):text.index('static int yw_system_line(')])
    (tree/'reply.inc').write_text(text[text.index('static struct yw_receipt ack;'):
                                        text.index('static unsigned ys_scan_gate(')])
    supervisor=tree/'supervisor.inc'
    code=supervisor.read_text().replace('/tmp/yudi-wifi/','./').replace('/proc/net/route','./routes')
    code=code.replace('!st.st_uid','st.st_uid==getuid()').replace(
        '!st->st_uid && !st->st_gid','st->st_uid==getuid() && st->st_gid==getgid()')
    assert '/tmp/' not in code and '/proc/' not in code
    supervisor.write_text(code)
    flags=[] if before else ['-DCHECK_PATH']
    exe=tree/'proof'
    sp.run(['cc','-std=gnu11','-O1','-Werror','-Wall','-Wextra','-fno-omit-frame-pointer',
            '-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-I',tree,
            '-I',W,*flags,TEST/'test_fox_wifi_return_path.c','-o',exe],check=True,timeout=30)
    return exe


@contextmanager
def session(exe):
    t=Lease()
    t.setUp()
    try:
        t.acquire()
        t.routes=t.base/'routes'
        t.routes.write_text(ROUTE+LOCAL+DEFAULT)
        t.dns=t.base/'resolver/resolv.conf'
        with (t.base/'guest.lock').open('x') as lock:
            t.held=lock
            fcntl.flock(lock,fcntl.LOCK_EX)
            with sp.Popen([exe],cwd=t.base,stdin=sp.PIPE,stdout=sp.PIPE,text=True) as proc:
                def turn(when=11,fault='none'):
                    print(when,fault,file=proc.stdin,flush=True)
                    if not select.select([proc.stdout],[],[],3)[0]:
                        proc.kill()
                        raise AssertionError('blocked lease turn')
                    values=tuple(map(int,proc.stdout.readline().split()))
                    assert len(values)==7, values
                    return values
                try:
                    yield t,turn
                finally:
                    proc.stdin.close()
                    assert proc.wait(timeout=5)==0
    finally:
        t.doCleanups()


@contextmanager
def changing(t):
    # Hold the actual writer between drop() and the replacement IP, using
    # the already synthetic parent, sysfs, ip, ctrl and DHCP context.
    needle='        "$bb" ip addr add "$new"'
    text=PROJECT['replace'](t.hook.read_text(),needle,
                            "        echo paused\n        read -r release\n"+needle)
    t.hook.write_text(text)
    env=dict(PATH='/usr/bin:/bin',interface='wlan0',YUDI_LEASE_KEY=legacy['KEY'],ip='10.0.0.12',
             router='10.0.0.1',mask='24',dns='10.0.0.6',lease='60')
    t.clock(30)
    with sp.Popen(['sh',t.hook,'renew'],env=env,stdin=sp.PIPE,stdout=sp.PIPE,text=True) as p:
        try:
            assert select.select([p.stdout],[],[],3)[0] and p.stdout.readline()=='paused\n'
            assert not (t.base/'lease.ready').exists() and not t.dns.exists()
            yield
        finally:
            p.communicate('continue\n',timeout=5)
            assert p.returncode==0


def check_case(exe, before):
    for issue in ('gateway','ip','mask','down','missing','replacement','label','metric',
                  'dns','record','other_key','guest','duplicate','foreign','blocked','cutoff'):
        if before and issue not in ('gateway','ip','down','missing'):
            continue
        with session(exe) as (t,turn):
            if issue=='gateway': t.routes.write_text(ROUTE+DEFAULT.replace('0100000A','0500000A'))
            if issue=='metric': t.routes.write_text(ROUTE+DEFAULT.replace('23771','15'))
            if issue=='missing': t.dns.unlink()
            if issue=='replacement':
                t.dns.rename(t.base/'previous')
                t.dns.write_text('nameserver 10.0.0.3\n')
                t.dns.chmod(0o644)
            if issue=='dns': t.dns.write_text('nameserver 10.0.0.8\n')
            if issue=='record': (t.base/'lease').write_text('10.0.0.1/24 10.0.0.1 10.0.0.3\n')
            if issue=='other_key':
                p=t.base/'lease.record'
                p.write_text(p.read_text().replace(legacy['KEY'],legacy['OTHER']))
            if issue=='guest': fcntl.flock(t.held,fcntl.LOCK_UN)
            if issue=='duplicate': t.routes.write_text(ROUTE+DEFAULT+DEFAULT)
            if issue=='foreign': t.routes.write_text(ROUTE+DEFAULT.replace('wlan0','dummy'))
            if issue=='blocked': t.routes.write_text(ROUTE+DEFAULT.replace('0003','0203'))
            if issue=='cutoff': t.routes.write_text(ROUTE+DEFAULT+LOCAL*256)
            result=turn(11,issue)
            assert result==((READY,READY,0,0,0,1,1) if before else (FAIL,FAIL,1,0,0,1,0)), (issue,result)
    print('before: false READY without gateway match, assigned IP, DNS or xnu0' if before else
          'after: 16 invalid JOIN paths rejected by supervisor, published ERROR to original slot')
    with session(exe) as (t,turn):
        assert turn()==(READY,READY,0,0,0,1,1)
        with changing(t):
            result=turn(30)
            assert result==((FAIL,READY,1,1,0,1,1) if before else (WAIT,READY,0,0,0,1,1)),result
        if not before:
            assert turn(31,'renew')==(READY,READY,0,0,0,1,1)
            t.event('release',legacy['KEY'])
            t.cleared()
    print('before: disconnected on a locked, valid renewal' if before else
          'after: actual hook renewal changed address and DNS, no extra JOIN or disconnect')


def test_return_path():
    assert __debug__
    os.umask(0o077)
    OUT.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT) as tmp:
        check_case(compile_one(Path(tmp)/'before',True),True)
        exe=compile_one(Path(tmp)/'after',False)
        check_case(exe,False)
        with session(exe) as (t,turn):
            assert turn(11,'busy')==(READY,WAIT,0,0,0,1,0)
            t.routes.write_text(ROUTE+LOCAL)
            assert turn(12)==(FAIL,FAIL,1,0,0,1,0)
        for fault in ('expired','stuck','lost','dns','down','route'):
            with session(exe) as (t,turn):
                assert turn()==(READY,READY,0,0,0,1,1)
                at=69 if fault=='expired' else 32
                if fault=='dns': t.dns.unlink()
                if fault=='route': t.routes.write_text(ROUTE+LOCAL)
                with (t.base/'lease.lock').open('rb') as lock:
                    if fault in ('expired','stuck','lost'):
                        fcntl.flock(lock,fcntl.LOCK_EX)
                        assert turn(at)==(WAIT,READY,0,0,0,1,1)
                        at+=1 if fault in ('lost','expired') else 2
                    status=turn(at,fault)
                    assert status==(FAIL,READY,1,int(fault!='lost'),0,1,1),(fault,status)
                assert turn(at+1,'exit')[:3]==(FAIL,READY,1)
                assert turn(at+2)[4:6]==(1,0)
        print('after: EAGAIN retry refuses stale success, expiry wins, writer timeout, owner loss, DNS, xnu0 and route loss retire once')


if __name__=='__main__':
    test_return_path()
