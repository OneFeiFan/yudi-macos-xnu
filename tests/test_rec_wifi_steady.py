# SPDX-License-Identifier: MIT
"""The station's state between REC and XNU when reports come late or not at all."""
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CHECK = r'''
#include <assert.h>
#include <string.h>
#include "scan-slot.h"
static struct yw_radio_slot s;
static struct yw_station_query q;
static const unsigned char mac[6] = {2, 0, 0, 0, 9, 9};
static unsigned look(unsigned long now) { yw_station_readback(&s, &q, now); return q.radio.status; }
/* REC's side: what yw_station_sample() answers, with the identity it had before. */
static int answer(struct yw_station_packet *p, struct yw_key id, int on, unsigned long now)
{
    p->report.radio.status = YW_READY;
    memset(&p->report.station, 0, sizeof p->report.station);
    if (on) {
        p->report.radio.value.flags = YW_RADIO_ON;
        memcpy(p->report.station.addr, mac, 6);
        p->report.station.generation = id;
    }
    return yw_station_publish(&s, p, now);
}
int main(void)
{
    struct yw_station_packet p, late;
    s.ticket.boot = 77;
    s.lifetime = 1500;
    yw_station_issue(&s, &p, 1000);
    assert(look(1001) == YW_BUSY);                       /* nothing known yet */
    const struct yw_key first = p.ticket;
    assert(answer(&p, first, 1, 1002) && look(1003) == YW_READY);
    /* The report under way is no gap, and a lost one is none either. */
    yw_station_issue(&s, &late, 1500);
    assert(look(1501) == YW_READY && yw_same(q.station.generation, first));
    yw_station_issue(&s, &p, 2000);
    assert(look(2400) == YW_READY && yw_same(p.report.station.generation, first));
    assert(!answer(&late, first, 1, 2401) && look(2402) == YW_READY);   /* an old ticket changes nothing */
    assert(answer(&p, first, 1, 2403) && look(2404) == YW_READY);
    /* Three seconds of silence end the link, not the card. */
    assert(look(2000+2999) == YW_READY && look(2000+3000) == YW_STALE);
    yw_station_issue(&s, &p, 9000);
    assert(look(9001) == YW_BUSY && !p.report.station.generation.serial);
    assert(answer(&p, first, 1, 9002) && look(9003) == YW_READY && yw_same(q.station.generation, first));
    /* Somebody else's old identity is refused. */
    yw_station_issue(&s, &p, 9500);
    struct yw_key other = first;
    other.serial += 40;
    assert(!answer(&p, other, 1, 9501) && look(9502) == YW_STALE);
    /* REC said that it stops: believed at once, without the three seconds. */
    yw_station_issue(&s, &p, 10000);
    assert(answer(&p, first, 1, 10001));
    yw_station_issue(&s, &p, 10500);
    p.report.radio.status = YW_STALE;
    assert(yw_station_publish(&s, &p, 10501) && look(10502) == YW_STALE);
    /* The radio was off in between: that is another card. */
    yw_station_issue(&s, &p, 11000);
    assert(answer(&p, first, 0, 11001));
    yw_station_issue(&s, &p, 11500);
    assert(!answer(&p, first, 1, 11501));
    yw_station_issue(&s, &p, 12000);
    assert(answer(&p, p.ticket, 1, 12001) && look(12002) == YW_READY && !yw_same(q.station.generation, first));
    return 0;
}
'''


class Steady(unittest.TestCase):
    def test_slot(self):
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out') as d:
            d = Path(d)
            folder = runpy.run_path(str(ROOT/'tools/boot-menu/wifi/native/stage.py'))['rec'](d/'rec')
            (d/'check.c').write_text(CHECK)
            sp.run(['gcc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-g', '-fsanitize=address,undefined',
                    '-I', folder, d/'check.c', '-o', d/'check'], check=True)
            sp.run([d/'check'], check=True)


if __name__ == '__main__':
    unittest.main()
