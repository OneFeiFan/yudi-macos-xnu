#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Use the first-fetch ZIP itself for two fresh, isolated document grants."""
import hashlib
import json
import os
import plistlib
from pathlib import Path
import runpy
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch
import zipfile

HERE = Path(__file__).resolve().parent
ON = runpy.run_path(str(HERE/'test_fox_onboard.py'))
KIT = ON['KIT']
BASE = os.environ.get('YUDI_STARTDAY')
PAIRED = os.environ.get('YUDI_INSTALLER_DIR')
BUILD = ON['BUILD']
READY = (BASE and ON['BASE'] or PAIRED and BUILD) and ON['OUT'] and ON['FLOW'] and os.getenv('QEMU_AARCH64')
FLOW = ON['FIRST']['PICK']['FLOW']
MENU = ON['FIRST']['PICK']['MENU']
LINK = FLOW['LINK']
SYNTHETIC = FLOW['DATA']
PRIOR = b'other local document'
ZIP = KIT['GUEST']
OLD_ZIP = 'f948e3f3a49a67dd7eb1f524d0346ae5f99f13d03f529e3b836106d50e51276a'

# Retain FILE-6's OS dialog, route and AF_UNIX stand-ins. Require the exact
# absolute module path under the extracted archive. Only the digest of the
# file Perl actually loaded is sent back, never a grant, folder or document.
AFTER = r'''
die unless exists $INC{$ARGV[0]} && $INC{$ARGV[0]} eq $ARGV[0];
open my $module, '<', $INC{$ARGV[0]} or die;
my $loaded=Digest::SHA->new(256)->addfile($module)->hexdigest;
close $module or die;
my $sync=\&YudiFiles::durable;
*YudiFiles::durable=sub {
    $sync->(@_);
    return unless $fault eq 'move' && -d $_[0];
    # After the directory sync, move the selected parent and stand up a
    # different file at that exact path. The receiving process still holds
    # the original directory. Rechecking relative to its cwd is insufficient.
    my $dir=$path;
    $dir=~s{/[^/]+$}{} or die;
    rename($dir,"$dir-moved") or die;
    mkdir($dir,0700) or die;
    sysopen(my $other,$path,Fcntl::O_CREAT()|Fcntl::O_WRONLY()|Fcntl::O_EXCL(),0600) or die;
    print {$other} 'other local document' or die;
    close $other or die;
};
my $status=YudiFiles::run('menu','--rec');
print STDERR "loaded=$loaded\n";
exit $status;
'''
LAST = "exit YudiFiles::run('menu','--rec');"
if MENU['PICK'].count(LAST)!=1:
    raise RuntimeError('Finder fixture changed')
CLIENT = MENU['PICK'].replace(LAST,AFTER)


def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def command(session, tool, path, move):
    relay,child=socket.socketpair(socket.AF_UNIX)
    relay.settimeout(6)
    session.addCleanup(relay.close)
    with child:
        args=['/usr/bin/perl','-e',CLIENT,tool]
        argv=MENU['ONCE']['command'](child.fileno(),-1,args)
        proc=subprocess.Popen(argv,cwd=session.dir,pass_fds=(child.fileno(),),
                              stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
    def close():
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=4)
        for stream in (proc.stdin,proc.stdout,proc.stderr):
            stream.close()
    session.addCleanup(close)
    args=[b'receive',os.fsencode(path),b'0123456789ABCDEF',
          socket.inet_ntoa(session.addr).encode(),b'move' if move else b'',b'']
    proc.stdin.write(b'\n'.join(args))
    proc.stdin.close()
    session.assertEqual(proc.stderr.readline(),b'dial\n')
    return relay,proc


def compile_picker(work):
    # The hosted installer job has the picker sources but no OrangeFox
    # checkout. Use the same selector transform, substituting only the UI.
    header = HERE.parent/'tools/boot-menu/files/pick.hpp'
    (work/'pick.hpp').write_text(ON['MENU']['chooser'](header.read_text()))
    code = r"""
#define YUDI_PICK_TEST
#include "pick.hpp"
int main(int argc,char **argv) {
    if (argc!=2 || strcmp(argv[1],"send")) return 2;
    yudi_pick::Pick pick;
    const bool doc=getenv("FIRST_MODE")!=nullptr;
    if (!(doc ? pick.choose("./Download/draft") : pick.choose_first()) ||
        pick.first==doc || !pick.confirm() || pick.visible() || !pick.arm()) return 3;
    pick.until-=180000;
    puts("ready");
    fflush(stdout);
    int status=pick.serve(0);
    return status<0 ? 4 : status;
}
"""
    subprocess.run(['c++','-std=c++17','-O1','-Wall','-Wextra','-Werror','-x','c++','-','-o','picker'],
                   cwd=work,check=True,text=True,input=code,env=dict(os.environ,TMPDIR=str(work)))


