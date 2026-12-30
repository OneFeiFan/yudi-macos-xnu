# SPDX-License-Identifier: MIT
"""Runs inside the VM, where /sys, /data and the vendor partition can be laid
out as on the tablet. inside.py BUILD [test names]
"""
import os
from pathlib import Path
import shutil
import struct
import subprocess as sp
import sys
import time
import unittest
import uuid
from zlib import crc32

BUILD = Path(sys.argv[1])
T, Y, B = Path('/tmp/yudi-tools'), Path('/data/adb/yudi-tools'), Path('/data/adb/yudi-macos')
CPU, GPU = Path('/sys/devices/system/cpu'), Path('/sys/class/kgsl/kgsl-3d0')
DEVICE = (BUILD/'device').exists()
GIB = 1 << 30


def write(path, text, mode=0o600):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    path.chmod(mode)


def val(path):
    return Path(path).read_text().strip()


def sha(path):
    return sp.check_output(['sha256sum', path], text=True).split()[0]


def world():
    sp.run(['sh', '-ec', '''mkdir -p /system/bin /data /dev/block/mapper; mount -t tmpfs t /system; mkdir /system/bin
        ln -s "$(command -v mksh)" /system/bin/sh
        mount -t ext4 /dev/vdb /data; mkdir -p /data/adb; umount /sys; mount -t tmpfs t /sys; mkdir -p /sys/module
        ln -s /dev/vda /dev/block/mapper/vendor_a'''], check=True)
    props = {'ro.product.device': 'yudi', 'init.svc.recovery': 'running', 'ro.boot.slot_suffix': '_a',
             'twrp.user.0.decrypt': '1', 'persist.vendor.console.silent.config': '0'}
    write('/system/bin/getprop', '#!/bin/sh\ncase "$1" in '+' '.join(f'{k}) echo {v} ;;' for k, v in props.items())+' esac\n', 0o755)
    write('/system/bin/setprop', '#!/bin/sh\necho "$@" >> /tmp/props\n', 0o755)
    write('/system/bin/dmesg', '#!/bin/sh\necho "[1.0] YudiWifi: join refused rc=1 ssid=\\"Home\\" 02:00:00:aa:bb:cc"\n', 0o755)
    write('/system/bin/fsync', '#!/bin/sh\nexec sync "$@"\n', 0o755)
    os.environ['PATH'] = '/system/bin:'+os.environ['PATH']
    shutil.copytree(BUILD/'yudi-tools', Y)
    if DEVICE:
        for f in ('yudi-select.sh', 'yudi-launch.sh'):
            shutil.copy(BUILD/'device'/f, '/system/bin')


def guid(text):
    return uuid.UUID(text).bytes_le


