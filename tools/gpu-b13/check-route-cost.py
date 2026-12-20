#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline boundary cases for route_cost.py. No capture or device required."""
import unittest

from route_cost import counters, coverage


def q(t, n):
    return f"m2v_query pid=23 mono_us={t} op=foo requests={n} local=0 wait_us={100*n}\n".encode()


def ev(us, kind, text, pid=23):
    return f"worker-{pid} [005] .... 5.{us:06d}: {kind}: ctx=9 {text}\n"


def submission(ts, a, b, c):
    return [ev(a, "kgsl_issueibcmds", f"ts={ts} result=0"),
            ev(b, "adreno_cmdbatch_submitted", f"ts={ts}"),
            ev(c, "adreno_cmdbatch_retired", f"ts={ts} recovery=none")]


class Timing(unittest.TestCase):
    def setUp(self):
        self.create = ev(0, "kgsl_context_create", "")
        self.original = [self.create, *submission(1, 10, 15, 20)]

    def test_counter_window(self):
        rows = [q(ts*1000000, ts) for ts in range(5)]
        report = counters(rows, 1, 4)["counters"][0]
        self.assertEqual((report["requests"], report["request_ms"]), (2, .2))
        self.assertEqual((report["baseline_us"], report["last_us"]), (1000000, 3000000))

    def test_single_snapshot_is_not_interval(self):
        with self.assertRaisesRegex(ValueError, "complete counter"):
            counters([q(1000000, 97)], 1, 4)

    def test_reset(self):
        with self.assertRaisesRegex(ValueError, "reset"):
            counters([q(1, 150), q(7, 140)])

    def test_mixed_line_not_silently_merged(self):
        self.assertEqual(counters([q(0, 10), q(1, 99).strip()+q(2, 101)])["dropped_query_lines"], 1)

    def test_context_reuse(self):
        # The trace can omit destroy between two allocations of the same ctx.
        seq = self.original + [ev(30, "kgsl_context_create", "", 88)] + submission(1, 45, 60, 65)
        self.assertEqual(coverage(seq, 23, 9)["all_records"]["count"], 1)
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            coverage(self.original*2, 23, 9)

    def test_union(self):
        seq = [self.create, *submission(1, 10, 15, 20)[:2],
               *submission(2, 16, 18, 31)[:2], self.original[-1], submission(2, 16, 18, 31)[2],
               *submission(3, 43, 44, 48)]
        s = coverage(seq, 23, 9)
        self.assertEqual(s["all_records"]["outstanding_ms"], .026)
        self.assertEqual(s["all_records"]["no_request_ms"], .012)
        self.assertEqual(s["excluding_first_submission"]["span_ms"], .032)

    def test_incomplete_events(self):
        for seq in (self.original[:-1], self.original+submission(3, 30, 35, 40),
                    self.original+["# LOST 1"], self.original+[self.original[-1]],
                    self.original[:2]+self.original[3:]):
            with self.assertRaises(ValueError):
                coverage(seq, 23, 9)


if __name__ == "__main__":
    unittest.main()
