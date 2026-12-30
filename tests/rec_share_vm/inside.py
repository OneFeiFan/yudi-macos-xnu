# SPDX-License-Identifier: MIT
"""Runs inside the VM. /data is f2fs as on the tablet, macOS is a network
namespace with Linux's own NFS client. inside.py BUILD [test names]
"""
import os
from pathlib import Path
import random
import shutil
import socket
import struct
import subprocess as sp
import sys
import threading
import time
import unittest
import warnings

warnings.simplefilter('ignore')
BUILD = Path(sys.argv[1])
SHARE, MAC, TOOLS = Path('/data/media/0/macOS'), Path('/mnt/mac'), Path('/data/adb/yudi-tools')
NETLOG, WATCHLOG = open('/tmp/net.log', 'w'), open('/tmp/watch.log', 'a')
OPTIONS = 'vers=3,tcp,port=2049,mountport=2049,mountproto=tcp,nolock,hard,rsize=131072,wsize=131072'


def sh(command, ok=True):
    r = sp.run(['sh', '-c', command], capture_output=True, text=True)
    if ok and r.returncode:
        raise RuntimeError((command, r.stdout, r.stderr))
    return r.stdout


def world():
    sh('set -e; mkdir -p /system/bin /system/etc /data /mnt/mac /build; cp -a /etc/. /system/etc/; mv /etc /etc.old 2>/dev/null || rm -rf /etc; '
       'ln -s /system/etc /etc; ln -s "$(command -v mksh)" /system/bin/sh; ip link set lo up; mount -t f2fs /dev/vda /data; '
       'mkdir -p /data/media/0 /data/adb/yudi-tools /data/private; chown 1023:1023 /data/media/0; chattr +F /data/media/0; '
       'ip link add xnu0 type veth peer name en0; mkdir /tmp/rsys; mount -t sysfs s /tmp/rsys; umount /sys; mount -t tmpfs t /sys; '
       'mkdir -p /sys/class/net /sys/devices /sys/module/xnu; mount --bind /tmp/rsys/devices /sys/devices; '
       'mount --bind /tmp/rsys/class/net /sys/class/net; ethtool -K xnu0 tx off gso off tso off gro off; ip link set xnu0 up')
    Path('/data/private/secret').write_text('not for macOS')
    # xnu-net in its deployed mode, before any Wi-Fi: no resolver file.
    os.makedirs('/tmp/yudi-wifi/resolver', 0o755)
    net = sp.Popen([BUILD/'xnu-net', '192.168.77.3', '--rec-dns'], stderr=NETLOG)
    Path('/tmp/dhcp').write_text('#!/bin/sh\n[ "$1" = bound ] || exit 0\nip addr add $ip/24 dev en0\nip route add default via $router\necho $ip > /tmp/en0\n')
    os.chmod('/tmp/dhcp', 0o755)
    mac = sp.Popen(['unshare', '-n', 'sh', '-c', 'echo; read go; ip link set lo up; ethtool -K en0 tx off gso off tso off >/dev/null; '
                    'ip link set en0 up; exec busybox udhcpc -f -i en0 -t 30 -T 1 -A 1 -s /tmp/dhcp'],
                   stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.DEVNULL)
    mac.stdout.readline()
    sh(f'ip link set en0 netns {mac.pid}')
    mac.stdin.write(b'go\n')
    mac.stdin.flush()
    return net, mac


class Rpc:
    """A raw caller on the private socket, for what a normal client never sends."""
    def __init__(self):
        self.s = socket.socket(socket.AF_UNIX)
        self.s.settimeout(10)
        self.s.connect('/tmp/yudi-share/nfs')
        self.xid = random.getrandbits(31)

    def raw(self, body):
        self.s.sendall(struct.pack('>I', len(body) | 1 << 31)+body)
        n = struct.unpack('>I', self.exact(4))[0] & 0x7fffffff
        return self.exact(n)

    def exact(self, n):
        b = b''
        while len(b) < n:
            part = self.s.recv(n-len(b))
            if not part:
                raise EOFError
            b += part
        return b

    def call(self, proc, args=b'', prog=100003, vers=3, xid=None):
        self.xid += 1
        r = self.raw(struct.pack('>10I', xid or self.xid, 0, 2, prog, vers, proc, 0, 0, 0, 0)+args)
        assert struct.unpack_from('>5I', r, 0)[1:3] == (1, 0)
        return struct.unpack_from('>I', r, 20)[0], r[24:]

    @staticmethod
    def opaque(b):
        return struct.pack('>I', len(b))+b+bytes(-len(b) % 4)

    def root(self):
        code, r = self.call(1, self.opaque(b'/'), prog=100005)
        n = struct.unpack_from('>I', r, 4)[0]
        return r[8:8+n]

    def lookup(self, h, name):
        code, r = self.call(3, self.opaque(h)+self.opaque(name))
        status = struct.unpack_from('>I', r)[0]
        n = struct.unpack_from('>I', r, 4)[0] if not status else 0
        return status, r[8:8+n]