def disk(path):
    """The reviewed three-partition layout, small and sparse."""
    size = 12*GIB
    n = size//512
    parts = (('69646961-6700-11AA-AA11-00306543ECAC', 40, 1024039), ('7C3457EF-0000-11AA-AA11-00306543ECAC', 1024040, 25034751),
             ('52637672-7900-11AA-AA11-00306543ECAC', 25034752, n-40))
    table = bytearray(128*128)
    with open(path, 'wb') as f:
        f.truncate(size)
        for i, (kind, first, last) in enumerate(parts):
            table[i*128:i*128+48] = guid(kind)+bytes([i+1])*16+struct.pack('<QQ', first, last)
            f.seek(first*512+32)
            f.write(b'NXSB'+struct.pack('<IQ', 4096, (last-first+1)//8))
        f.seek(parts[2][1]*512+4096)
        f.write(b'recovery'*4096)

        def header(here, other, entries):
            h = bytearray(struct.pack('<8sIIIIQQQQ16sQIII', b'EFI PART', 0x10000, 92, 0, 0, here, other, 34, n-34, bytes([9])*16, entries, 128, 128, crc32(table)))
            h[16:20] = struct.pack('<I', crc32(h))
            return bytes(h)
        mbr = bytearray(512)
        mbr[450], mbr[510], mbr[511] = 0xee, 0x55, 0xaa
        mbr[454:462] = struct.pack('<II', 1, n-1)
        f.seek(0)
        f.write(mbr+header(1, n-1, 2).ljust(512, b'\0')+table)
        f.seek((n-33)*512)
        f.write(table+header(n-1, 1, n-33))
    os.chmod(path, 0o600)


def release():
    """A minimal kit with the launcher's real identity check and memory guard."""
    image = Path('/data/disk/work.img')
    image.parent.mkdir(exist_ok=True)
    (Path(str(image)+'.yudi')).mkdir(mode=0o700, exist_ok=True)
    disk(image)
    st = image.stat()
    new = B/'releases/new'
    new.mkdir(parents=True, mode=0o700)
    for p in (B, B/'releases', new):
        p.chmod(0o700)
    files = {'WORK-DISK': str(image)+'\n', 'GRAPHICS': 'native\n', 'MACOS-BUILD': '26B123\n', 'guest/yudi-payload.img': 'p', 'firmware/trustcache.bin': 't',
             'firmware/kc.bin': 'kc'*9000,
             'boot-probe.sh': (BUILD/'boot-probe.in').read_text().replace('@DISK_ID@', f'{st.st_ino} {st.st_size}')}
    for name, text in files.items():
        write(new/name, text)
    for d in ('guest', 'firmware'):
        (new/d).chmod(0o700)
    write(new/'sha256.installed', ''.join(f'{sha(new/n)}  {n}\n' for n in files))
    write(new/'start.sh', f'''#!/system/bin/sh
set -eu
cd "$(dirname "$0")"
test "$(sha256sum sha256.installed | cut -d ' ' -f1)" = {sha(new/'sha256.installed')}
sha256sum -c sha256.installed >/dev/null
[ "${{2:-}}" != recovery ] || {{ sh ./boot-probe.sh desktop && echo YUDI_RECOVERY_READY=1; }}
echo YUDI_RELEASE_VERIFIED
''', 0o700)
    s = sha(new/'start.sh')
    new.rename(B/f'releases/kit-{s[:16]}')
    write(B/'active.conf', f'revision=kit-{s[:16]}\nlauncher_sha256={s}\n')
    return s


class Tools(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        world()

    def setUp(self):
        for p in (T, B, Path('/data/disk'), CPU, GPU, Path('/sys/module')):
            shutil.rmtree(p, ignore_errors=True)
        for f in ('ram', 'guard', 'perf', 'derived', 'sessions.log', 'session.now', 'report.txt'):
            (Y/f).unlink(missing_ok=True)
        Path('/sys/module').mkdir()

    def sh(self, *args, ok=True):
        r = sp.run(['/system/bin/sh', Y/'yudi.sh', *args], capture_output=True, text=True, timeout=120)
        if ok is not None:
            self.assertEqual(r.returncode == 0, ok, (args, r.stdout, r.stderr))
        return r.stdout+r.stderr

    def nodes(self):
        write('/sys/devices/soc0/chip_family', '0x82\n')
        write('/sys/devices/soc0/revision', '1.0\n')
        for n, clocks in ((0, '300000 556800 806400 1113600 1804800'), (4, '633600 1209600 2745600'), (7, '787200 1190400 1401600 3187200')):
            p = CPU/f'cpufreq/policy{n}'
            write(p/'scaling_available_frequencies', clocks+'\n')
            write(p/'scaling_min_freq', clocks.split()[0]+'\n')
            write(p/'scaling_max_freq', clocks.split()[-1]+'\n')
            write(p/'scaling_governor', 'schedutil\n')
            write(p/'scaling_available_governors', 'walt performance schedutil\n')
            for f in ('down_rate_limit_us', 'up_rate_limit_us', 'hispeed_freq', 'pl', 'rtg_boost_freq'):
                write(p/'walt'/f, '-\n')
            for f in ('enable', 'min_cpus', 'busy_up_thres'):
                write(CPU/f'cpu{n}/core_ctl'/f, '1\n')
        for d in ('DDR/soc:qcom,bwmon-ddr', 'LLCC/soc:qcom,bwmon-llcc'):
            for f in ('mbps_zones', 'sample_ms', 'io_percent', 'max_freq'):
                write(CPU/'bus_dcvs'/d/f, '0\n')
        for d in ('DDR', 'LLCC', 'L3'):
            write(CPU/'bus_dcvs'/d/'hw_min_freq', '547000\n')
            write(CPU/'bus_dcvs'/d/'boost_freq', '0\n')
        write(GPU/'freq_table_mhz', '900 800 675 550 492 421 350 220 \n')
        write(GPU/'min_pwrlevel', '7\n')
        write(GPU/'idle_timer', '64\n')

    def test_1_speed_with_the_vendor_script(self):
        self.nodes()
        self.assertIn('厂商参数', self.sh('perf', 'fast'))
        policy = lambda f: [val(CPU/f'cpufreq/policy{n}'/f) for n in (0, 4, 7)]
        self.assertEqual(policy('scaling_governor'), ['walt']*3)
        self.assertEqual(policy('scaling_min_freq'), ['1113600', '1209600', '1401600'])
        # From the script itself: memory bus and governor tuning.
        self.assertEqual(policy('walt/up_rate_limit_us'), ['0']*3)
        self.assertEqual(val(CPU/'bus_dcvs/DDR/soc:qcom,bwmon-ddr/sample_ms'), '4')
        self.assertEqual(val(CPU/'bus_dcvs/DDR/boost_freq'), '547000')
        # Against the script: no core may be parked under a pinned vCPU.
        self.assertEqual([val(CPU/f'cpu{n}/core_ctl/enable') for n in (0, 4, 7)], ['0']*3)
        self.assertEqual((val(GPU/'min_pwrlevel'), val(GPU/'idle_timer')), ('5', '80'))
        self.assertNotIn('/tmp/yudi-tools', Path('/proc/mounts').read_text())
        self.assertEqual(Path('/proc/swaps').read_text().count('\n'), 1, 'the launcher refuses swap')
        self.assertEqual([p.name for p in T.glob('vendor.*')], [])
        self.sh('perf', 'balanced')
        self.assertEqual((val(GPU/'min_pwrlevel'), policy('scaling_min_freq')), ('7', ['300000', '633600', '787200']))
        self.sh('perf', 'fast')
        self.sh('perf', 'stock')
        self.assertEqual((val(GPU/'min_pwrlevel'), val(GPU/'idle_timer'), policy('scaling_governor'), policy('scaling_min_freq')),
                         ('7', '64', ['schedutil']*3, ['300000', '633600', '787200']))
        self.sh('perf', 'warp', ok=False)

    def test_2_speed_without_a_vendor_partition(self):
        self.nodes()
        Path('/dev/block/mapper/vendor_a').rename('/dev/block/mapper/gone')
        try:
            self.assertIn('内置参数', self.sh('perf', 'fast'))
        finally:
            Path('/dev/block/mapper/gone').rename('/dev/block/mapper/vendor_a')
        self.assertEqual(val(CPU/'cpufreq/policy4/scaling_governor'), 'walt')

    def test_3_prep_and_session(self):
        self.nodes()
        sp.run(['sh', '-c', 'cat $(find /usr/bin -type f | head -400) > /dev/null'], check=True)
        out = self.sh('prep')
        a, b = map(int, __import__('re').search(r'空闲 (\d+) MB → (\d+) MB', out).groups())
        self.assertGreater(b, a)
        write('/sys/module/xnu/parameters/ram_mb', '6656\n')
        time.sleep(5)
        self.assertIn('end=running', val(Y/'session.now'))
        for c in (['prep'], ['mem'], ['ram', 'auto'], ['disk', 'plan']):
            self.assertIn('macOS 正在运行', self.sh(*c, ok=False))
        self.sh('status')
        shutil.rmtree('/sys/module/xnu')
        time.sleep(5)
        self.assertRegex(val(Y/'sessions.log'), r'policy=default guest_mib=6656 keep_mib=3072 spare_mib=\d+ .* end=normal$')
        # A user who turned tuning off stays without it.
        self.sh('perf', 'stock')
        self.assertIn('已还原', self.sh('prep'))
        self.assertEqual(val(CPU/'cpufreq/policy0/scaling_governor'), 'schedutil')

    def test_3b_share_switch(self):
        self.assertIn('开启', self.sh('share'))
        self.assertIn('关闭', self.sh('share', 'off'))
        self.assertTrue((Y/'share.off').exists())
        self.assertIn('开启', self.sh('share', 'on'))
        self.assertFalse((Y/'share.off').exists())
        self.sh('share', 'maybe', ok=False)

    def test_4_report(self):
        self.nodes()
        self.assertIn('adb pull', self.sh('report'))
        text = val(Y/'report.txt')
        self.assertIn('YudiWifi: join refused', text)
        self.assertIn('policy0 governor=schedutil', text)
        for secret in ('Home', 'aa:bb'):
            self.assertNotIn(secret, text)

    @unittest.skipUnless(DEVICE, 'needs YUDI_DEVICE_TREE')
    def test_5_automatic_memory(self):
        first = release()
        active = lambda: val(B/'active.conf').split('launcher_sha256=')[1]

        def target():
            out = sp.check_output(['sh', B/f'releases/kit-{active()[:16]}/start.sh', '--check', 'recovery'], text=True)
            return int(out.split('target_mb=')[1].split()[0])
        self.assertIn('没有开启自动', self.sh('ram'))
        plain = target()
        self.assertIn('下次给平板留 3072 MB', self.sh('ram', 'auto'))
        auto = active()
        self.assertNotEqual(auto, first)
        self.assertEqual(target(), plain, 'nothing learned, nothing changed')
        # Two uses with plenty left, as watch writes them. The release stays.
        for keep, after in ((3072, 2560), (2560, 2048)):
            with open(Y/'sessions.log', 'a') as f:
                f.write(f'x minutes=60 policy=auto guest_mib=6000 keep_mib={keep} spare_mib={keep-500} max_gpu_mib=900 end=normal\n')
            self.sh('ram', 'auto')
            self.assertEqual(val(Y/'guard'), str(after))
        self.assertEqual((active(), target()), (auto, plain+1024))
        # A use that died with nothing left. prep settles it before the start.
        (Y/'session.now').write_text('x minutes=20 policy=auto guest_mib=7000 keep_mib=2048 spare_mib=200 max_gpu_mib=2000 end=running\n')
        self.sh('prep')
        self.assertEqual(target(), plain-256)  # 3384, more than the kit's own 3072
        self.assertIn('end=lost', val(Y/'sessions.log'))
        # Back to the untouched original.
        self.sh('ram', 'default')
        self.assertEqual(active(), first)
        self.assertEqual(sorted(p.name for p in (B/'releases').iterdir()), [f'kit-{first[:16]}'], 'copies left behind')
        self.assertEqual(list(B.glob('selection-*')), [])
        self.sh('ram', 'everything', ok=False)

    @unittest.skipUnless(DEVICE, 'needs YUDI_DEVICE_TREE')
    def test_6_larger_disk(self):
        first = release()
        image = Path('/data/disk/work.img')
        with open(image, 'rb') as f:
            head = f.read(17408)
        self.assertIn('12.0 GB', self.sh('disk', 'plan'))
        # Android keeps at least 20 GB of its storage.
        self.assertIn('至少留 20 GB', self.sh('disk', 'grow', '80', ok=False))
        self.assertEqual(image.stat().st_size, 12*GIB)
        self.assertIn('diskutil apfs resizeContainer', self.sh('disk', 'grow', '16'))
        self.assertEqual(image.stat().st_size, 28*GIB)
        self.sh('ram', 'auto')  # still a valid launcher
        self.sh('disk', 'grow', '16', ok=False)  # the first gap is unused
        self.sh('disk', 'rollback')
        self.assertEqual(image.stat().st_size, 12*GIB)
        with open(image, 'rb') as f:
            self.assertEqual(f.read(17408), head)
        self.sh('ram', 'default')
        self.assertEqual(sp.run(['sh', B/f'releases/kit-{first[:16]}/start.sh', '--check', 'recovery']).returncode, 0)
        # The selector refuses: everything goes back.
        Path('/sys/module/yudi_dma16').mkdir()
        before = val(B/'active.conf')
        self.assertIn('已恢复原来的大小', self.sh('disk', 'grow', '16', ok=False))
        Path('/sys/module/yudi_dma16').rmdir()
        self.assertEqual((image.stat().st_size, val(B/'active.conf')), (12*GIB, before))


if __name__ == '__main__':
    unittest.main(argv=['x', '-v', *(f'Tools.{n}' for a in sys.argv[2:] for n in a.split(',') if n)])
