"""Exercise the Android guest-event relay without a tablet or a live collector."""
import subprocess
import tempfile
import unittest
from pathlib import Path

RELAY = (Path(__file__).resolve().parents[1] /
         "source/yudi-integration/diagnostics/forward-gpu-guest-log.sh")


class GuestRelay(unittest.TestCase):
    def consume(self, *lines):
        data = "".join(f"[ 12.5] fki: darwin console: YUDI_GUEST_LIVE combo {line}\n"
                       for line in lines)
        with tempfile.TemporaryDirectory() as tmp:
            collector = Path(tmp) / "capture.sh"
            collector.write_text("printf '%s %s %s\\n' \"$1\" \"$2\" \"$3\"\n")
            result = subprocess.run(["sh", str(RELAY), "consume", "combo", str(collector)],
                                    input=data, text=True, capture_output=True, check=True)
        return result.stdout.splitlines()

    anchor = "anchor guest_epoch_s=1797147835 guest_tz=+0000"
    ready = "stream_ready source=logger_probe"

    @staticmethod
    def event(seq, what, process="WindowServer"):
        return (f"event guest_seq={seq} guest_wall=2026-12-13T08:00:06.676 "
                f"guest_process={process}[205:38c] guest_event={what}")

    def test_first_fence_starts_capture_only_once(self):
        first = self.event(187, "ca_fence_timeout fence=880468296382")
        later = self.event(292, "ca_fence_timeout fence=880468296442")
        result = self.consume(self.anchor, self.ready, first, first, later,
                              self.event(293, "recovery_failed"))
        self.assertEqual([row.split()[0] for row in result],
                         ["note", "note", "guest-fault", "note", "note"])
        self.assertTrue(result[2].endswith(first))
        self.assertTrue(result[3].endswith(later))

    def test_recovery_failure_keeps_priority_if_first(self):
        result = self.consume(self.anchor, self.ready, self.event(1, "recovery_failed"),
                              self.event(2, "ca_fence_timeout fence=0x42"))
        self.assertEqual([row.split()[0] for row in result],
                         ["note", "note", "guest-fault", "note"])

    def test_only_well_formed_windowserver_timeout_triggers(self):
        result = self.consume(self.event(1, "ca_fence_timeout fence=123"),
                              self.anchor, self.ready,
                              self.event(2, "ca_fence_timeout fence=1", "com.apple.WebKit.GPU"),
                              self.event(3, "ca_fence_timeout fence=invalid"),
                              self.event(4, "ca_fence_timeout fence=1 extra=wrong"),
                              self.event(5, "scanout_write sid=3"),
                              self.event(6, "ca_fence_timeout fence=0x42"))
        self.assertEqual([row for row in result if row.startswith("guest-fault ")],
                         ["guest-fault combo guest_console_printk=12.5 " +
                          self.event(6, "ca_fence_timeout fence=0x42")])


if __name__ == "__main__":
    unittest.main()
