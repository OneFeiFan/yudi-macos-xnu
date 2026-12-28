"""Replay the host mailbox change without a running guest."""
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
W = ROOT / 'tools/boot-menu/wifi'


class RootBeforeRadio(unittest.TestCase):
    def test_first_block(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            host = runpy.run_path(str(W/'leave-stage.py'))['stage'](out/'overlay')
            main = ROOT/'source/xnulinux/xnu-ko/xnu_main.c'
            (host/'xnu_main.c').write_bytes(main.read_bytes())
            subprocess.run(['patch','-s','-p1','--batch','--fuzz=0','-i',W/'after-disk.patch'],
                           cwd=host, check=True)
            src = (host/'xnu_main.c').read_text()
            self.assertEqual(src.count('yw_media_read('), 1)
            rw = src.split('if (call == LINUX64_CALL_DISK_RW) {')[1].split('return 0;')[0]
            self.assertLess(rw.index('fki_file_rw('), rw.index('yw_media_read(q->write, q->result)'))
            # Use the real query path including its zeroing, busy returns and expiry.
            header = (host/'scan-host.h').read_text().split('static ssize_t yw_read(')[0]
            (host/'check.c').write_text(r'''
#include <assert.h>
#include <stdbool.h>
#include <string.h>
#define module_param(a,b,c)
#define READ_ONCE(a) (a)
#define WRITE_ONCE(a,b) ((a)=(b))
#define cmpxchg_acquire(a,b,c) __sync_val_compare_and_swap(a,b,c)
#define smp_store_release(a,b) (*(a)=(b))
static unsigned long now=11;
static unsigned long fki_counter(void){return now;}
struct linux64_buf_req {void *buf; unsigned long len, result;};
''' + header + r'''
static void ask(unsigned expected){
    struct yw_station_query q;
    memset(&q, 0xff, sizeof(q));
    q.radio.abi=YW_STATION_ABI;
    struct linux64_buf_req req={&q, sizeof(q),0};
    yw_host_query(&req);
    assert(req.result==YW_STATION_ABI && q.radio.status==expected);
    if(expected==YW_READY) assert(yw_same_station(&yw_air.station,&q.station));
    else assert(!q.station.addr[0] && !q.station.generation.boot);
}
int main(void){
    struct yw_station_packet p;
    rec_wifi=yw_registered=true;
    yw_air.ticket.boot=12; yw_air.lifetime=1500;
    yw_station_issue(&yw_air,&p,10);
    p.report.radio.status=YW_READY;
    p.report.radio.value.flags=YW_RADIO_ON;
    p.report.station=(struct yw_station){.generation=p.ticket,.addr={2,0,0,0,0,1}};
    assert(yw_station_publish(&yw_air,&p,11));
    ask(YW_STALE);
    yw_media_read(0,512); ask(YW_STALE);
    struct yw_radio_query q={.abi=YW_RADIO_ABI};
    struct linux64_buf_req raw={&q,sizeof(q),0};
    yw_host_query(&raw);
    assert(raw.result==YW_RADIO_ABI && q.status==YW_READY);
    yw_media_ready=false; rec_wifi_native=true;
    ask(YW_BUSY);
    yw_media_read(0,8); yw_media_read(0,8);
    yw_media_read(1,4096); yw_media_read(0,-5); yw_media_read(0,0);
    yw_media_read(0,511); ask(YW_BUSY);
    yw_media_read(0,512); ask(YW_READY);
    yw_media_read(0,-5); ask(YW_READY);
    yw_media_ready=false;
    yw_media_read(0,4096); ask(YW_READY);
    now=1510; ask(YW_STALE);
}
''')
            subprocess.run(['cc','-std=gnu11','-O2','-Werror','check.c','-o','check'],
                           cwd=host, check=True)
            subprocess.run([host/'check'],cwd=host,check=True)


if __name__ == '__main__':
    unittest.main()
