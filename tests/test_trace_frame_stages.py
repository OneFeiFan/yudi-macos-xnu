"""Offline checks for the KGSL timing report."""
from pathlib import Path
import runpy
import unittest


tool = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools" / "trace-frame-stages.py"))


def row(event, stamp, ctx=17, flags="none"):
    return (f"   render-714  [002] ....  {stamp:.4f}: adreno_cmdbatch_{event}: "
            f"ctx={ctx} ctx_prio=8 ts=21 inflight=1 flags={flags} rb_id=2\n")


class FrameStages(unittest.TestCase):
    def test_fifo_and_clipping(self):
        trace = (row("submitted", 1) + row("submitted", 2) + row("retired", 3)
                 + row("retired", 4) + row("submitted", 5, flags="CTX_SWITCH")
                 + row("retired", 6))
        count, groups = tool["batches"](trace, 1.5, 3.5)
        self.assertEqual(count, 3)
        self.assertEqual(groups["17"], [(2.0, 4.0, 714, 2)])
        self.assertEqual(len(tool["batches"](trace, 0, 7)[1]["17"]), 2)

    def test_unpaired_or_bad_timestamps(self):
        for bad in (row("submitted", 2), row("retired", 2),
                    row("submitted", 2) + row("retired", 3, ctx=18),
                    row("submitted", 2) + row("retired", 1)):
            with self.assertRaises(ValueError):
                tool["batches"](bad, 0, 10)

    def test_missing_stats_or_lost_records(self):
        ok = "/trace/per_cpu/cpu0\noverrun: 0\ncommit overrun: 0\ndropped events: 0\n"
        self.assertEqual(tool["trace_health"](ok), 1)
        for bad in ("", ok + "/trace/per_cpu/cpu1\n", ok.replace("events: 0", "events: 1"),
                    ok.replace("commit overrun: 0", "commit overrun: 3")):
            with self.assertRaises(ValueError):
                tool["trace_health"](bad)
