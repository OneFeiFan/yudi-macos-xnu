#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Replay the Finder menu against a private socket pair and disposable documents."""
from pathlib import Path
import os
import runpy
import stat
import zipfile
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
FILES = ROOT/'tools/boot-menu/files'
OUT = os.getenv('YUDI_SAVE_OUT')
FIXTURE = r'''
use strict;
use warnings;
use Socket qw(AF_UNIX SOCK_STREAM SHUT_WR);
use Errno qw(ENOSPC EIO);
use Digest::SHA qw(sha256_hex);
my ($tool,$fault,$dir)=@ARGV;
do $tool or die 'client';
my $leaf='work copy.txt';
my $destination="$dir/chosen/$leaf";
my $body='synthetic transfer';
my $old='local replacement';
my $key='a'x16;
socketpair(my $client,my $peer,AF_UNIX,SOCK_STREAM,0) or die;
my $reply="HTTP/1.1 200 OK\r\nContent-Length: ".length($body)."\r\nX-Yudi-SHA256: ".
    sha256_hex($body)."\r\nConnection: close\r\n\r\n";
$reply.=($fault eq 'truncated' ? substr($body,0,3) : $body);
syswrite($peer,$reply)==length($reply) or die;
shutdown($peer,SHUT_WR) or die;
my $sync=\&YudiFiles::durable;
my $write=\&YudiFiles::put;
my $dial=0;
sub insert {
    my ($f,$text)=@_;
    open(my $fd,'>',$f) or die;
    print {$fd} $text or die;
    close($fd) or die;
}
no warnings qw(once redefine);
local *YudiFiles::dialog=sub {
    die 'picker' unless $_[0]=~/choose file name/ && $_[0]=~/hidden answer/;
    return "receive\n$destination\n$key\n";
};
local *YudiFiles::connect_rec=sub { ++$dial;return $client; };
local *YudiFiles::put=sub {
    if ($fault eq 'full' && -f $_[0]) { $!=ENOSPC;die 'no space'; }
    $write->(@_);
};
local *YudiFiles::durable=sub {
    my ($fd)=@_;
    my $directory=-d $fd;
    if ($fault eq 'file-sync' && !$directory) { $!=EIO;die 'sync'; }
    $sync->($fd);
    if (!$directory && $fault eq 'before-crash') { POSIX::_exit(97); }
    if (!$directory && $fault eq 'collision') { insert($destination,$old); }
    if (!$directory && $fault eq 'moved-early') {
        rename("$dir/chosen","$dir/moved") or die;
        mkdir("$dir/chosen") or die;
        insert($destination,$old);
    }
    return unless $directory;
    if ($fault eq 'dir-sync') { $!=EIO;die 'sync'; }
    if ($fault eq 'moved-late') {
        rename("$dir/chosen","$dir/moved") or die;
        mkdir("$dir/chosen") or die;
        insert($destination,$old);
    }
    if ($fault eq 'replaced') {
        rename($destination,"$dir/published") or die;
        insert($destination,$old);
    }
    if ($fault eq 'symlink') {
        rename($destination,"$dir/published") or die;
        symlink("$dir/published",$destination) or die;
    }
    if ($fault eq 'changed') { insert($destination,'X'x length($body)); }
    if ($fault eq 'linked') { link($destination,"$dir/alias") or die; }
    if ($fault eq 'cancel-late') { kill 'TERM',$$; }
    if ($fault eq 'crash') { POSIX::_exit(97); }
};
require POSIX;
my $status=YudiFiles::run('menu','--rec');
die 'dial count' unless $dial==($fault eq 'exists'?0:1);
exit $status;
'''


def run_case(tool,work,fault):
    chosen=work/'chosen'
    chosen.mkdir(mode=0o700)
    dest=chosen/'work copy.txt'
    if fault=='exists':
        dest.write_bytes(b'prior')
    result=subprocess.run(['perl','-e',FIXTURE,str(tool),fault,str(work)],cwd=work,
                          capture_output=True,timeout=5)
    if result.stderr or result.stdout:
        raise AssertionError('unexpected client output')
    return result.returncode,dest


DATA=b'synthetic transfer'
OTHER=b'local replacement'


