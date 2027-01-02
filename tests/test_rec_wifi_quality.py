# SPDX-License-Identifier: MIT
"""Signal and rate of the link: when REC asks its driver, and what may cross."""
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECK = r'''
#include <assert.h>
#include <stdint.h>
#include <string.h>
#include "scan-abi.h"
typedef uint8_t u8;
#define ETH_ALEN 6
struct os_reltime { long sec, usec; };
static struct os_reltime clock_ = {100, 0};
static void os_get_reltime(struct os_reltime *t) { *t = clock_; }
static void os_reltime_sub(const struct os_reltime *a, const struct os_reltime *b, struct os_reltime *r) { r->sec = a->sec - b->sec; r->usec = 0; }
struct wpa_supplicant { u8 bssid[6]; };
struct wpa_signal_info { int current_signal, current_txrate; };
static int asked, fails, signal_ = -57, rate = 866700;
static int wpa_drv_signal_poll(struct wpa_supplicant *s, struct wpa_signal_info *si)
{
    (void)s; asked++;
    if (fails) return -1;
    memset(si, 0, sizeof *si); si->current_signal = signal_; si->current_txrate = rate;
    return 0;
}
//QUALITY
static struct wpa_supplicant sta = {{2, 0, 0, 0, 1, 0}};
static struct yw_radio look(void)
{
    struct yw_radio v = {YW_RADIO_ON | YW_RADIO_ASSOC, 0, 0};
    yw_quality(&sta, &v);
    assert(yw_radio_valid(&v));
    return v;
}
int main(void)
{
    struct yw_radio v = look();
    assert(asked == 1 && v.dbm == -57 && (v.flags & YW_RADIO_SIGNAL) && YW_RADIO_MBPS(v.flags) == 866);
    /* The report goes out four times a second, the question does not. */
    signal_ = -70; clock_.sec += 2; v = look();
    assert(asked == 1 && v.dbm == -57);
    clock_.sec += 1; v = look();
    assert(asked == 2 && v.dbm == -70);
    /* Another access point is another link. */
    sta.bssid[5] = 1; signal_ = -44; v = look();
    assert(asked == 3 && v.dbm == -44);
    /* Nothing known is nothing said, not an old value. */
    fails = 1; clock_.sec += 3; v = look();
    assert(asked == 4 && v.flags == (YW_RADIO_ON | YW_RADIO_ASSOC) && !v.dbm);
    look(); assert(asked == 4);
    fails = 0; signal_ = 0; rate = 0; clock_.sec += 3; v = look();
    assert(v.flags == (YW_RADIO_ON | YW_RADIO_ASSOC));
    signal_ = -50; rate = 2000000000; clock_.sec += 3; v = look();
    assert(v.dbm == -50 && !YW_RADIO_MBPS(v.flags));
    /* A rate without a link is refused on the way in and out. */
    v = (struct yw_radio){YW_RADIO_ON | 54u << 16, 0, 0};
    assert(!yw_radio_valid(&v));
    v.flags |= YW_RADIO_ASSOC; assert(yw_radio_valid(&v));
    v.flags |= 0x10; assert(!yw_radio_valid(&v));
    return 0;
}
'''


@unittest.skipUnless(shutil.which('gcc') and shutil.which('patch'), 'needs gcc and patch')
class Quality(unittest.TestCase):
    def test_rec(self):
        stage = runpy.run_path(str(ROOT/'tools/boot-menu/wifi/native/stage.py'))
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out') as d:
            d = Path(d)
            wifi = Path(stage['rec'](d/'rec'))
            run = next(p for p in [wifi/'scan-run.inc', *wifi.rglob('scan-run.inc')] if p.exists())
            text = run.read_text()
            at = text.index('static void yw_quality(')
            (d/'check.c').write_text(CHECK.replace('//QUALITY', text[at:text.index('\n}\n', at)+3]))
            sp.run(['gcc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-fsanitize=address,undefined', '-I', run.parent, d/'check.c', '-o', d/'check'], check=True)
            sp.run([d/'check'], check=True)


if __name__ == '__main__':
    unittest.main()
