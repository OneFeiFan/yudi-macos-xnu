# SPDX-License-Identifier: MIT
"""Replay REC authorisation with synthetic station, sysfs and BSS in a private directory."""
import argparse
import json
from pathlib import Path
import runpy
import subprocess
import tempfile

ROOT=Path(__file__).resolve().parents[1]
W=ROOT/'tools/boot-menu/wifi'
D=W/'approve/producer'
OUT=ROOT/'out/rec-wifi-permit'


def exercise_menu(work,exe):
    # Use the actual menu writer, including its locked open file description.
    writer=work/'choice'
    subprocess.run(['c++','-std=c++17','-I',W/'approve',ROOT/'tests/fox_wifi_choice.cpp',
                    '-o',writer],check=True)
    options=dict(stdin=subprocess.PIPE,stdout=subprocess.PIPE,text=True)
    for mode in ('live','cancel'):
        directory=work/mode
        directory.mkdir()
        with subprocess.Popen([writer,'live'],cwd=directory,**options) as menu:
            if menu.stdout.readline()!='READY\n':
                raise AssertionError('no menu approval')
            with subprocess.Popen([exe,mode],cwd=directory/'state',**options) as producer:
                if producer.stdout.readline()!='CLAIMED\n':
                    raise AssertionError('WPA did not consume approval')
                if mode=='cancel':
                    menu.communicate('\n',timeout=5)
                producer.communicate('\n',timeout=5)
                if producer.returncode:
                    raise AssertionError('wrong JOIN outcome '+mode)
                if mode=='live':
                    menu.communicate('\n',timeout=5)
                if menu.returncode:
                    raise AssertionError('failed to clear menu authorisation')
        print('PASS genuine menu -> WPA',mode)


def replay(station=None, receipt=None, menu_only=False):
    OUT.mkdir(parents=True,exist_ok=True)
    lease=runpy.run_path(str(W/'lease/stage.py'))
    authorize=runpy.run_path(str(D/'stage.py'))['apply']
    with tempfile.TemporaryDirectory(dir=OUT) as directory:
        work=Path(directory)
        folder=authorize(lease['stage'](work/'tree'))
        actual=(folder/'scan-run.inc').read_text()
        for marker in ('yw_permit_radio(sta);','yw_permit_scan(answer);',
                       'yw_permit_join(sta,&job);','yw_reap_selection(sta);'):
            if marker not in actual:
                raise ValueError('missing handler '+marker)
        scan=(folder/'scan.c').read_text()
        (work/'octets.inc').write_text(scan[scan.index('static int hex('):scan.index('static int info(')])
        exe=work/'check'
        subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-I',work,'-I',folder,'-I',D,
                        '-I',W,ROOT/'tests/fox_wifi_permit.c',W/'scan-client.c','-o',exe],check=True)
        if not menu_only:
            subprocess.run([exe],check=True,cwd=work,timeout=10)
        exercise_menu(work,exe)
        if station:
            elf,_=lease['compile_station'](work,station.resolve(),folder)
            sym=subprocess.check_output(['aarch64-linux-gnu-readelf','-hsW',elf],text=True)
            if 'yw_reap_selection' not in sym or 'AArch64' not in sym or b'allow-once\0' not in elf.read_bytes():
                raise ValueError('missing authorisation in WPA producer')
            digest=lease['sha']
            result=dict(elf=digest(elf),projected=digest(folder/'scan-run.inc'),architecture='AArch64',
                        deployed=False,inputs={f.name:digest(f) for f in D.iterdir() if f.is_file()})
            print(result)
            if receipt:
                dest=receipt.resolve()
                if OUT not in dest.parents:
                    raise ValueError('receipt must be under out/rec-wifi-permit')
                with dest.open('x') as output:
                    print(json.dumps(result,indent=2),file=output)


def test_selection():
    replay()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--menu-only',action='store_true')
    parser.add_argument('--station',type=Path)
    parser.add_argument('--receipt',type=Path)
    args=parser.parse_args()
    replay(args.station,args.receipt,args.menu_only)
