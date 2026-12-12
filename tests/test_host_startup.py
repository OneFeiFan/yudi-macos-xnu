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
mkdir -p ./sys/class/misc/xnu-hostcall ./sys/class/misc/xnufb ./proc/42
if [ "$mode" != late ]; then touch ./sys/class/misc/xnu-hostcall/dev; fi
if [ "$mode" = legacy ]; then runtime_dir=; fi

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
    if [ "$mode" != timeout ]; then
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
    def test_builtin_fki_waits_for_renderer_before_guest(self):
        result, events = simulate("builtin")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertLess(events.index("event=host_ready pid=42"), events.index("worker=insmod"))
        self.assertLess(events.index("worker=insmod"), events.index("worker=bridge"))
        self.assertEqual(events.count("worker=host"), 1)

    def test_late_hostcall_and_chroot_wait_for_guest(self):
        for mode in ("late", "legacy"):
            with self.subTest(mode=mode):
                result, events = simulate(mode)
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
