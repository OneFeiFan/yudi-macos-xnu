# SPDX-License-Identifier: MIT
"""The projected scan reader against a control socket with crowded surroundings."""
import os
from pathlib import Path
import runpy
import socket
import subprocess as sp
import tempfile
import threading
import unittest

ROOT = Path(__file__).resolve().parents[1]
NATIVE = ROOT/'tools/boot-menu/wifi/native/stage.py'
MAIN = '''
#include "scan.c"
int main(void)
{
    static struct yw_bss rows[YW_SCAN_MAX];
    struct yw_scan s;
    int r = yw_scan_open(&s, rows);
    while (!r) { struct pollfd p = {s.fd, POLLIN, 0}; if (poll(&p, 1, 5000) < 1) return 9; r = yw_scan_step(&s); }
    yw_scan_close(&s);
    printf("%d %u %u\\n", r, s.count, s.skipped);
    for (unsigned i = 0; i < s.count; i++) printf("%d %02x:%02x\\n", rows[i].dbm, rows[i].addr[4], rows[i].addr[5]);
}
'''


def answer(sock, aps):
    """wpa_supplicant 2.10's side of ATTACH, SCAN and paged BSS RANGE."""
    while True:
        try:
            command, peer = sock.recvfrom(4096)
        except OSError:
            return
        command = command.decode()
        if command == 'DETACH':
            # The scan client closes its socket without waiting for a reply.
            return
        if command == 'ATTACH':
            sock.sendto(b'OK\n', peer)
        elif command == 'SCAN':
            sock.sendto(b'OK\n', peer)
            sock.sendto(b'<3>CTRL-EVENT-SCAN-RESULTS ', peer)
        else:
            first = int(command.split('=')[1].split('-')[0])
            text, left = '', [i for i in range(first, len(aps))]
            for i in left:
                name = f'ap{i}'.encode()
                row = (f'id={i}\nbssid=02:00:00:00:{i >> 8:02x}:{i & 255:02x}\nfreq=2437\nbeacon_int=100\ncapabilities=0x0011\n'
                       f'level={aps[i]}\nie=00{len(name):02x}{name.hex()}dd80{"00"*128}\nupdate_idx=1\n')
                end = '####\n' if i == len(aps)-1 else '====\n'
                if len(text)+len(row)+5 > 8000:
                    break
                text += row+end
            sock.sendto(text.encode(), peer)


class Crowded(unittest.TestCase):
    def reader(self, aps):
        (ROOT/'out').mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=ROOT/'out') as d, tempfile.TemporaryDirectory(dir='/tmp') as short:
            wifi = runpy.run_path(str(NATIVE))['rec'](Path(d)/'tree')
            source = (wifi/'scan.c').read_text()
            self.assertEqual(source.count('/tmp/yudi-wifi/ctrl/wlan0'), 1)
            (wifi/'scan.c').write_text(source.replace('/tmp/yudi-wifi/ctrl/wlan0', short+'/s'))
            (Path(d)/'main.c').write_text(MAIN)
            sp.run(['cc', '-std=gnu11', '-O1', '-g', '-Wall', '-Wextra', '-Werror', '-Wno-format-truncation',
                    '-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-I', wifi, Path(d)/'main.c', '-o', Path(d)/'main'], check=True)
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
            sock.bind(short+'/s')
            threading.Thread(target=answer, args=(sock, aps), daemon=True).start()
            out = sp.run([Path(d)/'main'], check=True, capture_output=True, text=True, timeout=30).stdout.splitlines()
            sock.close()
        return tuple(map(int, out[0].split())), [int(l.split()[0]) for l in out[1:]], [l.split()[1] for l in out[1:]]

    def test_normal(self):
        (status, count, skipped), levels, _ = self.reader([-40, -80, -60])
        self.assertEqual((status, count, skipped, levels), (1, 3, 0, [-40, -80, -60]))

    def test_more_than_fit(self):
        # Weak ones first, the usable ones arrive when the list is full.
        aps = [-95+i % 20 for i in range(150)]+[-50+i % 9 for i in range(50)]
        (status, count, skipped), levels, addresses = self.reader(aps)
        self.assertEqual((status, count, skipped), (1, 128, 72))
        self.assertEqual(sorted(levels), sorted(aps)[72:])
        self.assertEqual(len(set(addresses)), 128)


if __name__ == '__main__':
    unittest.main()
