#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Interrupt only the reply. All packet paths are private Unix sockets and synthetic files."""
import argparse
from hashlib import sha256
import io
import os
from pathlib import Path
import runpy
import tempfile
import zipfile

HERE=Path(__file__).resolve().parent
ARM=runpy.run_path(str(HERE/'test_rec_file_workday_arm.py'))
MENU=HERE.parent/'tools/boot-menu'
BUILD=MENU/'files/continuity/stage.py'
PREFIX='system/bin/yudi-files/'
PINS={'Yudi-Exchange.zip':'789ef796ead9bf907c0a703c8bc2b89692ecf8520f0ec13e694289d2e5f0b55b',
      'yudi-file-first':'2512ec1f93bb54c538458d12555dd43bb279e4c48e8fb39ace2768cec1e1864e'}
CLIENT='Yudi-Exchange/choose.pl'
# Only replace the offline dialog adapter's local connection. Forward the actual
# body and require an authentic controller 201 before simulating loss.
RELAY=r'''
    my $up=YudiFiles::transport('--private-socket') or die;
    use Socket qw(AF_UNIX SOCK_STREAM SHUT_WR);
    socketpair(my $s,my $relay,AF_UNIX,SOCK_STREAM,0) or die;
    my $pid=fork();
    die unless defined $pid;
    if (!$pid) {
        close $s;
        alarm 5;
        my ($req,$res)=('','');
        while (sysread($relay,my $chunk,8192)) { $req.=$chunk; }
        if ('EVENT' eq 'short-body') { chop $req; }
        $put->($up,$req);
        shutdown($up,SHUT_WR) or die;
        # For a truncated request the controller revokes before closing its
        # peer. Simulate a broken link in both directions, not a wait for FIN.
        if ('EVENT' ne 'short-body') {
            while (sysread($up,my $chunk,8192)) { $res.=$chunk; }
            die unless $res =~ m{\AHTTP/1\.1 201 Created\r\nContent-Length: 0\r\nX-Yudi-SHA256: [0-9a-f]{64}\r\nConnection: close\r\n\r\n\z};
            $res='' if 'EVENT' eq 'lost';
            chop $res if 'EVENT' eq 'truncated';
            $res.='!' if 'EVENT' eq 'trailing';
            $put->($relay,$res) if length $res;
        }
        shutdown($relay,SHUT_WR) or die;
        close $relay;close $up;
        exit 0;
    }
    $relay_child=$pid;
    close $relay;
    close $up;
'''


def replay(work,loader,module,event,expected,body):
    root=work/event
    root.mkdir()
    (root/'client').write_bytes(module)
    fixture=ARM['fixture']
    variables=fixture.__globals__['T']
    old,data=variables['FRAME'],variables['DATA']
    frame=old.replace('my $put=', 'my $relay_child;\nmy $put=')
    frame=frame.replace("my $s=YudiFiles::transport('--private-socket');",RELAY.replace('EVENT',event))
    frame=frame.replace("exit YudiFiles::run('menu','--rec');",r'''
my $result=YudiFiles::run('menu','--rec');
die unless $relay_child && waitpid($relay_child,0)==$relay_child && $?==0;
exit $result;
''')
    assert 'my $pid=fork()' in frame and 'waitpid(' in frame
    variables['FRAME'],variables['DATA']=frame,body
    try:
        print('relay',event,'bytes',len(body),end=' ',flush=True)
        fixture(root,loader,'stable',expected,int(event=='short-body'))
    finally:
        variables['FRAME'],variables['DATA']=old,data


def trial(session,qemu,baseline,work,edges=False):
    kit=session/'installer'
    assert 'launcher_sha256=e7f4e3b6711cd2d848df9d78533dce99bec02ad1f13fd393a8f09306c408472e\n' in (
        session/'prepared/candidate.conf').read_text()
    table={line.split('  ',1)[1]:line.split('  ',1)[0]
           for line in (session/'image/ramdisk.sha256').read_text().splitlines()}
    for name,digest in (PINS|ARM['EXPECTED']).items():
        src=kit/('rec-onboard' if name=='yudi-file-first' else
                 'rec-radio/station/run' if '.so' in name else 'rec-files')/name
        buf=src.read_bytes()
        assert sha256(buf).hexdigest()==digest==table[PREFIX+name]
        (work/name).write_bytes(buf)
    (work/'ld-linux-aarch64.so.1').chmod(0o700)
    raw=(work/'Yudi-Exchange.zip').read_bytes()
    if not baseline:
        recipe=runpy.run_path(str(BUILD))
        after=recipe['project'](raw)
        with zipfile.ZipFile(io.BytesIO(raw)) as old, zipfile.ZipFile(io.BytesIO(after)) as new:
            assert old.namelist()==new.namelist()
            assert [n for n in old.namelist() if old.read(n)!=new.read(n)]==[CLIENT]
            assert all(i.external_attr==new.getinfo(i.filename).external_attr for i in old.infolist())
        try:
            recipe['project'](after)
        except ValueError:
            pass
        else:
            raise AssertionError('chained projection accepted')
        raw=after
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        module=z.read(CLIENT)
    print('ZIP',sha256(raw).hexdigest(),'client',sha256(module).hexdigest(),flush=True)
    loader=[qemu,work/'ld-linux-aarch64.so.1','--library-path',work,work/'yudi-file-picked']
    normal=ARM['T']['DATA']
    if edges:
        (work/'client').write_bytes(module)
        # The workday sender preserves the newer draft even when REC has
        # acknowledged a prior version. Don't generalize that case to code 9.
        fixture=ARM['fixture']
        for event,guest,host in [('middle',7,1),('ack',8,0)]:
            fixture(work,loader,event,guest,host)
        scope=fixture.__globals__['T']
        frame=scope['FRAME']
        try:
            # TERM before the last block was handed to the socket. No edit.
            scope['FRAME']=frame.replace("$event eq 'interrupted'","$event eq 'stable'")
            fixture(work,loader,'stable',1,1)
        finally:
            scope['FRAME']=frame
        return
    for event in ('lost','short-body','truncated','trailing','intact'):
        if baseline and event not in ('lost','short-body'):
            continue
        replay(work,loader,module,event,0 if event=='intact' else 1 if baseline else 9,
               b'' if event=='truncated' else normal)


if __name__=='__main__':
    if not __debug__ or os.geteuid()==0:
        raise SystemExit('run as ordinary user, assertions enabled')
    opts=argparse.ArgumentParser()
    for arg in ('session','qemu'):
        opts.add_argument(arg,type=lambda x:Path(x).resolve(strict=True))
    group=opts.add_mutually_exclusive_group()
    group.add_argument('--before',action='store_true')
    group.add_argument('--edges',action='store_true')
    args=opts.parse_args()
    with tempfile.TemporaryDirectory() as work:
        trial(args.session,args.qemu,args.before,Path(work),args.edges)
