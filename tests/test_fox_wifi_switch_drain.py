# SPDX-License-Identifier: MIT
"""Replay the actual projected WPA tick, LEAVE, scan parser and decision slot offline."""
import hashlib
from pathlib import Path
import runpy
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TEST = ROOT/'tests'
W = ROOT/'tools/boot-menu/wifi'
OUT = ROOT/'out/rec-switch-drain'


def checked(src, expected):
    if hashlib.sha256(src.encode()).hexdigest() != expected:
        raise ValueError('review changed fixture or wire format')
    return src


def fixture(work, folder):
    scan = checked((folder/'scan.c').read_text(),
                   '5d61bbe07644bb7f49677d2c386127f08adf2c8472dc4d3880f2aae20cb5cdd7')
    (work/'octets.inc').write_text(scan[scan.index('static int hex('):scan.index('void yw_scan_close(')])
    stub = checked((TEST/'fox_wifi_permit.c').read_text(),
                   '587decfd99d75cda30b120f84cde6a6a3f5b7d60e6009d317e16bd9797635e7d')
    stub = stub.replace('int main(', 'int prior_suite(')
    stub = stub.replace('#include "permit.inc"', '''static struct {char key[33];int active,closing;} yw_dhcp;
#include "permit.inc"''')
    stub = stub.replace('    s->conf->ssid=NULL; return 0;', '''    ++removals;
    if (failures) { --failures;return -2; }
    s->conf->ssid=NULL; return 0;''')
    (work/'fixture.inc').write_text(stub[:stub.rindex('}')] + 'return 0;\n}\n')
    src = (TEST/'test_fox_wifi_switch.c').read_text().split('static void disconnect(')[0]
    (work/'session.inc').write_text(checked(src, 'e8cf97075e012b39f408e390169240a4c8f3300d5fe41369e3dc1bb88e3e4ea4'))
    text = (folder/'scan-run.inc').read_text()
    first = text.index('static void yw_drop(void)')
    stop = text.index('static struct yw_receipt ack;')
    start = text.index('static unsigned ys_scan_gate(' if 'ys_scan_gate(' in text
                       else 'static void yw_tick(void *ctx')
    (work/'tick.inc').write_text(text[first:stop]+text[start:text.index('static void yw_start(')])


def test_switch_drain():
    OUT.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT) as temp:
        work=Path(temp)
        common=['-O1','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',
                '-fno-sanitize-recover=all','-no-pie']
        for label, path, cases in (
                ('base', 'switch/stage.py', ('before-drain','before-busy')),
                ('candidate', 'switch/drain/stage.py', ('fast','cancel','busy','exhaust','revoke','timeout'))):
            folder=runpy.run_path(str(W/path))['stage'](work/label)
            fixture(work, folder)
            flags=common+['-I',folder,'-I',work,'-I',W/'desktop','-I',W/'desktop/ui','-I',W]
            writer=work/'writer'
            if label=='base':
                subprocess.run(['c++','-std=c++17',*flags,TEST/'test_fox_wifi_switch_writer.cpp',
                                '-o',writer],check=True,timeout=45)
            consumer=work/('client-'+label)
            subprocess.run(['cc','-std=c11',*flags,'-Wno-unused-parameter',TEST/'test_fox_wifi_switch_drain.c',
                            W/'scan-client.c','-o',consumer],check=True,timeout=45)
            for case in cases:
                cwd=work/case
                cwd.mkdir()
                pipe=dict(stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
                with subprocess.Popen([writer,case],cwd=cwd,**pipe) as menu:
                    assert menu.stdout.readline()=='READY\n'
                    try:
                        with subprocess.Popen([consumer,case],cwd=cwd/'state',**pipe) as app:
                            if case=='revoke':
                                assert app.stdout.readline()=='REVOKE\n'
                                menu.communicate('\n',timeout=5)
                            out,_=app.communicate('\n',timeout=5)
                            assert not app.returncode and out.startswith('PASS '+case), case
                            print(out.strip(),flush=True)
                    finally:
                        if menu.poll() is None:
                            menu.communicate('\n',timeout=5)
                        assert not menu.returncode


if __name__ == '__main__':
    test_switch_drain()
