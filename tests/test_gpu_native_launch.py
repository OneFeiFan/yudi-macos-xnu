#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
from hashlib import sha256
import json
import os
import plistlib
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch
import zlib

ROOT = Path(__file__).resolve().parents[1]
DIR = ROOT/'tools/gpu-native/launch'
PKG = runpy.run_path(str(DIR/'package.py'))
HOST = 'yudi-gpu: chip 07030002, 192 GiB at 0x1000000000, tile memory'
BRIDGE = 'source=shared snapshot=0 gpu_blits=2 sync_fd_sent=2 host_uploads=0 presented=12'
FRAMES = '100,11,shared,1,0\n101,12,shared,1,0\n'


class DesktopInputs(unittest.TestCase):
    def test_wifi_stage_uses_project_scratch_and_measured_pins(self):
        profile = PKG['PROBE']['SHARED']['desktop']()
        pins = profile['files']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            def channel(work):
                self.assertEqual(work.parent, root/'out')
                return profile['scan_abi'], {n: pins['rec-wifi/'+n] for n in ('link.sh', 'lease.sh')}
            for name in pins:
                item = root/'files'/name
                item.parent.mkdir(parents=True, exist_ok=True)
                item.touch()
            with patch.dict(PKG['prepare'].__globals__, ROOT=root), \
                    patch.dict(PKG['KIT']['REC'], channel=channel), \
                    patch.dict(PKG['KIT'], check_files=Mock()) as kit:
                files, raw = PKG['prepare'](root/'files')
                kit['check_files'].assert_called_once_with(files, pins)
            self.assertEqual(json.loads(raw)['components'], pins)
            self.assertEqual(list((root/'out').iterdir()), [])


class FirstBoot(unittest.TestCase):
    def test_guest_power_accepts_exact_halt_only(self):
        script = (DIR/'install-rec-power.sh').read_text()
        plist = script.split("<<'PLIST'\n", 1)[1].split("\nPLIST\n", 1)[0]
        args = plistlib.loads(plist.encode())['ProgramArguments']
        self.assertEqual(args[:2], ['/bin/sh', '-c'])
        cmd = '/bin/sync && /sbin/shutdown -h now'
        self.assertIn(cmd, (DIR/'yudi-stop.sh').read_text())
        self.assertIn("'" + cmd + "')", args[2])
        # Substitute the case label as well as its action before simulating stdin.
        stub = args[2].replace(cmd, 'echo HALT_REQUEST')
        self.assertNotIn('shutdown', stub)
        result = subprocess.run(['sh', '-c', stub], text=True, capture_output=True, check=True,
                                input='echo ignored\necho HALT_REQUEST extra\necho HALT_REQUEST\n',
                                timeout=5)
        self.assertEqual(result.stdout.splitlines(), ['YUDI_REC_POWER_READY', 'HALT_REQUEST'])

    def test_install_checks_match_load_and_default_stays_desktop(self):
        for name, count in [('start.sh.in', 2), ('start-main.sh', 1), ('bridge-runtime.sh', 0)]:
            original = (DIR/name).read_text()
            self.assertEqual(PKG['launcher_script'](name), original)
            single = PKG['launcher_script'](name, True)
            self.assertEqual(single.count('boot-probe.sh" install'), count)
            self.assertNotIn('boot-probe.sh" desktop', single)
            self.assertEqual(single.replace('boot-probe.sh" install', 'boot-probe.sh" desktop'), original)


