"""Run the host/guest startup section with simulated Android device readiness."""
from pathlib import Path
import subprocess
import tempfile
import unittest


LAUNCHER = Path(__file__).resolve().parents[1] / "tools/device-launch/start.sh"


def simulate(mode):
    script = LAUNCHER.read_text()
    # Replace only the worker launcher and external readiness signals. Execute
    # the actual host startup, ordering, liveness and failure cleanup branches.
    functions = script[script.index("stage=preconditions"):script.index("launch() {")]
    functions += script[script.index("start_host() {"):script.index("trap finish EXIT")]
    order = script[script.index('launch pool "'):script.index("stage=bridge")]
    harness = r"""
set -eu
base=./candidate
runtime_dir=runtime
repair=repair
here=runtime
s=state
tag=case
trace=trace
mode=$1
if [ "$mode" = b13 ] || [ "$mode" = mixed ]; then
    mkdir runtime
    echo b13 > runtime/GRAPHICS
fi
mkdir -p ./sys/class/misc/xnu-hostcall ./sys/class/misc/xnufb ./proc/42
if [ "$mode" != late ]; then touch ./sys/class/misc/xnu-hostcall/dev; fi

launch() {
    echo "worker=$1" >> events
    case "$1" in
    host)
        echo 42 > "$base.host.pid"
        echo 1337 > "$base.host.starttime"
        echo '42 (worker name) R 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 1337' > ./proc/42/stat
        : > "$base.host.log"
        ;;
    insmod)
        echo 43 > "$base.insmod.pid"
        touch ./sys/class/misc/xnu-hostcall/dev ./sys/class/misc/xnufb/dev
        ;;
    esac
}
sleep() {
    if [ "$mode" = b13 ]; then
        echo 'M2V multi-session endpoint ready' >> "$base.host.log"
    elif [ "$mode" != timeout ]; then
        echo 'vgpu_daemon: serving /dev/xnu-hostcall' >> "$base.host.log"
    fi
}
kill() {
    if [ "$1" = -TERM ]; then echo "stop=$2" >> events; return; fi
    [ "$mode" != dead ]
}
"""
    harness += functions + """
record() { echo "$*" >> events; }
trap finish EXIT
""" + order + '\necho "worker=bridge" >> events\n'
    harness = harness.replace(" /sys/", " ./sys/").replace('"/proc/', '"./proc/')
    with tempfile.TemporaryDirectory() as directory:
        result = subprocess.run(["sh", "-s", mode], cwd=directory, input=harness,
                                capture_output=True, text=True, timeout=5)
        events = (Path(directory) / "events").read_text().splitlines()
    return result, events


class HostStartup(unittest.TestCase):
    def test_direct_waits_for_its_own_endpoint(self):
        result, events = simulate("b13")
        self.assertEqual(result.returncode, 0, (result.stderr, events))
        self.assertLess(events.index("worker=host"), events.index("worker=insmod"))
        result, events = simulate("mixed")
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("worker=insmod", events)

    def test_builtin_fki_waits_for_renderer_before_guest(self):
        result, events = simulate("builtin")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(events.index("event=host_ready pid=42"), events.index("worker=insmod"))
        self.assertLess(events.index("worker=insmod"), events.index("worker=bridge"))
        self.assertEqual(events.count("worker=host"), 1)

    def test_late_hostcall_waits_for_guest(self):
        result, events = simulate("late")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(events.index("worker=insmod"), events.index("worker=host"))
        self.assertLess(events.index("event=host_ready pid=42"), events.index("worker=bridge"))
        self.assertEqual(events.count("worker=host"), 1)

    def test_early_failure_does_not_boot_or_retry(self):
        for mode in ("dead", "timeout"):
            with self.subTest(mode=mode):
                result, events = simulate(mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertNotIn("worker=insmod", events)
                self.assertNotIn("worker=bridge", events)
                self.assertEqual(events.count("worker=host"), 1)
                self.assertIn("stop=42", events)


class BoundObservation(unittest.TestCase):
    def test_only_uses_bound_state_and_preserves_first_diagnostic(self):
        template = LAUNCHER.with_name('watch-iosurface-import.sh').read_text()
        script = template.replace('timeout "$seconds" dmesg -w', 'cat ./samples')
        script = script.replace('/sys/module/yudi_dma16/parameters/pool_stats', './pool')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            state = root / 'visible-ab'
            state.mkdir()
            (state / 'case.start').write_text('1.0\n')
            (state / 'stop-iosurface-import.sh').write_text('touch called\n')
            (root / 'pool').write_text('pool\n')
            (root / 'trace').write_text('snapshot\n')
            (root / 'samples').write_text('[2] YUDI_STARTUP_CAPTURE_READY case\n'
                                          '[3] gpu fault ctx 1\n'
                                          '[4] Denying core dump for pid 123 (WindowServer)\n')
            result = subprocess.run(['bash', '-s', '--', 'case', '.', 'observe'],
                                    input='export YUDI_STATE_DIR=$PWD\n'+script, cwd=root,
                                    timeout=5, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('WATCH_EXIT_CAPTURED', result.stdout)
            self.assertFalse((root / 'called').exists())
            for suffix, contents in [('trace-fault','snapshot'), ('pool-at-exit','pool'),
                                     ('trace-exit','snapshot'), ('watch.ready','READY'),
                                     ('exit-trigger','WindowServer')]:
                self.assertIn(contents, (state / ('case.'+suffix)).read_text())

    def test_no_unbound_start_or_external_helper(self):
        for mode, net in [('observe', '1'), ('stop-on-gpu', '0')]:
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as tmp:
                disk = str(Path(tmp) / 'cold.img')
                result = subprocess.run(['sh', str(LAUNCHER), 'zero-diag-test', mode], cwd=tmp,
                                        env={'YUDI_STATE_DIR': disk+'.yudi', 'YUDI_WORK_DISK': disk,
                                             'YUDI_RECOVERED_NETWORK': net},
                                        capture_output=True, text=True, timeout=3)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertFalse(Path(disk+'.yudi').exists())
