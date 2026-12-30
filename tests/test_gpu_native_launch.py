#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT/'tools/gpu-native/launch'
PKG = runpy.run_path(str(DIR/'package.py'))
HOST = 'yudi-gpu: chip 07030002, 192 GiB at 0x1000000000, tile memory'
BRIDGE = 'source=shared snapshot=0 gpu_blits=2 sync_fd_sent=2 host_uploads=0 presented=12'
FRAMES = '100,11,shared,1,0\n101,12,shared,1,0\n'


class NativeLaunch(unittest.TestCase):
    def evidence(self, host=HOST, bridge=BRIDGE, frames=FRAMES, live='true'):
        with tempfile.TemporaryDirectory() as tmp:
            for name, data in [('boot-id','boot'), ('launcher.status','event=launcher_ready'),
                               ('host.log',host), ('frames.csv',frames), ('bridge.log',bridge)]:
                (Path(tmp)/('test.'+name)).write_text(data+'\n')
            return subprocess.run(['sh','-eu','-c', '''
. "$1"
base=test
boot=boot
tag=session
live_cmd=$2
live() { "$live_cmd"; }
sleep() { :; }
seq() { echo 1; }
verify_frames
''','test',DIR/'yudi-frames.sh',live], capture_output=True, text=True, cwd=tmp)

    def test_completed(self):
        ok = self.evidence()
        self.assertEqual(ok.returncode,0,ok.stderr)
        self.assertIn('serial=12 boottime_ns=101',ok.stdout)

    def test_refuse(self):
        for changes in [dict(host='M2V multi-session endpoint ready'),dict(host=HOST.replace('0703','0704')),
                        dict(live='false'),dict(bridge=BRIDGE.replace('sent=2','sent=1')),
                        dict(bridge=BRIDGE.replace('uploads=0','uploads=1')),
                        dict(frames=FRAMES.splitlines()[-1]),dict(frames=FRAMES.replace('101','99')),
                        dict(frames=FRAMES.replace('shared','cpu'))]:
            with self.subTest(**changes):
                result=self.evidence(**changes)
                self.assertNotEqual(result.returncode,0)
                self.assertNotIn('YUDI_SHARED_FRAME',result.stdout)

    def test_binding(self):
        old = {s:c*64 for s,c in zip(('modules/xnu.ko','firmware/kc.bin','firmware/trustcache.bin'),'abc')}
        new = {s:c*64 for s,c in zip(old,'def')}
        probe = ' '.join(old.values())+' '+('a'*16)+' rec_wifi_native=1'
        result = PKG['bind'](probe,old,new)
        self.assertTrue(all(pin in result for pin in new.values()))
        with self.assertRaises(ValueError):
            PKG['bind'](probe+' '+old['firmware/kc.bin'],old,new)

    def test_guest_gpu_gate(self):
        s=(DIR/'start-main.sh').read_text()
        gate=s[s.index('guest_gpu_state() {'):s.index('stage=guest_gpu')]
        tag='YUDI_STARTUP_CAPTURE_READY zero-diag-recovery-test-42'
        success='fki: darwin console: YudiGpu: Adreno 07030002, 3754 MiB for programs'
        failure='fki: darwin console: YudiGpu: the first job did not end, 0xe00002d6'
        old=f'[ 99.40] {tag}\n[ 99.50] {success}\n'
        marker=f'[ 100.001] {tag}\n'
        rows=[
            ('','pending'), (marker,'pending'),
            (marker+f'[ 100.002] {success}', 'ready'),
            (marker+f'[ 99.90] {success}', 'pending'),
            (marker.rstrip()+'0\n'+f'[ 101.00] {success}', 'pending'),
            (marker+f'[ 100.010] echoed {success}', 'pending'),
            (marker+f'[ 100.011] {success.replace("07030002","07040002")}', 'failed'),
            (marker+f'[ 100.012] {failure}\n[ 101.001] {success}', 'failed'),
            (marker+f'[ 100.020] xnu: guest halted, run ended\n[ 100.030] {success}', 'ended')]
        with tempfile.TemporaryDirectory() as tmp:
            for log,expected in rows:
                with self.subTest(log=log):
                    (Path(tmp)/'test.kernel.log').write_text(old+log+'\n')
                    result=subprocess.run(['sh','-eu','-c',gate+'\nbase=test; marker=$1; marker_pos=$2; guest_gpu_state',
                        'test',tag,str(len(old)+1)],cwd=tmp,capture_output=True,text=True,check=True)
                    self.assertEqual(result.stdout.strip(),expected,result.stderr)

    def test_lifecycle(self):
        s=(DIR/'start-main.sh').read_text()
        checkpoints=['event=capture_ready','insmod "$modules_dir/yudi_gpu.ko"','launch host',
                     'event=gpu_waiting_guest','launch insmod','event=gpu_channel_open',
                     'event=guest_gpu_ready','launch bridge']
        positions=[s.index(k) for k in checkpoints]
        self.assertEqual(positions,sorted(positions))
        self.assertNotIn('xm2v',s)
        ctl=(DIR/'yudi-recovery.sh').read_text()
        self.assertLess(ctl.index('while [ "$halted" = 0 ] && guest_alive'),ctl.index('rmmod "$module"'))
        for name in ('yudi-frames.sh','yudi-stop.sh'):
            self.assertIn('bs=16384 count=1 2>/dev/null | tr',(DIR/name).read_text())
        self.assertNotIn('rmmod',(DIR/'yudi-stop.sh').read_text())


if __name__=='__main__':
    unittest.main()
