"""Use the actual recovery launch and cleanup functions with a short test pipe."""
import pathlib
import subprocess as sp
import tempfile
import unittest

ROOT = pathlib.Path(__file__).resolve().parents[1]
LAUNCH = ROOT / 'tools/device-launch'
MENU = ROOT / 'tools/gpu-native/launch'


class RecoveryWorkers(unittest.TestCase):
    def test_monitor_pipeline_does_not_keep_next_launch_locked(self):
        start = (MENU / "start-main.sh").read_text()
        host = (MENU / "yudi-recovery.sh").read_text()
        with tempfile.TemporaryDirectory() as t:
            session = pathlib.Path(t)
            # GNU timeout creates another group, as Android's toybox can.
            (session / "capture-startup-kernel.sh").write_text(
                'timeout 7 sh -c \'echo ready; sleep 6\' | cat\n')
            helper = (start[start.index('launch() {'):start.index('trap finish EXIT')]
                      + host[host.index('stop_worker() {'):host.index('halt_receipt() {')])
            script = helper + r"""
set -eu
release=$1
repair=$2
base=$release/run
recovery=1
. "$3/yudi-frames.sh"
require() { shift; "$@"; }
record() { :; }
exec 9>"$base.lock"
flock -n 9
launch kernel "$base.kernel.log" sh "$release/capture-startup-kernel.sh"
exec 9>&-
for i in $(seq 1 60); do
    if grep -q ready "$base.kernel.log"; then break; fi
    sleep .02
done
grep -q ready "$base.kernel.log"
worker kernel capture-startup-kernel.sh
member "$pid"
test "$(pgrep -s "$pid" '.*' | wc -l)" -ge 3
# REC closes fd 9 in the worker at launch. The monitor must not retain the lock.
flock -n "$base.lock" true
stop_worker kernel capture-startup-kernel.sh
flock -w 2 "$base.lock" true
wait "$supervisor" || :
"""
            result = sp.run(["sh", "-c", script, "test", session, LAUNCH, MENU],
                            timeout=10, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)

    def test_late_halt_survives_capture_limit(self):
        # Use a tiny budget and a live pipe. Both receipts must be observable
        # while dmesg is still running, including with a full ring at launch.
        import selectors
        host = (MENU / "yudi-recovery.sh").read_text()
        halt = host[host.index('halt_receipt() {'):host.index('cleanup() {')]
        capture = (LAUNCH / 'capture-startup-kernel.sh').read_text()
        self.assertIn('capture-startup-kernel.sh" recovery "$tag"', (MENU / "start-main.sh").read_text())
        capture = capture.replace('budget=67108864', 'budget=10')
        tag = "zero-diag-recovery-abc-456"
        announce = "YUDI_STARTUP_CAPTURE_READY " + tag
        stopped = "xnu: guest halted, run ended"
        with tempfile.TemporaryDirectory() as t:
            base = pathlib.Path(t) / "session"
            log = base.with_suffix('.kernel.log')
            base.with_suffix('.boot-id').write_text('one\n')
            def received(boot='one', loader=1):
                script = halt + '\nbase=$1; tag=$2; boot=$3; rc=$4; worker() { return "$rc"; }; halt_receipt'
                return sp.run(["sh","-c",script,"check",base,tag,boot,str(loader)]).returncode == 0
            with sp.Popen(['bash', '-c', 'dmesg() { cat; }\n'+capture, "capture", "recovery", tag],
                          stdin=sp.PIPE, stdout=sp.PIPE, stderr=sp.PIPE, bufsize=0) as proc:
                try:
                    with selectors.DefaultSelector() as sel:
                        sel.register(proc.stdout, selectors.EVENT_READ)
                        def expect(line):
                            self.assertTrue(sel.select(3), line)
                            self.assertEqual(proc.stdout.readline(), (line+'\n').encode())
                            with log.open('a') as out:
                                print(line, file=out)
                        proc.stdin.write(("x"*30+'\n'+announce+'9\n'+stopped+'\n[7] '+announce+'\n').encode())
                        expect('YUDI_RECOVERY_LOG_LIMIT')
                        expect('[7] '+announce)
                        self.assertFalse(received())
                        proc.stdin.write(('noise\n[9] '+stopped+'\n').encode())
                        expect('[9] '+stopped)
                        self.assertFalse(received(boot='two'))
                        self.assertFalse(received(loader=0))
                        self.assertTrue(received())
                    out, err = proc.communicate(input=(stopped+'\n').encode(), timeout=3)
                    self.assertEqual(proc.returncode, 0, err)
                    self.assertEqual(out, b'')
                finally:
                    if proc.poll() is None:
                        proc.stdin.close()
                        proc.kill()
