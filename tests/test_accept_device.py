# SPDX-License-Identifier: MIT
"""The tablet's log checker on made-up sessions, good and bad."""
from pathlib import Path
import shutil
import subprocess as sp
import tempfile
import unittest

TOOL = Path(__file__).resolve().parents[1]/'tools/accept/device.sh'
SHELLS = [s for s in ('dash', 'mksh') if shutil.which(s)]
NATIVE = '''YUDI_NATIVE_READY width=2880
YUDI_PANEL_KMS_ACTIVE crtc=156 left=78
YUDI_PANEL_FLIP serial=3680 slot=1 flips=3680
YUDI_PANEL_SLEEP serial=3680
YUDI_PANEL_WAKE serial=3681
YUDI_PANEL_FLIP serial=3700 slot=1 flips=3700
'''
KERNEL = '''[   90.1] fki: darwin console: XnuInput: battery 57 %
[  120.5] fki: darwin console: YudiWifi: join request rc=0 lower=1 upper=0 key=none cipher=0 candidates=1
[  130.5] fki: darwin console: YudiWifi: join request rc=0 lower=1 upper=8 key=present cipher=6 candidates=1
[  502.6] fki: xnu] linux64: system sleep
[  527.5] fki: xnu] linux64: system wake
'''
AMP = '[   60.1] xnu: YUDI_AMP E=0-3 P=4-7\n'+''.join(f'[   60.2] fki: xnu] [processor_init] processor {i} belongs to processor set {i//4} of type {i//4}\n' for i in range(8))
GOOD = {'native': NATIVE, 'kernel': KERNEL, 'power': 'YUDI_POWER percent=57 online=0 charging=0\n',
        'bt': '蓝牙：已启动。已配对的键盘和笔会自动连接\n', 'solo': 'YUDI_SOLO_READY before_kb=708636 after_kb=1013984\n'}


