# SPDX-License-Identifier: MIT
"""Managed lease hooks with a private synthetic /proc, wlan0, routing and DNS."""
from pathlib import Path
import os
import runpy
import subprocess
import tempfile
import unittest

ROOT=Path(__file__).resolve().parents[1]
SRC=ROOT/'tools/boot-menu/wifi/lease'
OUT=ROOT/'out/rec-wifi-lease'
KEY='0000000000000001000000000000000a'
OTHER='0000000000000001000000000000000b'
AP='02:00:00:00:00:01'
# Fake applet only accepts commands from the hook. No system ip binary.
BB='''#!/bin/sh
set -eu
case "$1" in
    awk|tail) exec "$@" ;;
    ip) shift ;;
    *) exit 91 ;;
esac
case "$*" in
    "-o -4 addr show dev wlan0") if test -f address; then cat address; fi ;;
    "-4 route show default") if test -f route; then cat route; fi ;;
    "addr add "*) test ! -f address; echo "5: wlan0 inet $3 scope global $7" >address ;;
    "route add default via "*) test ! -f route && test ! -e fail || exit 23
        shift 2; echo "$*" >route ;;
    "addr del "*) grep -Fq "inet $3 " address; rm address ;;
    "route del default via "*) shift 2; test "$(cat route)" = "$*"; rm route ;;
    *) exit 92 ;;
esac
'''


