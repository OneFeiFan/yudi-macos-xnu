"""Check portable diagnostic delivery and log correlation with local fixtures."""
import base64
import gzip
import hashlib
from pathlib import Path
import subprocess
import tempfile
import unittest

DIAG = Path(__file__).resolve().parents[1] / "source/yudi-integration/diagnostics"
HISTORY = DIAG / "collect-gpu-guest-incident.sh"
RELAY = DIAG / "forward-gpu-guest-log.sh"


class DiagnosticDelivery(unittest.TestCase):
    def test_compact_command_contains_the_same_relay(self):
        def payload(mode):
            return subprocess.check_output(["sh", RELAY, mode, "case", "1200"])
        raw = payload("guest-script")
        command = payload("compact-command")
        subprocess.run(["sh", "-n"], input=command, check=True)
        lines = command.splitlines()
        end = lines.index(b"YUDI_DIAG_GZIP")
        packed = base64.b64decode(b"".join(lines[3:end]), validate=True)
        self.assertEqual(gzip.decompress(packed), raw)
        self.assertEqual(lines[1], b"h=" + hashlib.sha256(raw).hexdigest().encode())
        self.assertLessEqual(max(map(len, lines)), 112)
        self.assertLess(len(lines) * .25, 30)

    def test_history_focus_requires_one_published_frame(self):
        prefix = '2026-12-19 '
        event = ' Df WindowServer[127:5] YUDI_SCANOUT_WRITE sid=44 seed=9 t=41/42 ok=1'
        earlier = prefix + '23:59:59.900' + event
        later = ['2026-12-20 00:00:00.100' + event.replace('41/42', '42/43')]
        later += ['2026-12-20 00:00:10.100' + event.replace('41/42', '42/43')] * 70
        script = subprocess.check_output(["sh", HISTORY, "guest-command", "case", "window"], text=True)
        awk = script.split(" -v mark=\"$mark\" '", 1)[1].split("' \"$tmp/messages\"", 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'log'
            for matches in (0, 1, 2):
                path.write_text('\n'.join([earlier] * matches + later) + '\n')
                out = subprocess.check_output(["awk", "-v", "focus=44:9:42", "-v", "mark=test",
                                               awk, str(path)], text=True)
                self.assertEqual(earlier in out, matches == 1)
                self.assertEqual(later[0] in out, matches == 1)

    def test_publication_key_validation(self):
        script = HISTORY.read_text().split("publication_key() {", 1)[1].split("\nguest_command()", 1)[0]
        prefix = '12.0 guest-fault guest_event=scanout_sample_changed sid=2 seed=11'
        for field, expected in ((' published=100', '2:11:100'), ('', ''),
                                (' published=4x', ''), (' published=3 seed=3', '')):
            output = subprocess.check_output(
                ['sh', '-c', 'publication_key() {' + script + '\npublication_key /dev/stdin'],
                input=prefix + field + '\n', text=True)
            self.assertEqual(output.strip(), expected)
