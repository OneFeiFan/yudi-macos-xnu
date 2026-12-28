#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Drive the actual menu sender and single-file receiver, injecting synthetic edits."""
import hashlib
import io
import os
from pathlib import Path
import runpy
import subprocess as sp
import sys
import tempfile
import unittest
import zipfile

ROOT=Path(__file__).resolve().parents[1]
MENU=ROOT/'tools/boot-menu'
FILES=MENU/'files'
ONCE=runpy.run_path(str(ROOT/'tests/test_fox_file_once.py'))
DATA=ONCE['DATA']
NEW=bytes([66])*len(DATA)
PREFIX='Yudi-Exchange/'
SOURCE='e9c26c465425e92c910a13d28979f17fd54316f1a2b43711c2b3842366ce7a64'
CANDIDATE=os.getenv('YUDI_WORKDAY_ZIP')
PRIVATE=os.getenv('YUDI_SESSION_DIR')
BASELINE=os.getenv('YUDI_FILE_BEFORE')=='1'
FRAME=r'''
use strict;
use warnings;
my ($tool,$path,$event)=@ARGV;
my $code=<STDIN>;
chomp $code;
do $tool or die 'loader';
my $put=\&YudiFiles::put;
my $end=\&YudiFiles::at_end;
my ($chunks,$changed)=(0,0);
sub update {
    die 'repeated change' if ++$changed>1;
    if ($event eq 'same-length-ack') {
        open(my $f,'>',$path) or die;
        print {$f} 'B'x(-s "$path.next") or die;
        close $f or die;
    } else {
        rename "$path.next",$path or die;
    }
}
no warnings qw(once redefine);
local *YudiFiles::dialog=sub { return "send\n$path\n$code\n"; };
local *YudiFiles::connect_rec=sub {
    my $s=YudiFiles::transport('--private-socket');
    update() if $event eq 'dial';
    return $s;
};
local *YudiFiles::put=sub {
    $put->(@_);
    if (++$chunks==2) {
        update() if $event eq 'middle';
        if ($event eq 'interrupted') {kill 'TERM',$$;}
    }
    if ($chunks==1 && $event eq 'collision') {
        open(my $f,'>',"inbox/新副本 文档.txt") or die;
        print {$f} 'inbox original' or die;
        close $f or die;
    }
};
local *YudiFiles::at_end=sub {
    $end->(@_);
    update() if -S $_[0] && ($event eq 'ack'||$event eq 'same-length-ack');
};
exit YudiFiles::run('menu','--rec');
'''


def digest(data):
    return hashlib.sha256(data).hexdigest()


def baseline():
    if PRIVATE:
        session=Path(PRIVATE)
        assert 'launcher_sha256=b87b688de2e2685d89a1a0fe957828f7c6bda2588ad280c461f50ca7ea34fab1\n' in (
            session/'prepared/candidate.conf').read_text()
        raw=(session/'installer/rec-files/Yudi-Exchange.zip').read_bytes()
        assert raw==(session/'projection/system/bin/yudi-files/Yudi-Exchange.zip').read_bytes()
        assert digest(raw)=='e979e982187bf4ebb7dc768ee3de40f729b17b286ba503b5ff6e6134fc050621'
        return raw
    return runpy.run_path(str(MENU/'rec-files.py'))['finder']()


def reopen(path):
    got=sp.check_output([sys.executable,'-IB','-c',
        'import hashlib,sys; print(hashlib.sha256(open(sys.argv[1],"rb").read()).hexdigest())',
        path],text=True)
    return got.strip()