class Lease(unittest.TestCase):
    def setUp(self):
        OUT.mkdir(parents=True,exist_ok=True)
        ctx=tempfile.TemporaryDirectory(dir=OUT)
        self.addCleanup(ctx.cleanup)
        self.base=d=Path(ctx.name)
        run=d/'run'; run.mkdir()
        self.proc=d/'proc'; self.sys=d/'sys'
        self.pid=str(os.getpid())
        self.stat=self.proc/self.pid/'stat'
        self.stat.parent.mkdir(parents=True)
        self.pid_time(101)
        self.sys.mkdir()
        self.clock(10)
        for name,value in [('ifindex','5'),('carrier','1'),('address','02:00:00:00:00:02')]:
            (self.sys/name).write_text(value+'\n')
        self.status=run/'status'
        self.status.write_text('wpa_state=COMPLETED\nkey_mgmt=NONE\nid=7\nbssid='+AP+'\n')
        for name,s in [('busybox',BB),('ld-linux-aarch64.so.1','#!/bin/sh\ncat status\n')]:
            (run/name).write_text(s); (run/name).chmod(0o700)
        self.hook=d/'lease.sh'
        content=(SRC/'hook.sh').read_text()
        content=content.replace('state=/tmp/yudi-wifi','state='+str(d)).replace(
            'sys=/sys/class/net/wlan0','sys='+str(self.sys)).replace('proc=/proc','proc='+str(self.proc))
        content=content.replace('= 0:0:700',f'= {os.getuid()}:{os.getgid()}:700')
        self.hook.write_text(content)

    def pid_time(self,n):
        self.stat.write_text(self.pid+' (bb name) S '+'0 '*18+str(n)+'\n')

    def clock(self,n):
        (self.proc/'uptime').write_text(f'{n}.17 11.27\n')

    def event(self,*args,ok=True,**env):
        variables=dict(PATH='/usr/bin:/bin',interface='wlan0',YUDI_LEASE_KEY=KEY,ip='10.0.0.10',
                       router='10.0.0.1',mask='24',dns='10.0.0.3',lease='60')
        variables.update(env)
        proc=subprocess.run(['sh',self.hook,*args],env=variables,timeout=4,capture_output=True,text=True)
        if ok:
            self.assertEqual(proc.returncode,0,(args,proc.stderr))
        else:
            self.assertNotEqual(proc.returncode,0,args)

    def reserve(self):
        self.event('reserve',KEY,self.pid,'7',AP)
        (self.base/'dhcp.pid').write_text(self.pid+'\n')
        self.event('deconfig')

    def acquire(self):
        self.reserve(); self.event('bound')
        self.assertEqual((self.base/'lease.ready').read_text(),KEY+' 70\n')

    def snapshot(self):
        return {p.name:p.read_bytes() for p in self.base.rglob('*') if p.is_file()}

    def cleared(self):
        for f in ['lease','lease.record','lease.claim','lease.ready','resolver/resolv.conf',
                  'run/address','run/route','dhcp.pid']:
            self.assertFalse((self.base/f).exists(),f)
        self.event('recover')

    def test_renew_deconfig_and_leave(self):
        self.acquire()
        inode=(self.base/'resolver/resolv.conf').stat().st_ino
        self.clock(35); self.event('renew')
        self.assertEqual((self.base/'lease.ready').read_text(),KEY+' 95\n')
        self.assertEqual(inode,(self.base/'resolver/resolv.conf').stat().st_ino)
        self.event('renew',ip='10.0.0.12',dns='10.0.0.8')
        self.assertEqual((self.base/'lease').read_text(),'10.0.0.12/24 10.0.0.1 10.0.0.8\n')
        self.event('recover')
        self.event('deconfig')
        self.assertFalse((self.base/'lease.ready').exists())
        self.event('release',KEY); self.cleared()

    def test_reboot_and_pid_reuse(self):
        self.acquire(); self.clock(81)
        self.event('recover',ok=False) # live owner exclusively handles expiry
        self.pid_time(200)
        self.event('recover'); self.cleared()
        self.acquire_after_reset()
        self.stat.unlink(); self.event("recover",ok=False)
        self.stat.parent.rmdir(); self.event('recover'); self.cleared()

    def acquire_after_reset(self):
        self.clock(10); self.acquire()

    def test_invalid_late_and_changed_station(self):
        self.reserve()
        for old in ('','1','-1','1a','4294967296','001'):
            self.event('bound',lease=old,ok=False)
        self.event('bound')
        before=self.snapshot()
        self.event('release',OTHER,ok=False)
        self.event('renew',YUDI_LEASE_KEY=OTHER,ok=False)
        self.assertEqual(before,self.snapshot())
        self.status.write_text('wpa_state=COMPLETED\nkey_mgmt=NONE\nid=8\nbssid='+AP+'\n')
        self.event('renew',ok=False)
        self.event('release',KEY); self.cleared()
        self.event('renew',ok=False)

    def test_manual_and_legacy(self):
        (self.base/'lease').write_text('legacy\n')
        self.event('recover',ok=False)
        self.assertEqual((self.base/'lease').read_text(),'legacy\n')
        (self.base/'lease').unlink()
        (self.base/'run/route').write_text('default via 10.0.0.1 dev wlan0 metric 99\n')
        self.event('reserve',KEY,self.pid,'7',AP,ok=False)
        self.assertTrue((self.base/'run/route').exists())

    def test_keep_foreign_state(self):
        self.acquire()
        for f,other in [('run/address','5: wlan0 inet 10.0.0.10/24 scope global wlan0\n'),
                        ('run/route','default via 10.0.0.1 dev wlan0 metric 99\n'),
                        ('resolver/resolv.conf','nameserver 10.0.0.98\n')]:
            p=self.base/f; original=p.read_text(); p.write_text(other)
            before=self.snapshot(); self.event('release',KEY,ok=False)
            self.assertEqual(before,self.snapshot())
            p.write_text(original)
        dns=self.base/'resolver/resolv.conf'
        dns.rename(dns.with_suffix('.old')); dns.write_text('nameserver 10.0.0.3\n')
        before=self.snapshot(); self.event('release',KEY,ok=False)
        self.assertEqual(before,self.snapshot())

    def test_interface_replaced(self):
        self.acquire()
        addr=self.base/'run/address'; route=self.base/'run/route'
        saved=(addr.read_text(),route.read_text())
        (self.sys/'ifindex').write_text('8\n')
        self.event('renew',ok=False)
        self.event('release',KEY)
        self.assertEqual(saved,(addr.read_text(),route.read_text()))
        self.assertFalse((self.base/'lease.ready').exists())
        self.event('reserve',OTHER,self.pid,'7',AP,ok=False)

    def test_multiple_addresses(self):
        self.acquire()
        addr=self.base/'run/address'
        addr.write_text(addr.read_text()+'5: wlan0 inet 10.0.0.12/24 scope global wlan0\n')
        before=self.snapshot(); self.event('release',KEY,ok=False)
        self.assertEqual(before,self.snapshot())

    def test_interrupted_route_install(self):
        self.reserve(); (self.base/'run/fail').touch()
        self.event('bound',ok=False)
        self.assertFalse((self.base/'lease.ready').exists())
        self.stat.unlink(); self.event("recover",ok=False)
        self.stat.parent.rmdir(); self.event('recover'); self.cleared()

    def test_projection(self):
        folder=runpy.run_path(str(SRC/'stage.py'))['stage'](self.base/'tree')
        self.assertIn('exec ./busybox udhcpc -f', (folder/'link.sh').read_text())
        self.assertNotIn('udhcpc -i wlan0 -n -q', (folder/'link.sh').read_text())
        self.assertIn('q.status==YW_READY && yw_dhcp.key[0]',(folder/'leave-producer.inc').read_text())
        auto=(folder/'auto.sh').read_text()
        self.assertLess(auto.index('sh lease.sh recover'),auto.index('sh link.sh ready'))
        self.assertEqual((folder/'lease.sh').read_bytes(),(SRC/'hook.sh').read_bytes())
        binary=self.base/'producer'
        subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-I',folder,'-I',SRC.parent,
                        Path(__file__).with_name('fox_wifi_lease.c'),'-o',binary],check=True)
        subprocess.run([binary],check=True,timeout=4)


if __name__=='__main__':
    unittest.main()