@unittest.skipUnless(OUT,'set YUDI_SAVE_OUT to a private test directory')
class Save(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=tempfile.TemporaryDirectory(dir=OUT)
        cls.addClassCleanup(tmp.cleanup)
        cls.base=Path(tmp.name).resolve()
        source=runpy.run_path(str(FILES.parent/'rec-files.py'))
        client=os.getenv('YUDI_FETCH_CLIENT')
        cls.archive=source['finder'](Path(client) if client else None)
        installed=os.getenv('YUDI_INSTALLER_DIR')
        cls.bundle=(Path(installed).resolve()/'rec-files/Yudi-Exchange.zip' if installed
                    else cls.base/'Yudi-Exchange.zip')
        if not installed:
            cls.bundle.write_bytes(cls.archive)
        cls.tool=cls.base/'choose.pl'
        with zipfile.ZipFile(cls.bundle) as z:
            cls.tool.write_bytes(z.read('Yudi-Exchange/choose.pl'))

    def case(self,scenario,expected):
        tmp=tempfile.TemporaryDirectory(dir=self.base)
        self.addCleanup(tmp.cleanup)
        work=Path(tmp.name)
        rc,dest=run_case(self.tool,work,scenario)
        self.assertEqual(rc,expected,scenario)
        if scenario!='before-crash':
            self.assertFalse(list(work.rglob('.yudi-receive-*')),scenario)
        return work,dest

    def test_only_shipping_client(self):
        self.assertEqual(self.bundle.read_bytes(),self.archive)
        self.assertEqual(self.tool.read_bytes(),(FILES/'choose.pl').read_bytes())
        if os.getenv('YUDI_INSTALLER_DIR'):
            self.assertFalse((self.bundle.parents[1]/'Yudi-Save.zip').exists())

    def test_package(self):
        with zipfile.ZipFile(self.bundle) as z:
            expected=['Exchange.command','choose.pl','README.md','LICENSE']
            if os.getenv('YUDI_FETCH_CLIENT'):
                expected.extend('YudiWiFiConfirm.app/Contents/'+s for s in ('Info.plist','MacOS/YudiWiFiConfirm'))
            self.assertEqual(z.namelist(),['Yudi-Exchange/'+s for s in expected])
            cmd=z.getinfo('Yudi-Exchange/Exchange.command')
            self.assertEqual(stat.S_IMODE(cmd.external_attr>>16),0o755)
            self.assertEqual(z.read(cmd),(FILES/'Exchange.command').read_bytes())

    def test_normal_reopen_from_new_process(self):
        work,dest=self.case('normal',0)
        self.assertEqual(dest.stat().st_nlink,1)
        self.assertEqual(stat.S_IMODE(dest.stat().st_mode),0o600)
        code='import pathlib,sys; assert pathlib.Path(sys.argv[1]).read_bytes()==b"synthetic transfer"'
        subprocess.run(['python3','-IB','-c',code,str(dest)],cwd=work,check=True,timeout=4)

    def test_collision(self):
        for scenario,content in (('exists',b'prior'),('collision',OTHER)):
            with self.subTest(scenario=scenario):
                _,dest=self.case(scenario,6)
                self.assertEqual(dest.read_bytes(),content)

    def test_before_publish_move(self):
        work,dest=self.case('moved-early',1)
        self.assertEqual(dest.read_bytes(),OTHER)
        self.assertFalse((work/'moved'/dest.name).exists())

    def test_after_publish_move(self):
        work,dest=self.case('moved-late',3)
        self.assertEqual(dest.read_bytes(),OTHER)
        self.assertEqual((work/'moved'/dest.name).read_bytes(),DATA)

    def test_after_publish_change(self):
        work,dest=self.case('replaced',3)
        self.assertEqual((work/'published').read_bytes(),DATA)
        self.assertEqual(dest.read_bytes(),OTHER)
        _,dest=self.case('changed',3)
        self.assertEqual(dest.read_bytes(),b'X'*len(DATA))

    def test_after_publish_alias(self):
        work,dest=self.case('symlink',3)
        self.assertTrue(dest.is_symlink())
        self.assertEqual((work/'published').read_bytes(),DATA)
        work,dest=self.case('linked',3)
        self.assertEqual((work/'alias').read_bytes(),DATA)
        self.assertEqual(dest.stat().st_nlink,2)

    def test_no_space_disconnect_and_sync(self):
        for scenario in ('full','truncated','file-sync'):
            with self.subTest(scenario=scenario):
                _,dest=self.case(scenario,1)
                self.assertFalse(dest.exists())
        for scenario in ('dir-sync','cancel-late'):
            with self.subTest(scenario=scenario):
                _,dest=self.case(scenario,3)
                self.assertEqual(dest.read_bytes(),DATA)

    def test_abrupt_process_exit(self):
        work,dest=self.case('before-crash',97)
        self.assertFalse(dest.exists())
        hidden=list(work.rglob('.yudi-receive-*'))
        self.assertEqual(len(hidden),1)
        self.assertEqual(stat.S_IMODE(hidden[0].stat().st_mode),0o600)
        _,dest=self.case('crash',97)
        self.assertEqual(dest.read_bytes(),DATA)


if __name__=='__main__':
    unittest.main()