class Device(unittest.TestCase):
    def check(self, shell, frames=None, radio='YUDI_BT_LINK wakes=10 calls=32 silent=0 broken=0 first=\n', **change):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            logs = root/'data/work.img.yudi/visible-ab'
            logs.mkdir(parents=True)
            (root/'tmp/yudi-bt').mkdir(parents=True)
            (root/'tmp/yudi-bt/radio.log').write_text(radio)
            if frames is not None:
                (logs/'zero-diag-recovery-x.frames.csv').write_text(frames)
            for name, text in dict(GOOD, **change).items():
                if text is not None:
                    (logs/f'zero-diag-recovery-x.{name}.log').write_text(text)
            r = sp.run([shell, TOOL, '/data/work.img'], env={'PATH': '/usr/bin:/bin', 'YUDI_ACCEPT_ROOT': d}, capture_output=True, text=True)
            self.assertEqual(r.stderr, '')
            return {x.split()[0]: x.split()[1] for x in r.stdout.splitlines() if x.startswith('D')}, r

    def each(self, wanted, code=0, **change):
        for shell in SHELLS:
            with self.subTest(shell=shell, wanted=wanted):
                got, r = self.check(shell, **change)
                self.assertEqual({k: got.get(k) for k in wanted}, wanted, r.stdout)
                self.assertEqual(r.returncode, code, r.stdout)

    def test_good(self):
        self.each(dict(D1='PASS', D2='NONE', D3='PASS', D4='PASS', D5='NONE', D6='LOOK', D7='PASS', D7a='PASS', D8='PASS', D9='PASS', D10='PASS', D0=None, D3a=None))

    def test_display(self):
        self.each(dict(D2='PASS'), native=NATIVE.replace('YUDI_PANEL_WAKE', 'YUDI_PANEL_SLOW serial=3681 producer=9 parked=1\nYUDI_PANEL_WAKE'))
        self.each(dict(D2='LOOK'), native=NATIVE+'YUDI_PANEL_SLOW serial=3701 producer=9 parked=0\n')
        self.each(dict(D1='FAIL'), 1, native=NATIVE+'YUDI_PANEL_KMS_ERROR stage=flip-timeout serial=3701\n')
        self.each(dict(D1='FAIL'), 1, native='YUDI_NATIVE_READY\n')

    def test_display_exit(self):
        self.each(dict(D1='PASS'), native=NATIVE+'YUDI_NATIVE_EXIT status=0\n')
        self.each(dict(D1='FAIL'), 1, native=NATIVE+'YUDI_NATIVE_EXIT status=1\n')
        self.each(dict(D1='FAIL'), 1, native=NATIVE+'YUDI_PANEL_NEXT: Bad message\n')
        self.each(dict(D1='FAIL'), 1, native=NATIVE+'YUDI_PANEL_NEXT: Connection timed out\n')
        self.each(dict(D1='PASS', D2='LOOK'), native=NATIVE+'YUDI_PANEL_SLOW serial=3701 producer=9 parked=0\n')

    def test_sleep(self):
        self.each(dict(D3='LOOK', D3a='LOOK'), kernel=KERNEL+'[ 600.0] PM notification timeout (pid 795, AMPLibraryAgent)\n[ 601.0] linux64: system sleep\n')

    def test_power(self):
        low = GOOD['power']+'YUDI_POWER_LOW percent=3\nYUDI_POWER_STOP percent=3\n'
        self.each(dict(D5='PASS'), power=low, kernel=KERNEL+'[ 900.0] xnu: guest halted, run ended\n')
        self.each(dict(D5='FAIL'), 1, power=low)
        self.each(dict(D4='FAIL'), 1, power='YUDI_POWER_NO_BATTERY\n')

    def test_wifi(self):
        self.each(dict(D6='FAIL'), 1, kernel=KERNEL.replace('rc=0 lower=1 upper=8', 'rc=0xe00002c7 lower=5 upper=8'))
        self.each(dict(D6='NONE'), kernel='\n'.join(x for x in KERNEL.splitlines() if 'join' not in x))
        self.each(dict(D6='NONE'), kernel='\n'.join(x for x in KERNEL.splitlines() if 'upper=8' not in x))

    def test_stalled_after_hash_mismatch(self):
        event = KERNEL + '[ 3574.429087] YUDI_PANEL_HASH serial=15654 sid=6 n=1 action=discard\n'
        stuck = event + '[ 3574.653030] fki: darwin console: YUDI_SCANOUT_RETRY sid=5 outcome=abandoned\n'*48
        old = '3574378180927,15653,panel,0,0,0,5,7579,604379361,58,19,3574377374156,15652\n'
        self.each(dict(D2a='LOOK'), kernel=stuck)
        self.each(dict(D2a='LOOK'), kernel=event, frames=old)
        self.each(dict(D2a='FAIL'), 1, kernel=stuck, frames=old)
        self.each(dict(D2a='PASS'), kernel=stuck.replace('discard', 'review'),
                  frames=old+old.replace(',15653,', ',15654,'))
        self.each(dict(D2a='PASS'), kernel=stuck.replace('15654', '4294967295'),
                  frames=old.replace(',15653,', ',1,'))

    def test_wifi_steps(self):
        self.each(dict(D6a='PASS', D6b=None))
        self.each(dict(D6a='LOOK', D6b='LOOK'), kernel=KERNEL+'[ 540.0] fki: darwin console: YudiWifi: port retired rx_step=1 rc=0xe00002d5 missed=8\n'
                  '[ 550.0] fki: darwin console: YudiWifi: leave rc=0xe00002d5 path=3 ending=1 accepted=0 joining=0 departure=0\n')
        self.each(dict(D6a=None), kernel='\n'.join(x for x in KERNEL.splitlines() if 'join' not in x))

    def test_bluetooth(self):
        self.each(dict(D7='PASS'), bt=GOOD['bt']+'YUDI_BT_LOST radio\nYUDI_BT_RESTARTED left=2\n')
        self.each(dict(D7='FAIL'), 1, bt=GOOD['bt']+'YUDI_BT_LOST radio\nYUDI_BT_RESTART_FAILED left=0\n')
        self.each(dict(D7='FAIL'), 1, bt='用法：sh yudi-bt.sh start | stop\n')
        self.each(dict(D7a='FAIL'), 1, radio='YUDI_BT_LINK wakes=1 calls=3 silent=0 broken=41 first=ff\n')
        self.each(dict(D7a='NONE'), radio='')

    def test_initproc_boot_parameter(self):
        boot = KERNEL + '[   73.605857] fki: darwin console: libignition: 1:   initproc            : 0x1\n'
        self.each(dict(D8='PASS'), kernel=boot)
        self.each(dict(D8='FAIL'), 1, kernel=boot + 'initproc exited unexpectedly\n')

    def test_kernel_and_memory(self):
        self.each(dict(D8='FAIL'), 1, kernel=KERNEL+'[ 700.0] Internal error: Oops: 96000007\n')
        self.each(dict(D10='LOOK'), solo='YUDI_SOLO_READY before_kb=100000 after_kb=300000\n')
        self.each(dict(D0='FAIL', D1=None, D8=None), 1, kernel=None)

    def test_cores(self):
        self.each(dict(D11='NONE'))
        self.each(dict(D11='PASS'), kernel=AMP+KERNEL)
        self.each(dict(D11='FAIL'), 1, kernel=AMP.replace('set 1 of type 1', 'set 0 of type 0')+KERNEL)

    def test_sound(self):
        self.each(dict(D13='NONE', D14='NONE', D15='NONE', D16='NONE'))
        self.each(dict(D15='FAIL'), 1, native=NATIVE+'YUDI_TRACKPAD_NATIVE\n')
        self.each(dict(D15='PASS'), native=NATIVE+'YUDI_TRACKPAD_NATIVE\n', kernel=KERNEL+'[ 91.0] fki: darwin console: XnuInput: trackpad started\n')
        taken = 'YUDI_USB_READY\nYUDI_USB_TAKEN 1-1 1209:5806 speed=480 Stick\n'
        self.each(dict(D16='NONE'), usb='YUDI_USB_READY\n')
        self.each(dict(D16='FAIL'), 1, usb=taken)
        self.each(dict(D16='PASS'), usb=taken, kernel=KERNEL+'[ 91.0] fki: darwin console: XnuUsb: controller started\n')
        power = GOOD['power']
        self.each(dict(D13='PASS'), power=power+'YUDI_TOUCH_WAKE on\nYUDI_KEY_TOUCH wake\n')
        self.each(dict(D13='FAIL'), 1, power=power+'YUDI_TOUCH_WAKE_UNAVAILABLE open /dev/xiaomi-touch\n')
        macos = 'YUDI_BT_READY macos rom=21 board=0\nYUDI_BT_LINK wakes=10 calls=32 silent=0 broken=0 first=\n'
        self.each(dict(D14='FAIL'), 1, radio=macos)
        self.each(dict(D14='PASS'), radio=macos, kernel=KERNEL+'[ 91.0] fki: darwin console: XnuBluetooth: controller ready\n')
        self.each(dict(D12='NONE'))
        self.each(dict(D12='PASS'), kernel=KERNEL+'[ 91.0] fki: darwin console: XnuShm: 65536 bytes shared with the host\n')
        self.each(dict(D12='FAIL'), 1, kernel=KERNEL+'[ 60.0] xnu: optional REC audio unavailable\n')

    def test_no_session(self):
        with tempfile.TemporaryDirectory() as d:
            for args in ([], ['/data/none.img']):
                self.assertEqual(sp.run(['sh', TOOL, *args], env={'PATH': '/usr/bin:/bin', 'YUDI_ACCEPT_ROOT': d}, capture_output=True).returncode, 2)


if __name__ == '__main__':
    unittest.main()