class Workday(unittest.TestCase):
    start=ONCE['Once'].start
    check_status=ONCE['Once'].check_status
    setUp=ONCE['Once'].setUp

    @classmethod
    def setUpClass(cls):
        tmp=tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        work=Path(tmp.name).resolve()
        ONCE['Once'].setUp.__globals__['OUT']=work
        cls.binary=work/'exchange'
        sp.run(['cc','-O2','-Wall','-Wextra','-Werror',FILES/'exchange.c','-x','c','-',
                '-lcrypto','-Wl,--wrap=fsync,--wrap=write','-o',cls.binary],
               input=ONCE['WRAPS'],text=True,check=True)
        raw=baseline()
        with zipfile.ZipFile(io.BytesIO(raw)) as original:
            assert digest(original.read(PREFIX+'choose.pl'))==SOURCE
        if not BASELINE:
            recipe=runpy.run_path(str(FILES/'workday/stage.py'))
            built=recipe['project'](raw)
            if CANDIDATE:
                assert built==Path(CANDIDATE).read_bytes()
            with zipfile.ZipFile(io.BytesIO(raw)) as old,zipfile.ZipFile(io.BytesIO(built)) as new:
                assert old.namelist()==new.namelist()
                assert [i for i in old.namelist() if old.read(i)!=new.read(i)]==[PREFIX+'choose.pl']
                assert all(old.getinfo(i).external_attr==new.getinfo(i).external_attr for i in old.namelist())
                assert new.read(PREFIX+'choose.pl')!=old.read(PREFIX+'choose.pl')
            raw=built
        with zipfile.ZipFile(io.BytesIO(raw)) as tool:
            cls.client=work/'choose.pl'
            cls.client.write_bytes(tool.read(PREFIX+'choose.pl'))
        print('zip',digest(raw),'client',digest(cls.client.read_bytes()),flush=True)

    def transfer(self,event,local=0,remote=0,edited=False,fail='',body=DATA):
        self.src.write_bytes(body)
        self.src.with_name(self.src.name+'.next').write_bytes(NEW)
        proc,key=self.start('receive',fd=True,fail=fail)
        self.assertEqual(len(key),16)
        guest=sp.run(['/usr/bin/perl','-e',FRAME,self.client,self.src,event],
                    input=key+b'\n',cwd=self.dir,capture_output=True,timeout=6)
        self.assertFalse(guest.stderr or guest.stdout,'client must not log filenames or tokens')
        self.assertEqual(guest.returncode,local)
        self.check_status(proc,remote)
        self.assertEqual(reopen(self.src),digest(NEW if edited else body))
        if event=='collision':
            self.assertEqual(reopen(self.dst),digest(b'inbox original'))
        elif remote in (0,3):
            self.assertEqual(reopen(self.dst),digest(body))
        else:
            self.assertFalse(self.dst.exists())
        print(event,'guest',local,'controller',remote,'edited',int(edited),
              'copy_present',int(self.dst.exists()),flush=True)

    def test_atomic_save_before_header(self):
        self.transfer('dial',*((0,0) if BASELINE else (7,1)),edited=True)

    def test_atomic_save_during_stream(self):
        self.transfer('middle',*((0,0) if BASELINE else (7,1)),edited=True)

    def test_atomic_save_during_ack(self):
        self.transfer('ack',0 if BASELINE else 8,edited=True)

    def test_in_place_save_during_ack(self):
        self.transfer('same-length-ack',0 if BASELINE else 8,edited=True)

    def test_unedited(self):
        self.transfer('stable')

    def test_empty(self):
        self.transfer('empty',body=b'')

    def test_one_byte(self):
        self.transfer('one',body=b'1')

    def test_interruption_after_first_block(self):
        self.transfer('interrupted',1,1)

    def test_host_out_of_space(self):
        self.transfer('full',1,1,fail='full')

    def test_host_collision_after_grant(self):
        self.transfer('collision',1,1)

    def test_host_lost_commit_confirmation(self):
        self.transfer('sync',1,3,fail='dir')

    def test_receiver_after_shared_copy_change(self):
        test=runpy.run_path(str(ROOT/'tests/test_fox_file_save.py'))
        code,dest=test['run_case'](self.client,self.dir,'received')
        self.assertEqual((code,reopen(dest)),(0,digest(test['DATA'])))

    def test_reject_unmatched_archive(self):
        recipe=runpy.run_path(str(FILES/'workday/stage.py'))
        with self.assertRaises(ValueError):
            recipe['project'](baseline()+b'X')


if __name__=='__main__':
    unittest.main()