class Share(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.net, cls.mac = world()
        cls.start()
        cls.until(lambda: Path('/tmp/en0').exists(), 20, 'DHCP')
        cls.mount()

    @staticmethod
    def until(check, seconds, what):
        end = time.time()+seconds
        while time.time() < end:
            if check():
                return
            time.sleep(.1)
        raise AssertionError(what+sh('cat /tmp/net.log /tmp/watch.log; dmesg | tail -5', False))

    @classmethod
    def start(cls):
        os.makedirs('/tmp/yudi-tools', exist_ok=True)
        cls.server = sp.Popen([BUILD/'yudi-host', 'watch', TOOLS], stdout=WATCHLOG, stderr=sp.STDOUT, preexec_fn=lambda: os.umask(0o77))
        cls.until(lambda: Path('/tmp/yudi-share/http').exists(), 10, 'share')

    @classmethod
    def stop(cls):
        cls.server.kill()
        cls.server.wait()

    @classmethod
    def inmac(cls, *args, ok=True):
        r = sp.run(['nsenter', '-n', '-t', str(cls.mac.pid), *args], capture_output=True, text=True)
        if ok and r.returncode:
            raise RuntimeError((args, r.stdout, r.stderr))
        return r.stdout

    @classmethod
    def mount(cls):
        cls.inmac('mount', '-t', 'nfs', '-o', OPTIONS, '192.168.77.5:/', str(MAC))

    def setUp(self):
        for p in SHARE.iterdir():
            shutil.rmtree(p) if p.is_dir() and not p.is_symlink() else p.unlink()
        sh('echo 3 > /proc/sys/vm/drop_caches')

    def fresh(self):
        sh(f'umount {MAC}')
        self.mount()

    def test_01_offline_and_private(self):
        self.assertFalse(Path('/tmp/yudi-wifi/resolver/resolv.conf').exists())
        self.assertIn('192.168.77.5/mac', self.inmac('curl', '-fsS', '-m', '5', 'http://192.168.77.5/'))
        self.assertIn('mount_nfs', self.inmac('curl', '-fsS', '-m', '5', 'http://192.168.77.5/mac'))
        # Nothing else answers on that address, and no process listens on TCP.
        self.assertEqual(sp.run(['nsenter', '-n', '-t', str(self.mac.pid), 'curl', '-s', '-m', '2', 'http://192.168.77.5:8080/']).returncode, 28)
        self.assertEqual(sh('ss -Hltn'), '')
        self.assertEqual([oct(Path(p).stat().st_mode & 0o777) for p in ('/tmp/yudi-share/nfs', '/tmp/yudi-share/http')], ['0o600']*2)
        self.assertEqual(Path('/tmp/yudi-share/nfs').stat().st_uid, 2000)

    def test_02_both_ways(self):
        data = os.urandom(40 << 20)
        (MAC/'工作').mkdir()
        t = time.time()
        with open(MAC/'工作/方案 1.bin', 'wb') as f:
            f.write(data)
            os.fsync(f.fileno())
        print(f'  40 MB written in {time.time()-t:.1f} s (emulated)', flush=True)
        sh('echo 3 > /proc/sys/vm/drop_caches')
        t = time.time()
        self.assertEqual((MAC/'工作/方案 1.bin').read_bytes(), data)
        print(f'  40 MB read in {time.time()-t:.1f} s (emulated)', flush=True)
        there = SHARE/'工作/方案 1.bin'
        self.assertEqual(there.read_bytes(), data)
        for p, mode in ((SHARE, 0o2770), (there.parent, 0o2770), (there, 0o660)):
            st = p.stat()
            self.assertEqual((st.st_uid, st.st_gid, st.st_mode & 0o7777), (1023, 1023, mode), p)
        # An Android app replaces the file. macOS sees it after its cache time.
        there.write_bytes(b'from android')
        (SHARE/'照片.jpg').write_bytes(b'jpeg')
        self.until(lambda: (MAC/'照片.jpg').exists() and (MAC/'工作/方案 1.bin').read_bytes() == b'from android', 70, 'Android change')
        st = (MAC/'照片.jpg').stat()
        self.assertEqual((st.st_uid, st.st_gid), (501, 20))

    def test_03_everyday_operations(self):
        a = MAC/'a.txt'
        a.write_text('one')
        with open(a, 'a') as f:
            f.write(' two')
        os.truncate(a, 5)
        self.assertEqual((SHARE/'a.txt').read_text(), 'one t')
        os.utime(a, (1000000000, 1234567890))
        self.assertEqual((SHARE/'a.txt').stat().st_mtime, 1234567890)
        a.chmod(0o755)
        self.assertEqual((SHARE/'a.txt').stat().st_mode & 0o777, 0o770)
        self.assertTrue(os.access(a, os.X_OK))
        a.chmod(0o644)
        self.assertEqual((SHARE/'a.txt').stat().st_mode & 0o777, 0o660)
        os.chown(a, 501, 20)  # accepted, Android's owner stays
        self.assertEqual((SHARE/'a.txt').stat().st_uid, 1023)
        (MAC/'dir').mkdir()
        a.rename(MAC/'dir/b.txt')
        self.assertEqual(sorted(p.name for p in SHARE.rglob('*')), ['b.txt', 'dir'])
        (MAC/'c').write_text('c')
        os.replace(MAC/'c', MAC/'dir/b.txt')
        self.assertEqual((MAC/'dir/b.txt').read_text(), 'c')
        with self.assertRaises(OSError):
            (MAC/'dir').rmdir()
        (MAC/'dir/b.txt').unlink()
        (MAC/'dir').rmdir()
        self.assertEqual(list(SHARE.iterdir()), [])
        with self.assertRaises(FileNotFoundError):
            (MAC/'dir').stat()
        with self.assertRaises(FileExistsError):
            for _ in range(2):
                os.close(os.open(MAC/'x', os.O_CREAT | os.O_EXCL))
        with self.assertRaises(OSError):
            (MAC/('长'*90)).write_text('')
        os.symlink('x', MAC/'link')
        self.assertEqual(os.readlink(MAC/'link'), 'x')
        with self.assertRaises(OSError):
            os.link(MAC/'x', MAC/'hard')
        self.assertGreater(shutil.disk_usage(MAC).total, 2 << 30)

    def test_04_names_ignore_case(self):
        (MAC/'Report.TXT').write_text('1')
        self.assertEqual((MAC/'report.txt').read_text(), '1')
        self.assertEqual([p.name for p in MAC.iterdir()], ['Report.TXT'])

    def test_05_large_directory(self):
        names = {f'文件 {i:05}.txt' for i in range(3000)}
        for n in names:
            (SHARE/n).touch()
        self.fresh()
        seen = [e.name for e in os.scandir(MAC)]
        self.assertEqual(len(seen), 3000, 'repeated or lost entries')
        self.assertEqual(set(seen), names)
        self.assertEqual(len([e for e in os.scandir(MAC) if e.is_file()]), 3000)
        shutil.rmtree(MAC, ignore_errors=True)
        self.assertEqual(list(SHARE.iterdir()), [])

    def test_06_a_real_tree(self):
        sh(f'cp -r /usr/include/linux /usr/include/c++ {MAC}/; cp /usr/bin/busybox {MAC}/')
        self.fresh()
        sh(f'diff -r /usr/include/linux {MAC}/linux; diff -r /usr/include/c++ {MAC}/c++; cmp /usr/bin/busybox {MAC}/busybox')
        self.assertIn('BusyBox', sh(f'{MAC}/busybox | head -1'))

    def test_07_random_access(self):
        """What a disk image inside the folder does, against a local model."""
        rng = random.Random(7)
        model = bytearray()
        path = MAC/'image'
        fd = os.open(path, os.O_RDWR | os.O_CREAT)
        for step in range(1500):
            op = rng.random()
            at = rng.randrange(0, 3 << 20)
            n = rng.choice((1, 511, 4096, 8191, 65536, 200000))
            if op < .5:
                b = rng.randbytes(n)
                os.pwrite(fd, b, at)
                if len(model) < at+n:
                    model.extend(bytes(at+n-len(model)))
                model[at:at+n] = b
            elif op < .9:
                self.assertEqual(os.pread(fd, n, at), bytes(model[at:at+n]), step)
            elif op < .95:
                os.ftruncate(fd, at)
                model = model[:at] if at <= len(model) else model+bytes(at-len(model))
            else:
                os.fsync(fd)
                os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED)
        os.close(fd)
        self.assertEqual((SHARE/'image').read_bytes(), bytes(model))
        self.fresh()
        self.assertEqual(path.read_bytes(), bytes(model))

    def test_08_parallel(self):
        def work(i):
            for k in range(12):
                p = MAC/f'{i}-{k}'
                p.write_bytes(bytes([i])*(300000+k))
                p.rename(MAC/f'done-{i}-{k}')
        threads = [threading.Thread(target=work, args=(i,)) for i in range(6)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        self.assertEqual({p.name: (p.stat().st_size, set(p.read_bytes())) for p in SHARE.iterdir()},
                         {f'done-{i}-{k}': (300000+k, {i}) for i in range(6) for k in range(12)})

    def test_09_service_restarts(self):
        """macOS keeps its open files, the way a crash or an update looks."""
        # Forked before the file is open: a child would have to flush it first.
        later = sp.Popen(['sh', '-c', f'umask 077; read go; sleep 2; exec {BUILD}/yudi-host watch {TOOLS}'],
                         stdin=sp.PIPE, stdout=WATCHLOG, stderr=sp.STDOUT)
        f = open(MAC/'log', 'wb', buffering=0)
        f.write(b'before ')
        self.stop()
        type(self).server = later
        later.stdin.write(b'go\n')
        later.stdin.flush()
        t = time.time()
        f.write(b'after')
        os.fsync(f.fileno())
        f.close()
        print(f'  recovered after {time.time()-t:.1f} s', flush=True)
        self.assertEqual((SHARE/'log').read_bytes(), b'before after')
        self.assertEqual((MAC/'log').read_bytes(), b'before after')
        self.assertEqual((TOOLS/'share.key').stat().st_mode & 0o777, 0o600)

    def test_10_deleted_while_open(self):
        with open(MAC/'big', 'wb') as f:
            f.write(bytes(1 << 20))
            f.flush()
            (MAC/'big').unlink()
            f.write(b'still fine')
        self.until(lambda: not list(SHARE.iterdir()), 5, 'left over')

    def test_11_stays_inside(self):
        c = Rpc()
        root = c.root()
        self.assertEqual(c.lookup(root, b'..')[1], root)
        os.symlink('/data/private', SHARE/'out')
        for name in (b'../../private', b'/data/private/secret', b'a/b', b'x\0y', b'\xff\xfe', b''):
            self.assertEqual(c.lookup(root, name)[0], 2, name)
        status, link = c.lookup(root, b'out')
        self.assertEqual(status, 0)
        self.assertEqual(c.lookup(link, b'secret')[0], 20)  # not a directory
        # A handle for a file outside, built the way the kernel makes them.
        (SHARE/'in').write_text('x')
        good = c.lookup(root, b'in')[1]
        ino = Path('/data/private/secret').stat().st_ino
        forged = good[:4]+struct.pack('<I', ino)+good[8:]
        for h in (forged, good[:-1]+bytes([good[-1] ^ 1]), good[:-12]+bytes(12), b'', b'x'*64):
            code, r = c.call(1, c.opaque(h))
            self.assertEqual((code, struct.unpack_from('>I', r)[0]), (0, 10001), h)
        code, r = c.call(1, c.opaque(good))
        self.assertEqual(struct.unpack_from('>I', r)[0], 0)

    def test_12_odd_callers(self):
        c = Rpc()
        root = c.root()
        self.assertEqual(c.call(0)[0], 0)
        self.assertEqual(c.call(0, prog=100000)[0], 1)
        self.assertEqual(c.call(0, vers=4)[0], 2)
        self.assertEqual(c.call(99)[0], 3)
        self.assertEqual(c.call(3, b'\0\0\0\x08abc')[0], 4)
        self.assertEqual(c.call(7, c.opaque(root)+struct.pack('>QIII', 0, 4, 0, 0xffffffff))[0], 4)
        # The same REMOVE after a lost answer must not report an error.
        (SHARE/'gone').touch()
        args = c.opaque(root)+c.opaque(b'gone')
        first = c.call(12, args, xid=77)
        self.assertEqual(struct.unpack_from('>I', first[1])[0], 0)
        self.assertEqual(Rpc().call(12, args, xid=77), first)
        self.assertEqual(struct.unpack_from('>I', c.call(12, args)[1])[0], 2)
        for junk in (os.urandom(200), b'', struct.pack('>I', 0xffffffff), bytes(4096)):
            s = socket.socket(socket.AF_UNIX)
            s.connect('/tmp/yudi-share/nfs')
            s.sendall(junk)
            s.close()
        self.assertEqual(Rpc().root(), root)
        self.assertIsNone(self.server.poll())

    def test_13_ends_with_macos(self):
        sh(f'umount {MAC}')
        os.rmdir('/sys/module/xnu')
        self.server.wait(10)
        self.net.wait(10)
        self.assertIn('end=normal', (TOOLS/'sessions.log').read_text())
        sh('umount /data')  # nothing keeps Android's storage busy


if __name__ == '__main__':
    unittest.main(argv=['x', '-v', *(f'Share.{n}' for a in sys.argv[2:] for n in a.split(',') if n)])
