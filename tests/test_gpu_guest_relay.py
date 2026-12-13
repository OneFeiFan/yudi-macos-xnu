"""Exercise the Android guest-event relay without a tablet or a live collector."""
import subprocess
import tempfile
import unittest
from pathlib import Path

RELAY = (Path(__file__).resolve().parents[1] /
         "source/yudi-integration/diagnostics/forward-gpu-guest-log.sh")


class GuestRelay(unittest.TestCase):
    def consume(self, *lines):
        data = "".join(f"[ 12.5] fki: darwin console: {line}\n"
                       if line.startswith("YUDI_SCANOUT_READ ") else
                       f"[ 12.5] fki: darwin console: YUDI_GUEST_LIVE combo {line}\n"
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

    write = ("scanout_write YUDI_SCANOUT_WRITE sid=3 seed=1968 t=101/112 "
             "fp=b7b6262b lit=64 w=1280 h=800 pitch=5120 ok=1")
    read = ("YUDI_SCANOUT_READ sid=3 seed=1968/1968 serial=3931 t=117/144 "
            "fp=6011ea19 lit=64 w=1280 h=800 pitch=5120")

    def test_first_changed_sample_wins_in_either_arrival_order(self):
        write = self.event(1, self.write)
        for pair in [(self.read, write), (write, self.read)]:
            rows = self.consume(self.anchor, self.ready, *pair, self.read,
                                self.event(2, "ca_fence_timeout fence=123"))
            faults = [row for row in rows if row.startswith("guest-fault ")]
            self.assertEqual(len(faults), 1)
            self.assertIn("guest_event=scanout_sample_changed sid=3 seed=1968", faults[0])
            self.assertIn("serial=3931 write_fp=b7b6262b read_fp=6011ea19", faults[0])

    def test_identifies_first_changed_boundary(self):
        for sample, expected in [
            ("6011ea19/6011ea19", "before_copy"),
            ("b7b6262b/6011ea19", "source_changed"),
            ("b7b6262b/b7b6262b", "slot_differs"),
        ]:
            with self.subTest(sample=sample):
                read = self.read + " src=" + sample
                rows = self.consume(self.anchor, self.ready, read, self.event(1, self.write))
                faults = [row for row in rows if row.startswith("guest-fault ")]
                self.assertEqual(len(faults), 1)
                self.assertIn("boundary=" + expected, faults[0])
        read = self.read.replace("1968/1968", "1968/1969") + " src=6011ea19/6011ea19"
        rows = self.consume(self.anchor, self.ready, read)
        self.assertIn("boundary=seed_changed", rows[-1])

    def test_stable_and_incomplete_source_samples(self):
        for suffix in ["b7b6262b/b7b6262b", "6011ea19/123"]:
            read = self.read.replace("6011ea19", "b7b6262b") + " src=" + suffix
            rows = self.consume(self.anchor, self.ready, self.event(1, self.write), read)
            self.assertFalse(any(row.startswith("guest-fault ") for row in rows))

    def test_matching_or_incomparable_frames_do_not_trigger(self):
        for old, new in [("6011ea19", "b7b6262b"), ("1968/1968", "1968/1969"),
                         ("1968/1968", "1969/1969"), ("sid=3", "sid=67"),
                         ("w=1280", "w=1200"), ("117/144", "110/144"),
                         ("117/144", "150/144"), ("6011ea19", "abc")]:
            with self.subTest(new=new):
                rows = self.consume(self.anchor, self.ready, self.event(1, self.write),
                                    self.read.replace(old, new))
                self.assertFalse(any(row.startswith("guest-fault ") for row in rows))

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
