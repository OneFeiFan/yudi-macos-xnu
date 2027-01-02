# SPDX-License-Identifier: MIT
"""The cover's fingers on their way to Apple's trackpad driver: trackpad.h of the
REC display with made-up evdev reports, XnuInput's encoder, and the frames read
back as macOS reads them (X and Y are 2 * X and 2 * Y + 5000 hundredths of a
millimetre, from the middle and from the lower edge)."""
import json
from pathlib import Path
import shutil
import struct
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
X = ROOT/'source/xnulinux/kexts/XnuInput'
HOST = r'''
#define _GNU_SOURCE
#include "trackpad.h"
int main(int argc, char **argv)
{
    (void)argc;
    struct yt_pointer at = {0, 0, 2880, 1800};
    struct yt_pad p = {.at = &at, .mm_x = 24.6f, .mm_y = 26.5f, .min_x = 0, .min_y = 0, .span_x = 3047, .span_y = 1800, .input = yt_channel()};
    struct input_event e;
    p.raw = p.input >= 0;
    printf("%s\n", p.raw ? "native" : "classic");
    FILE *f = fopen(argv[1], "rb");
    while (fread(&e, sizeof e, 1, f) == 1) if (yt_feed(&p, -1, &e)) return 1;
    return 0;
}
'''
GUEST = r'''
#include <cstdio>
#include <cstdint>
#include "YudiPad.h"
extern "C" {
#include "trackpad/YudiTrackpadMtFrame.c"
}
struct XnuTrackpad {
    void deliver(const uint8_t *d, uint32_t n)
    {
        printf("{\"button\": %d, \"ms\": %u, \"fingers\": [", d[1] & 1, (d[1] | d[2] << 8 | d[3] << 16) >> 3);
        for (uint32_t o = 4; o + 9 <= n; o += 9) {
            const uint8_t *c = d + o;
            int x = (c[0] | (c[1] & 31) << 8) << 19 >> 19, y = (c[1] >> 5 | c[2] << 3 | (c[3] & 3) << 11) << 19 >> 19;
            printf("%s[%d, %d, %d, %d]", o > 4 ? ", " : "", c[8] & 15, c[3] >> 5, 2 * x, 2 * y + 5000);
        }
        puts("]}");
    }
};
//CLASS
int main()
{
    struct { uint16_t type, code; int32_t value; } e;
    YudiPad pad; XnuTrackpad t;
    while (fread(&e, 8, 1, stdin) == 1) {
        if (e.type != YUDI_PAD_TYPE) return 2;
        if (e.code & YUDI_PAD_END) pad.end(&t, e.code & 1, (uint32_t)e.value);
        else if (!(e.code & YUDI_PAD_HELLO)) pad.finger(e.code, (uint32_t)e.value);
    }
}
'''
DOWN, MOVE, UP = 3, 4, 7     # the state of a contact in Apple's frame


@unittest.skipUnless(shutil.which('gcc') and shutil.which('g++'), 'needs gcc and g++')
class Native(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.d = d = Path(cls.tmp.name)
        kext = (X/'XnuTrackpad.h').read_text()
        (d/'host.c').write_text(HOST)
        (d/'guest.cpp').write_text(GUEST.replace('//CLASS', kext[kext.index('class YudiPad {'):]))
        sp.run(['gcc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-fsanitize=address,undefined', '-I', ROOT/'tools/boot-menu/trackpad', '-I', X,
                '-I', ROOT/'vendor/anland/common', d/'host.c', '-lm', '-o', d/'host'], check=True)
        sp.run(['g++', '-std=c++17', '-Wall', '-fsanitize=address,undefined', '-I', X, '-I', X/'trackpad', d/'guest.cpp', '-o', d/'guest'], check=True)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def play(self, *frames, classic=''):
        """A frame: {slot: (x, y) or None}, button. Ten milliseconds each."""
        e, down, data = lambda t, y, c, v: struct.pack('<qqHHi', t // 1000, t % 1000 * 1000, y, c, v), set(), b''
        for i, (fingers, button) in enumerate(frames):
            t = 5000+10*i
            for slot, at in fingers.items():
                data += e(t, 3, 0x2f, slot)
                if at is None:
                    data += e(t, 3, 0x39, -1)
                    down.discard(slot)
                    continue
                if slot not in down:
                    data += e(t, 3, 0x39, 100+i+slot)
                    down.add(slot)
                data += e(t, 3, 0x35, at[0])+e(t, 3, 0x36, at[1])
            data += e(t, 1, 0x110, button)+e(t, 0, 0, 0)
        (self.d/'events').write_bytes(data)
        (self.d/'input').write_bytes(b'')
        r = sp.run([self.d/'host', self.d/'events'], env={'YUDI_INPUT_IN': str(self.d/'input'), 'YUDI_TRACKPAD_CLASSIC': classic}, capture_output=True, text=True, check=True)
        out = sp.run([self.d/'guest'], input=(self.d/'input').read_bytes(), capture_output=True, check=True).stdout.decode()
        return r.stdout.strip(), [json.loads(x) for x in out.splitlines()]

    def test_corners(self):
        for (x, y), want in {(0, 0): (-5200, 6500), (3047, 0): (5200, 6500), (0, 1800): (-5200, 0), (3047, 1800): (5200, 0), (1524, 900): (0, 3250)}.items():
            how, got = self.play(({0: (x, y)}, 0), ({0: None}, 0))
            self.assertEqual(how, 'native')
            (_, state, gx, gy), = got[0]['fingers']
            self.assertEqual(state, DOWN)
            self.assertLessEqual(abs(gx-want[0])+abs(gy-want[1]), 8, (x, y, gx, gy))
            self.assertEqual([f[1] for f in got[1]['fingers']], [UP])

    def test_pinch(self):
        frames = [({0: (1400-20*i, 900), 3: (1600+20*i, 900)}, 0) for i in range(30)]+[({0: None, 3: None}, 0)]
        _, got = self.play(*frames)
        self.assertEqual(got.pop()["fingers"], [])          # all gone, said once more
        self.assertEqual(len(got), 31)
        apart = []
        for f in got[:-1]:
            a, b = f['fingers']
            self.assertNotEqual(a[0], b[0])
            apart.append(abs(a[2]-b[2]))
        self.assertEqual(apart, sorted(apart))
        self.assertGreater(apart[-1]-apart[0], 3500)        # 1160 counts are some 40 mm
        self.assertEqual({tuple(f[0] for f in g['fingers']) for g in got}, {(got[0]['fingers'][0][0], got[0]['fingers'][1][0])}, 'a finger changed its number')
        self.assertEqual([f[1] for f in got[1]['fingers']], [MOVE, MOVE])
        self.assertEqual([f[1] for f in got[-1]['fingers']], [UP, UP])
        self.assertEqual([b['ms']-a['ms'] for a, b in zip(got, got[1:])], [10]*30)

    def test_five_fingers_and_the_button(self):
        five = {i: (400+500*i, 800) for i in range(5)}
        _, got = self.play((five, 0), (five, 1), ({i: None for i in five}, 0))
        self.assertEqual([(len(g['fingers']), g['button']) for g in got], [(5, 0), (5, 1), (5, 0), (0, 0)])

    def test_the_old_way(self):
        how, got = self.play(({0: (100, 100)}, 0), classic='1')
        self.assertEqual((how, got), ('classic', []))


if __name__ == '__main__':
    unittest.main()
