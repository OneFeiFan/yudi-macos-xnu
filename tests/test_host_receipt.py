from copy import deepcopy
from decimal import Decimal
import importlib.util
from pathlib import Path
import unittest

path = Path(__file__).resolve().parents[1] / "tools/guest-tests/verify-host-receipt.py"
spec = importlib.util.spec_from_file_location("host_receipt", path)
tool = importlib.util.module_from_spec(spec)
spec.loader.exec_module(tool)


def event(seq, time, op, handle=0, reply_id=0, size=0, client=30):
    return dict(seq=seq, begin=Decimal(str(time)), end=Decimal(str(time)) + Decimal(".01"),
                op=op, client=client, handle=handle, reply_id=reply_id, size=size, rc=0)


class Tests(unittest.TestCase):
    def test_terminal_idle_read_only_after_acknowledged_close(self):
        def row(time, call, op=tool.CLOSE):
            data = tool.HEADER.pack(55, tool.MAGIC, op, 30, 0, 0, 0)
            quoted = ''.join(f'\\x{b:02x}' for b in data)
            return f'{time} {call}(3, "{quoted}"..., 48) = 48'
        pair = [row('4.00', 'read'), row('4.01', 'write')]
        tail = '4.02 read(3,  <detached ...>'
        info = {}
        self.assertEqual([r['op'] for r in tool.transactions(pair + [tail], info)], [tool.CLOSE])
        self.assertEqual(info, {'terminal_idle_read': '4.02'})
        for bad in ([tail], pair[:1] + [tail], pair + [tail, pair[0]],
                    pair + [tail.replace('read', 'write')], pair + [tail.replace('3,', '4,')],
                    pair + [tail.replace('4.02', '3.99')], pair + [tail.replace('  <', ' "x" <')],
                    [row('4.00', 'read', tool.MAP), row('4.01', 'write', tool.MAP), tail]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                list(tool.transactions(bad))

    def test_alias_requires_same_generation_and_four_runs(self):
        receipt = dict(map_seq=53, client=9, map_id=7, handle=6, bytes=16384)
        row = "YUDI_ALIAS_MAP seq=53 client=9 map=7 h=6 bytes=16384 ranges=4"
        old = row.replace("seq=53", "seq=38")
        self.assertEqual(tool.require_split_frames(receipt, [old, row])['alias_frames'], 4)
        for lines in ([], [old], [row, row], [row[:-1] + "3"], [row.replace("h=6", "h=9")]):
            with self.assertRaises(ValueError):
                tool.require_split_frames(receipt, lines)

    def setUp(self):
        self.windows = dict(begin="0", connect="1", allocate="2", release="3", finish="4", end="5",
                            transport="xnu-hostcall", session="test", host_starttime="100",
                            kc_sha256="a" * 64, guest_pid=42)
        self.output = "\n".join("pid=42 " + line for line in [
            "awaiting=connect", "awaiting=allocate",
            "bytes=16384 allocation_bytes=16384 type=1",
            "step=MAP vk_result=0", "step=readback matched_bytes=16384",
            "awaiting=release", "step=UNMAP vk_result=0",
            "awaiting=finish", "user_api=PASS"])
        self.events = [
            event(1, "1.1", tool.OPEN),
            event(2, "1.2", tool.MAP, handle=10, reply_id=7, size=16384),
            event(3, "1.3", tool.CLOSE),
            event(4, "1.4", tool.OPEN),
            event(5, "2.1", tool.MAP, handle=20, reply_id=7, size=16384),
            event(6, "3.1", tool.UNMAP, handle=7),
            event(7, "4.1", tool.CLOSE),
        ]

    def test_closed_probe_and_reused_numeric_id(self):
        result = tool.check(self.events, self.windows, self.output)
        self.assertEqual(result["result"], "PASS")
        self.assertEqual(result["open_seq"], 4)
        self.assertEqual(result["map_seq"], 5)
        self.assertEqual(result["unmap_seq"], 6)
        self.assertEqual(result["closed_probe_generations"], 1)

    def test_unmap_from_closed_generation_is_rejected(self):
        rows = deepcopy(self.events)
        rows.insert(2, event(8, "1.25", tool.UNMAP, handle=7))
        rows = [row for row in rows if row["seq"] != 6]
        with self.assertRaises(ValueError):
            tool.check(rows, self.windows, self.output)

    def test_missing_unmap_is_rejected(self):
        with self.assertRaises(ValueError):
            tool.check([r for r in self.events if r["op"] != tool.UNMAP], self.windows, self.output)

    def test_duplicate_target_map_is_rejected(self):
        rows = deepcopy(self.events)
        rows.insert(5, event(8, "2.2", tool.MAP, handle=21, reply_id=8, size=16384))
        with self.assertRaises(ValueError):
            tool.check(rows, self.windows, self.output)

    def test_unclosed_concurrent_client_is_rejected(self):
        rows = deepcopy(self.events)
        rows.insert(4, event(8, "1.5", tool.OPEN, client=31))
        with self.assertRaises(ValueError):
            tool.check(rows, self.windows, self.output)


if __name__ == "__main__":
    unittest.main()
