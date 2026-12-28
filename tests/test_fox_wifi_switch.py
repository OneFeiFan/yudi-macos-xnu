# SPDX-License-Identifier: MIT
"""Replay the ordered, foreground-only second target with synthetic names and station."""
import hashlib
from pathlib import Path
import runpy
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[1]
TEST=ROOT/'tests'
W=ROOT/'tools/boot-menu/wifi'
OUT=ROOT/'out/rec-wifi-switch'


def test_sequence():
    OUT.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT) as temporary:
        work=Path(temporary)
        folder=runpy.run_path(str(W/'switch/stage.py'))['stage'](work/'tree')
        text=(folder/'scan-run.inc').read_text()
        for marker in ('ys_begin(&job);','ys_admitted();','ys_turn(sta,',
                       'yw_once.profile && !yw_once.admitted','ys_spend(job);',
                       'yw_once.pending || yw_pair.phase!=YS_NONE'):
            if text.count(marker)!=1:
                raise ValueError('unreviewed integration '+marker)
        scan=(folder/'scan.c').read_text()
        (work/'octets.inc').write_text(scan[scan.index('static int hex('):scan.index('static int info(')])
        stub=(TEST/'fox_wifi_permit.c').read_bytes()
        if hashlib.sha256(stub).hexdigest()!='587decfd99d75cda30b120f84cde6a6a3f5b7d60e6009d317e16bd9797635e7d':
            raise ValueError('review changed WPA model')
        src=stub.decode().replace('int main(', 'int prior_suite(')
        src=src.replace('#include "permit.inc"','''static struct {char key[33];int active,closing;} yw_dhcp;
#include "permit.inc"''')
        (work/'fixture.inc').write_text(src[:src.rindex('}')]+'return 0;\n}\n')
        writer=work/'writer'
        consumer=work/'consumer'
        flags=['-O1','-Wall','-Wextra','-Werror','-fsanitize=address,undefined',
               '-fno-sanitize-recover=all','-no-pie','-I',folder]
        subprocess.run(['c++','-std=c++17',*flags,TEST/'test_fox_wifi_switch_writer.cpp',
                        '-o',writer],check=True,timeout=30)
        subprocess.run(['cc','-std=c11',*flags,'-I',work,'-I',W/'desktop',
                        '-I',W/'desktop/ui','-I',W,TEST/'test_fox_wifi_switch.c',W/'scan-client.c',
                        '-o',consumer],check=True,timeout=45)
        pipe=dict(stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
        for case in ('single','denied','loss','lease-loss','cancel','expired','radio','ifindex','unload','switch'):
            cwd=work/case
            cwd.mkdir()
            with subprocess.Popen([writer,case],cwd=cwd,**pipe) as menu:
                assert menu.stdout.readline()=='READY\n'
                try:
                    with subprocess.Popen([consumer,case],cwd=cwd/'state',**pipe) as app:
                        if case=='cancel':
                            assert app.stdout.readline()=='REVOKE\n'
                            menu.communicate('\n',timeout=5)
                        out,_=app.communicate('\n',timeout=5)
                        assert not app.returncode, case
                        if case=='switch':
                            assert 'PASS A ->' in out
                            print(out.strip())
                finally:
                    if menu.poll() is None:
                        menu.communicate('\n',timeout=5)
                    assert not menu.returncode
            print('PASS',case)


if __name__=='__main__':
    test_sequence()
