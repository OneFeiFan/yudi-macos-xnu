"""Exercise the timestamp code from the A730 patch without a Metal SDK."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


GPU = Path(__file__).resolve().parents[1] / "tools" / "gpu-native"


class TimestampPacketTest(unittest.TestCase):
    def test_before_and_after_in_each_stream(self):
        patch = (GPU / "turnipmetal" / "a730-packets.patch").read_text()
        # Use the postimage of the single hunk. Fake command streams only
        # expose Gen7 wait and register reads. Any extra opcode fails to build.
        self.assertEqual(patch.count("\n@@ "), 1)
        lines = patch.split("\n@@ ", 1)[1].splitlines()[1:]
        body = "\n".join(line[1:] for line in lines if line.startswith((" ", "+")))
        self.assertIn("CP_ALWAYS_ON_COUNTER(A7XX)", body)
        source = """
#include <cassert>
#include <cstdint>
#include <vector>
enum Chip { A7XX };
struct Counter { Chip chip; };
static Counter CP_ALWAYS_ON_COUNTER(Chip chip) { return {chip}; }
struct tu_cs {
    std::vector<uint64_t> events;
    void reg_to_mem(uint64_t to, Counter counter) {
        assert(counter.chip == A7XX);
        events.push_back(to);
    }
};
static void tu_cs_emit_wfi(tu_cs *cs) { cs->events.push_back(0x26); }
struct tu_cmd_buffer {
    struct { bool pass; } state;
    tu_cs draw_cs, cs;
};
using VkCommandBuffer = tu_cmd_buffer *;
static tu_cmd_buffer *tu_cmd_buffer_from_handle(VkCommandBuffer cmd) { return cmd; }
static void writeTimestamp(VkCommandBuffer commands, uint64_t to, bool afterWork) {
""" + body + """
int main() {
    for (bool pass : {false, true}) {
        for (bool after : {false, true}) {
            tu_cmd_buffer cmd{};
            cmd.state.pass = pass;
            const uint64_t address = 0x1000270000ull;
            writeTimestamp(&cmd, address, after);
            auto &used = pass ? cmd.draw_cs : cmd.cs;
            auto &other = pass ? cmd.cs : cmd.draw_cs;
            assert(other.events.empty());
            std::vector<uint64_t> expected;
            if (after) expected.push_back(0x26);
            expected.push_back(address);
            assert(used.events == expected);
        }
    }
}
"""
        with tempfile.TemporaryDirectory() as work:
            subprocess.run([os.environ.get("CXX", "c++"), "-std=c++20", "-Wall",
                            "-Wextra", "-Werror", "-x", "c++", "-", "-o", "timestamp"],
                           input=source, text=True, cwd=work, check=True)
            subprocess.run(["./timestamp"], cwd=work, check=True)


if __name__ == "__main__":
    unittest.main()