@unittest.skipUnless(READY,'provide a paired kit, first build and AArch64 flow')
class FirstSave(unittest.TestCase):
    def setUp(self):
        scratch=tempfile.TemporaryDirectory(dir=ON['OUT'])
        self.addCleanup(scratch.cleanup)
        self.work=Path(scratch.name).resolve()
        if BASE:
            kit=Path(BASE).resolve()/'installer'
            built=Path(BASE).resolve()/'first/user'
        else:
            kit=Path(PAIRED).resolve(strict=True)
            built=Path(BUILD).resolve(strict=True)/'user'
        pair=KIT['verify'](kit)
        self.expected=pair['ram'][KIT['PREFIX']+ZIP]
        self.ui=os.environ.get('YUDI_FETCH_CLIENT')
        files=runpy.run_path(str(HERE.parent/'tools/boot-menu/rec-files.py'))
        self.assertEqual(files['has_client'](self.expected),bool(self.ui))
        if self.ui:
            self.assertEqual(self.expected,hashlib.sha256(files['finder'](Path(self.ui))).hexdigest())
        self.assertNotEqual(self.expected,OLD_ZIP,'stale pre-save Finder package')
        self.assertEqual(self.expected,digest(built/ZIP))
        self.assertEqual(pair['ram'][KIT['PREFIX']+KIT['CONTROL']],digest(built/KIT['BASE']))
        self.assertEqual(self.expected,json.loads((kit/'rec-files/files.json').read_bytes())['finder'])
        runtime=self.work/'root'/KIT['PREFIX']
        runtime.mkdir(parents=True,mode=0o755)
        for name in (*KIT['LIBS'],KIT['BASE']):
            source=(kit/'rec-files' if name==KIT['BASE'] else kit/'rec-radio/station/run')/name
            shutil.copyfile(source,runtime/name)
            (runtime/name).chmod(0o755 if name==KIT['BASE'] or name==KIT['LIBS'][0] else 0o644)
        KIT['install'](kit,self.work/'root')
        (self.work/'user').symlink_to(runtime)
        flow=Path(ON['FLOW']).resolve(strict=True)
        (self.work/'flow').symlink_to(flow)
        # Installer payloads are intentionally not executable. Expand only
        # paired libraries privately, setting the real loader's run mode.
        libs=self.work/'libs'
        libs.mkdir(mode=0o700)
        station=kit/'rec-radio/station'
        for line in (station/'RUN.sha256').read_text().splitlines():
            sha,name=line.split('  ',1)
            if '.so' not in name:
                continue
            self.assertEqual(Path(name).name,name)
            src=station/'run'/name
            self.assertTrue(stat.S_ISREG(src.lstat().st_mode))
            shutil.copyfile(src,libs/name)
            self.assertEqual(digest(libs/name),sha)
        (libs/'ld-linux-aarch64.so.1').chmod(0o755)
        slirp=libs/'libslirp.so.0'
        env=patch.dict(os.environ,{'YUDI_RADIO_LIBS':str(libs)})
        env.start()
        self.addCleanup(env.stop)
        for binary in (flow,slirp,runtime/KIT['CONTROL'],runtime/KIT['BASE']):
            with binary.open('rb') as stream:
                header=stream.read(20)
            self.assertTrue(header.startswith(b'\x7fELF\x02\x01') and header[18:20]==b'\xb7\0')
            print('aarch64',binary.name,digest(binary),flush=True)
        if BASE:
            ON['compile_gui'](self.work)
        else:
            compile_picker(self.work)
        self.package=self.work/'delivered'
        self.package.mkdir(mode=0o700)

    def session(self):
        item=ON['Onboard']('test_download')
        item.bin=self.work
        self.addCleanup(item.doCleanups)
        item.setUp()
        return item

    def fetch(self):
        first=self.session()
        first.receive()
        self.assertEqual(digest(first.output),self.expected)
        self.assertEqual(first.output.read_bytes(),first.source.read_bytes())
        with zipfile.ZipFile(first.output) as z:
            names={'Yudi-Exchange/'+s for s in ('Exchange.command','choose.pl','README.md','LICENSE')}
            binary='YudiWiFiConfirm.app/Contents/MacOS/YudiWiFiConfirm'
            plist='YudiWiFiConfirm.app/Contents/Info.plist'
            if self.ui:
                names.update(('Yudi-Exchange/'+binary,'Yudi-Exchange/'+plist))
            self.assertEqual(len(z.infolist()),len(names))
            self.assertEqual(set(z.namelist()),names)
            for member in z.infolist():
                mode=member.external_attr>>16
                self.assertTrue(stat.S_ISREG(mode))
                name=Path(member.filename).relative_to('Yudi-Exchange')
                executable=str(name) in ('Exchange.command',binary)
                self.assertEqual(stat.S_IMODE(mode),0o755 if executable else 0o644)
                self.assertLessEqual(member.file_size,1048576)
                if not self.ui:
                    with (self.package/name).open('xb') as out:
                        out.write(z.read(member))
                    (self.package/name).chmod(stat.S_IMODE(mode))
            if self.ui:
                # Only extract the complete, pinned ZIP after checking members.
                subprocess.run(['unzip','-qq',first.output,'-d',self.package],check=True,
                               timeout=10,umask=0o022,env={'PATH':'/usr/bin:/bin'})
                self.package=self.package/'Yudi-Exchange'
                for part in (plist,binary):
                    self.assertEqual(digest(self.package/part),digest(Path(self.ui)/part))
                info=plistlib.loads((self.package/plist).read_bytes())
                self.assertEqual(info['CFBundleExecutable'],Path(binary).name)
                self.assertEqual(info['CFBundleIdentifier'],'org.yudi.experimental.wifi-confirm')
                self.assertTrue(info['NSLocationWhenInUseUsageDescription'])
                for name in ('Exchange.command',binary):
                    self.assertEqual(stat.S_IMODE((self.package/name).stat().st_mode),0o755)
                print('offline unpack',info['CFBundleIdentifier'],digest(self.package/binary),flush=True)
            tool=self.package/'choose.pl'
            self.module=hashlib.sha256(z.read('Yudi-Exchange/choose.pl')).hexdigest()
            self.assertEqual(digest(tool),self.module)
        self.assertTrue(first.doCleanups())
        self.assertFalse(first.output.exists())
        self.assertEqual(tool.resolve().parent,self.package)
        self.assertEqual(tool.stat().st_nlink,1)
        print('curl received',self.expected,'extracted choose.pl',self.module,flush=True)
        return tool

    def save(self,tool,move):
        session=self.session()
        # Each transfer gets a new picker, owner, DHCP state and slirp.
        with patch.dict(os.environ,{'FIRST_MODE':'ordinary'}):
            session.start(False)
        destination=session.dir/'Documents'
        destination.mkdir(mode=0o700)
        path=destination/'日常收件.txt'
        relay,guest=command(session,tool,path,move)
        session.handshake()
        request=b''.join(iter(lambda:relay.recv(8192),b''))
        self.assertTrue(request.startswith(b'GET /v1/file HTTP/1.1\r\n'))
        session.push(request)
        session.eth.send(session.frame(session.seq,session.ack,17))
        session.seq+=1
        for _ in range(300):
            sn,ack,flags,data=LINK['recv_tcp'](session.eth,session.addr)
            self.assertFalse(flags&4)
            if data:
                self.assertEqual(sn,session.ack)
                relay.sendall(data)
                session.ack+=len(data)
            if flags&1:
                self.assertEqual(ack,session.seq)
                session.ack+=1
                relay.shutdown(socket.SHUT_WR)
                break
            if data:
                session.eth.send(session.frame(session.seq,session.ack,16))
        else:
            self.fail('missing FIN')
        rc=guest.wait(timeout=5)
        self.assertEqual(guest.stderr.read(),f'loaded={self.module}\n'.encode())
        self.assertEqual(guest.stdout.read(),b'')
        self.assertEqual(rc,3 if move else 0)
        self.assertIsNone(session.picker.poll())
        session.eth.send(session.frame(session.seq,session.ack,16))
        self.assertEqual(session.picker.wait(timeout=4),0)
        self.assertEqual(session.picker.stdout.read(),b'')
        self.assertFalse((session.dir/'owner').exists())
        self.assertFalse((session.dir/'work').exists())
        self.assertFalse(list(session.dir.rglob('.yudi-receive-*')))
        self.assertEqual(session.src.read_bytes(),SYNTHETIC)
        saved=path
        if move:
            self.assertEqual(path.read_bytes(),PRIOR)
            saved=session.dir/'Documents-moved'/path.name
        self.assertEqual(saved.read_bytes(),SYNTHETIC)
        self.assertEqual(saved.stat().st_nlink,1)
        # Reopen only after the real guest process has exited.
        reader='import hashlib,pathlib,sys; print(hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest())'
        actual=subprocess.check_output([sys.executable,'-IB','-c',reader,saved],timeout=4,text=True).strip()
        self.assertEqual(actual,hashlib.sha256(SYNTHETIC).hexdigest())
        session.reject(session.frame(port=session.port+1))
        self.assertTrue(session.doCleanups())
        print('moved' if move else 'normal','client_sha256='+self.module,
              'guest='+str(rc),'transport=0','verified_bytes='+str(len(SYNTHETIC)),flush=True)

    def test_fetch_then_use_delivered_client(self):
        tool=self.fetch()
        self.save(tool,False)
        self.save(tool,True)


if __name__=='__main__':
    if not READY or (BASE and not ON['BASE']):
        raise SystemExit('missing first-save replay inputs')
    unittest.main()
