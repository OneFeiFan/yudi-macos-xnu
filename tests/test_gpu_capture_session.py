"""Exercise the Android collector with synthetic session logs and tracefs files."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


CAPTURE = (Path(__file__).resolve().parents[1] /
           'source/yudi-integration/diagnostics/capture-gpu-first-fault.sh')
REQUIRED = ('kgsl_issueibcmds adreno_cmdbatch_submitted adreno_cmdbatch_retired '
            'adreno_cmdbatch_fault adreno_gpu_fault kgsl_mmu_pagefault '
            'adreno_preempt_trigger adreno_preempt_done').split()


class CaptureSession(unittest.TestCase):
    def collect(self, steps, *, kernel='', host='', custom=True, active=False, trace_kb=None,
                during_poll=''):
        # Drive the real state machine. Replace external Android resources and
        # wall-clock sleeps only in a disposable copy, never in the collector.
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        trace = root / 'yudi-first-fault-run'
        (trace / 'options').mkdir(parents=True)
        (trace / 'trace').touch()
        for event in REQUIRED:
            path = trace / 'events/kgsl' / event
            path.mkdir(parents=True)
            (path / 'format').touch()
        (root / 'snapshot').mkdir()
        (root / 'snapshot/faultcount').write_text('0\n')
        (root / 'uptime').write_text('100.99 0.00\n')
        session = root / ('other disk' if custom else 'visible-ab')
        session.mkdir()
        for suffix, value in (('host.pid', os.getpid()), ('bridge.pid', os.getppid()),
                              ('host.log', host), ('bridge.log', 'source=shared presented=1\n'),
                              ('frames.csv', '10,1,shared,1,0\n'), ('kernel.log', kernel)):
            if value is not None:
                (session / ('desk.' + suffix)).write_text(str(value))

        code = CAPTURE.read_text()
        for name, path in (('root', '/data/local/tmp/xnu-native-e2e-test'),
                           ('instances', '/sys/kernel/tracing/instances'),
                           ('kgsl', '/sys/class/kgsl/kgsl-3d0'),
                           ('pool', '/sys/module/yudi_dma16/parameters')):
            self.assertIn(f'{name}={path}\n', code)
            code = code.replace(f'{name}={path}\n', f'{name}=$fixture\n')
        code = code.replace('mkdir "$trace"', 'test -d "$trace"').replace('rmdir "$trace"', ':')
        code = code.replace('/proc/uptime', '"$root/uptime"').replace('/proc/interrupts', '/dev/null')
        code = code.replace('dmesg |', ': |').replace('logcat -b', ': -b')
        # Each poll advances one script fragment. The last stop is deliberately
        # automatic so a missing fault is observable without a real-time wait.
        hook = 'step=$((step+1))\ncase "$step" in\n'
        for n, actions in enumerate(steps, 1):
            hook += f'{n}) {actions} ;;\n'
        hook += '*) touch "$out/stop" ;;\nesac'
        code = code.replace('    sleep 1\n', hook + '\n').replace('    sleep 2\n', '')
        if during_poll:
            # A one-shot update after the first active sample has aged to the
            # stall boundary, between the frame read and the fault decision.
            anchor = '    poll_logs\n'
            self.assertEqual(code.count(anchor), 1)
            code = code.replace(anchor, anchor +
                                '    if [ "$step" = 1 ] && [ -z "${updated:-}" ]; then\n'
                                f'        updated=1; {during_poll}\n    fi\n')
        if active:
            code = code.replace('idle idle', 'visible active')
        script = root / 'collector.sh'
        script.write_text('step=0\n' + code)
        env = {'fixture': str(root), 'PATH': os.environ['PATH']}
        if custom:
            env['YUDI_GPU_DIAG_SESSION_DIR'] = str(session)
        if trace_kb is not None:
            env['YUDI_GPU_DIAG_TRACE_KB'] = trace_kb
        result = subprocess.run(['sh', str(script), 'collect', 'run', 'desk', '120'],
                                capture_output=True, text=True, timeout=6, env=env)
        self.assertEqual(result.returncode, 0, result.stderr)
        out = root / 'first-fault/run'
        self.assertTrue((out / 'finished').exists())
        self.assertEqual((trace / 'buffer_size_kb').read_text().strip(), trace_kb or '4096')
        self.assertEqual((out / 'frame-source').read_text().splitlines()[0], str(session / 'desk'))
        return out

    def test_existing_history_and_torn_baseline_are_not_new(self):
        out = self.collect([
            """printf 'lost before CLOSE\\nhealthy 你好\\n' >> "$session.host.log"
               printf 'REJECT sid=4 lock=0/0 published=0\\n' >> "$session.kernel.log" """,
            """printf 'hostcall seq=23 status=0 errno=0\\nrenderer_error=10\\n' >> "$session.host.log"
               printf 'YUDI_SCANOUT_RETRY sid=3 outcome=recovered abandoned=0\\n' >> "$session.kernel.log" """
        ], host='VK_ERROR_DEVICE_LOST\nhostcall ', kernel='YUDI_SCANOUT_REJECT sid=3 old\nYUDI_SCANOUT_')
        self.assertFalse((out / 'incident').exists())

    def test_bridge_error_split_across_two_polls(self):
        out = self.collect([
            """printf 'GPU bridge: discarded ' >> "$session.bridge.log" """,
            """printf 'serial=9\\n' >> "$session.bridge.log" """,
        ])
        self.assertIn('bridge_flip_fault', (out / 'incident').read_text())
        self.assertEqual((out / 'flip-fault.log').read_text(), 'GPU bridge: discarded serial=9\n')

    def test_host_split_record_waits_for_lf_and_preserves_text(self):
        line = 'hostcall seq=50594 client=17 op=4 arg0=1 arg1=540672 status=-12 reply=48/48 errno=0'
        out = self.collect([
            """printf '前置\\nhostcall seq=50594 client=17 op=4 arg0=1 arg1=540672 stat' >> "$session.host.log" """,
            """printf 'us=-12 reply=48/48 errno=0' >> "$session.host.log" """,
            """printf '\\n' >> "$session.host.log"; touch "$out/stop" """
        ], custom=False, kernel=None)
        self.assertIn('missing session kernel log', (out / 'probes.log').read_text())
        self.assertIn('ring_host_error', (out / 'incident').read_text())
        self.assertEqual((out / 'ring-fault.log').read_text(), line + '\n')
        self.assertEqual(len((out / 'samples.log').read_text().splitlines()), 4)

    def test_renderer_and_device_failures(self):
        failures = ['ring session bindings=0 renderer_error=1 client=1',
                    'renderer start failed client=21 error=11', 'hostcall lost before CLOSE',
                    'hostcall seq=25 status=0 reply=-1/48 errno=32',
                    '[142] device_open (client version 3): version',
                    'error: VK_ERROR_DEVICE_LOST', 'error: VK_ERROR_OUT_OF_DEVICE_MEMORY']
        out = self.collect(['cat >> "$session.host.log" <<EOF\n' + '\n'.join(failures) + '\nEOF\n'])
        self.assertEqual((out / 'ring-fault.log').read_text().splitlines(), failures)

    def test_scanout_split_reject_and_abandonment(self):
        prefix = '[27378.33] fki: darwin console: '
        events = ['YUDI_SCANOUT_REJECT sid=5 lock=270/270 published=0 equal=0',
                  'YUDI_SCANOUT_RETRY sid=3 outcome=abandoned conflicts=1',
                  'YUDI_SCANOUT_RETRY sid=4 outcome=pending conflicts=3 abandoned=2 wasted=0']
        out = self.collect([
            f"""printf '{prefix}YUDI_SCANOUT_RE' >> "$session.kernel.log" """,
            'cat >> "$session.kernel.log" <<EOF\n' + events[0][len('YUDI_SCANOUT_RE'):] +
            '\n' + '\n'.join(prefix + row for row in events[1:]) + '\nEOF\n'
        ], trace_kb='12288')
        self.assertIn('scanout_incomplete', (out / 'incident').read_text())
        self.assertEqual((out / 'scanout-fault.log').read_text().splitlines(),
                         [prefix + row for row in events])

    def test_prior_abandonment_only_trips_on_new_loss(self):
        pending = 'YUDI_SCANOUT_RETRY sid=4 outcome=pending abandoned='
        out = self.collect([
            f"""echo '{pending}2' >> "$session.kernel.log" """,
            f"""echo '{pending}3' >> "$session.kernel.log" """,
        ], kernel=f'[12.34] fki: darwin console: {pending}2\n')
        self.assertEqual((out / 'scanout-fault.log').read_text(), f'{pending}3\n')
        self.assertIn('scanout_incomplete', (out / 'incident').read_text())

    def test_truncation_replacement_and_disappearance_stop_collection(self):
        for change, detail in [('printf x > "$session.host.log"', 'truncated'),
                               ('echo old > "$root/new"; mv "$root/new" "$session.kernel.log"', 'replaced'),
                               ('rm "$session.host.log"', 'unavailable')]:
            with self.subTest(detail=detail):
                out = self.collect(['printf long_partial >> "$session.host.log"', change], kernel='old\n')
                self.assertIn('telemetry_lost', (out / 'incident').read_text())
                self.assertIn(detail, (out / 'telemetry-loss.log').read_text())

    def test_stall_needs_eight_full_seconds(self):
        out = self.collect(['echo 108.08 > "$root/uptime"', 'echo 108.98 > "$root/uptime"',
                            'echo 108.99 > "$root/uptime"'], active=True)
        self.assertEqual((out / 'incident').read_text(), '108.99 presentation_stalled\n')
        idle = self.collect(['echo 110.09 > "$root/uptime"'])
        self.assertFalse((idle / 'incident').exists())

    def test_stall_rechecks_phase_progress_and_stop(self):
        for update, next_sample in [
                ('echo "desktop idle" > "$out/phase"', 'phase="desktop idle"'),
                ('echo "11,2,shared,1,0" >> "$session.frames.csv"', 'frame=11,2,shared'),
                ('echo "source=shared presented=2" >> "$session.bridge.log"', 'visible active'),
                ('touch "$out/stop"', 'visible active'),
                ('echo 220.00 > "$root/uptime"', '220.00 phase=')]:
            with self.subTest(update=update):
                out = self.collect(['echo 108.99 > "$root/uptime"'], active=True,
                                   during_poll=update)
                self.assertFalse((out / 'incident').exists())
                samples = (out / 'samples.log').read_text().splitlines()
                self.assertIn('108.99 phase="visible active"', samples[1])
                self.assertIn(next_sample, samples[2])

    def test_late_frame_starts_a_new_eight_second_interval(self):
        out = self.collect(['echo 108.99 > "$root/uptime"', 'echo 116.98 > "$root/uptime"',
                            'echo 116.99 > "$root/uptime"'], active=True,
                           during_poll='echo "11,2,shared,1,0" >> "$session.frames.csv"')
        self.assertEqual((out / 'incident').read_text(), '116.99 presentation_stalled\n')

    def test_stall_recheck_does_not_hide_faults_or_accept_bad_progress(self):
        for update, reason in [
                ('echo "source=shared presented=0" >> "$session.bridge.log"',
                 'presentation_counter_regressed'),
                ('echo "desktop idle" > "$out/phase"; touch "$out/guest-fault"',
                 'guest_reported_fault'),
                ('echo "desktop idle" > "$out/phase"; echo "Hits: 1" > "$trace/events/kgsl/adreno_gpu_fault/hist"',
                 'kgsl_fault'),
                ('echo "source=shared presented=bad" >> "$session.bridge.log"',
                 'presentation_stalled'),
                ('echo "11,2" >> "$session.frames.csv"', 'presentation_stalled'),
                ('echo "11,0,shared,1,0" >> "$session.frames.csv"', 'presentation_stalled')]:
            with self.subTest(update=update):
                out = self.collect(['echo 108.99 > "$root/uptime"'], active=True,
                                   during_poll=update)
                self.assertEqual((out / 'incident').read_text(), f'108.99 {reason}\n')

    def test_invalid_settings_rejected_before_device_access(self):
        for key, value in [('YUDI_GPU_DIAG_TRACE_KB', '0'), ('YUDI_GPU_DIAG_TRACE_KB', '4096x'),
                           ('YUDI_GPU_DIAG_SESSION_DIR', 'relative')]:
            env = {'PATH': os.environ['PATH'], key: value}
            run = subprocess.run(['sh', str(CAPTURE), 'collect', 'test', 'desk', '20'],
                                 capture_output=True, text=True, env=env, timeout=3)
            self.assertNotEqual(run.returncode, 0)
            self.assertIn('Expected', run.stderr)


if __name__ == '__main__':
    unittest.main()