class AppleStock(unittest.TestCase):
    def test_exact_range_and_local_reuse(self):
        stock = PKG['APPLE']
        raw = b'fixture' * 50
        compressed = zlib.compress(raw)[2:-4]
        response = Mock(status=206, headers={'Content-Range': f'bytes 2-{len(compressed)+1}/500'})
        response.geturl.return_value = stock['URL']
        response.read.return_value = compressed
        response.__enter__ = Mock(return_value=response)
        response.__exit__ = Mock(return_value=False)
        # A small, synthetic component exercises the same two digest checks.
        with patch.dict(stock['download'].__globals__, FIRST=2, LENGTH=len(compressed), TOTAL=500,
                        MEMBER_SIZE=len(raw), MEMBER_DIGEST=stock['sha384'](raw).hexdigest(),
                        BASE_DIGEST=stock['sha256'](raw[25:]).hexdigest(), urlopen=Mock(return_value=response)):
            with tempfile.TemporaryDirectory() as tmp:
                target = Path(tmp)/'original'
                stock['obtain'](target)
                self.assertEqual(stock['read'](target), raw[25:])
                stock['obtain'](target)
                target.write_bytes(b'x'+raw[1:])
                with self.assertRaisesRegex(ValueError, 'original Apple'):
                    stock['obtain'](target)
                self.assertEqual(target.read_bytes(), b'x'+raw[1:])
                response.read.assert_called_once_with(len(compressed)+1)

    def test_refuse_full_image_and_wrong_range(self):
        stock = PKG['APPLE']
        for status in (200, 206):
            response = Mock(status=status, headers={'Content-Range': 'bytes 0-1/2'})
            response.geturl.return_value = stock['URL']
            response.__enter__ = Mock(return_value=response)
            response.__exit__ = Mock(return_value=False)
            with patch.dict(stock['download'].__globals__, urlopen=Mock(return_value=response)):
                with self.assertRaisesRegex(ValueError, 'Refusing'):
                    stock['download']()
                response.read.assert_not_called()

    def test_no_rec_archive_fallback(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            shared = root/'shared'
            shared.mkdir()
            disk = '/data/local/tmp/new-test/work.img'
            with self.assertRaisesRegex(ValueError, 'missing REC inputs'):
                PKG['PROBE']['copy_shared'](shared, root, disk)
            (shared/'boot-probe.sh').write_text('stale probe')
            with self.assertRaisesRegex(ValueError, 'unexpected shared file'):
                PKG['PROBE']['copy_shared'](shared, root, disk)
            self.assertFalse((root/'boot-probe.sh').exists())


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

    def test_first_install(self):
        render = runpy.run_path(str(DIR/'first-install.py'))['render']
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            archive, payload = root/'metal.tgz', root/'payload'
            archive.write_bytes(b'x'*4100)
            payload.write_bytes(archive.read_bytes()+bytes(4092))
            lock = json.loads((DIR/'metal-lock.json').read_bytes())
            lock['archive'] = sha256(archive.read_bytes()).hexdigest()
            (root/'metal-lock.json').write_text(json.dumps(lock))
            (root/'install-metal.sh').write_bytes((DIR/'install-metal.sh').read_bytes())
            with patch.dict(render.__globals__, HERE=root):
                job = render(archive, payload)
                self.assertIn('if=/dev/rmd0 of=blocks bs=4096 count=2', job)
                self.assertIn('if=blocks of=metal.tgz bs=4100 count=1', job)
                self.assertIn('/usr/bin/codesign --verify --deep --strict', job)
                self.assertIn(' absent <<', job)
                self.assertNotIn('/bin/ps -axo', job)
                prev = '1' * 64
                upgrade = render(archive, payload, prev)
                self.assertIn(f' {prev} <<', upgrade)
                self.assertIn('/bin/ps -axo', upgrade)
                self.assertIn('WindowServer', upgrade)
                self.assertIn('kern.bootargs', upgrade)
                self.assertIn('previous/TurnipMetal.bundle', upgrade)
                subprocess.run(['sh', '-n'], input=upgrade, text=True, check=True)
                for invalid in ('', 'x' * 64, lock['build']['files']['Contents/MacOS/TurnipMetal']):
                    with self.assertRaisesRegex(ValueError, 'previous driver'):
                        render(archive, payload, invalid)
                self.assertNotIn('of=/dev/', job)
                subprocess.run(['sh','-n'], input=job, text=True, check=True)
                payload.write_bytes(archive.read_bytes())
                with self.assertRaisesRegex(ValueError, 'payload'):
                    render(archive, payload)
                archive.write_bytes(b'changed')
                with self.assertRaisesRegex(ValueError, 'archive'):
                    render(archive, payload)

    def test_binding(self):
        probe = PKG['PROBE']
        disk = '/data/local/tmp/new-test/work.img'
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'WORK-DISK').write_bytes(probe['SHARED']['disk_line'](disk))
            for target, inode in [(disk, 0), (disk, True), (disk.replace('new-', 'old-'), 42)]:
                with self.assertRaisesRegex(ValueError, 'work disk identity mismatch'):
                    probe['render'](root, {}, None, target, inode)
            with self.assertRaisesRegex(ValueError, 'explicit yudi work disk'):
                probe['SHARED']['disk_line']('/data/local/tmp/../work.img')
        for text in ('', '@KC_SHA@ @KC_SHA@'):
            with self.assertRaisesRegex(ValueError, 'one probe field'):
                probe['change'](text, '@KC_SHA@', 'a'*64)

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

    def test_wifi_armed_before_firmware_switch(self):
        text = PKG['launcher_script']('start-main.sh')
        start = text.index('record event=native_consumer_ready')
        end = text.index('stage=trace', start)
        self.assertLess(end, text.index('launch insmod'))
        block = text[start:end].split('# The keyboard cover', 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root/'rec-wifi').mkdir()
            (root/'rec-wifi/auto.sh').write_text(
                'test "$YUDI_REC_SCAN" = 1 && test "$#" = 0 || exit 3\n'
                'test ! -e /proc/$$/fd/9 || exit 4\nexit "$RESULT"\n')
            cmd = ('here=$1; base=$1/run; recovery=1; export RESULT=$2; exec 9>"$base.lock"\n'
                   'record() { echo "$1"; }\n' + block + 'echo continuing')
            def replay(rc):
                return subprocess.run(['sh', '-eu', '-c', cmd, 'test', tmp, str(rc)],
                                      capture_output=True, text=True, check=True).stdout.splitlines()
            self.assertEqual(replay(0), ['event=native_consumer_ready', 'continuing'])
            (root/'WIFI-ONCE').write_text('paired')
            self.assertEqual(replay(0)[-2:], ['event=wifi_armed', 'continuing'])
            self.assertEqual(replay(7)[-2:], ['event=wifi_unavailable status=7', 'continuing'])

    def test_keyboard_cycle_is_one_shot_and_bound_to_selection(self):
        # Replay the two controller branches in a temporary REC tree.
        # Retain the actual permission, digest and one-shot checks.
        ctl = (DIR/'yudi-recovery.sh').read_text()
        select = ctl[ctl.index('cycle=/tmp/yudi-cover-cycle'):ctl.index('release=$r/releases/$rev')]
        dispatch = ctl[ctl.index('if [ "$keyboard_cycle" = 1 ]'):ctl.index('step=prepare')]
        digest = 'a' * 64
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp).resolve()
            cycle = root/'cycle'
            cycle.mkdir(mode=0o700)
            request = cycle/'request'
            (root/'yudi-keyboard.sh').write_text('test "$1" = cycle || exit 1\necho PROBE\n')
            script = ('set -eu\nerror() { echo "$1"; exit 1; }\n'
                      'publish() { echo "$1"; }\naction=$1; sha=$2; native_bin=$PWD\n'
                      + select.replace('/tmp/yudi-cover-cycle', '"$PWD/cycle"')
                      + dispatch.replace('0:0:', f'{os.getuid()}:{os.getgid()}:')
                      + '\necho DESKTOP\n')

            def invoke(action, rc=0):
                result = subprocess.run(['sh', '-c', script, 'test', action, digest],
                                        cwd=root, text=True, capture_output=True)
                self.assertEqual(result.returncode, rc, result.stderr)
                return result.stdout.splitlines()

            request.write_text('b' * 64 + '\n')
            request.chmod(0o600)
            self.assertEqual(invoke('run', 1), ['keyboard-request'])
            request.write_text(digest + '\n')
            self.assertEqual(invoke('check'), ['YUDI_RECOVERY_CHECKED'])
            self.assertTrue(request.exists())
            log = cycle/'log'
            log.write_text('prior')
            self.assertEqual(invoke('run', 1), ['keyboard-log'])
            self.assertEqual(log.read_text(), 'prior')
            log.unlink()
            self.assertEqual(invoke('run'), [])
            self.assertEqual(log.read_text(), 'PROBE\n')
            self.assertFalse(request.exists())
            self.assertEqual(invoke('run'), ['running', 'DESKTOP'])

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
