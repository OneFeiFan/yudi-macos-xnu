#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Replay the generated OrangeFox UI and hand the real lock to the approved station model."""
import argparse
import json
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import tempfile
from xml.etree import ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
TEST=ROOT/'tests'
W=ROOT/'tools/boot-menu/wifi'
S=runpy.run_path(str(W/'switch/menu/stage.py'))
OUT=ROOT/'out/rec-switch-menu'
FLAGS=['-Wall','-Wextra','-Werror','-fsanitize=address,undefined','-fno-sanitize-recover=all','-no-pie','-O1']


def gui(candidate,tmp):
    menu=candidate/'gui'
    template=ET.parse(menu/S['XML'])
    entry=template.find(".//page[@name='reboot']//listitem[@name='macOS · 依次批准两个 Wi-Fi']")
    assert [e.get('function') for e in entry.findall('action')]==['overlay','yudiHost']
    assert entry.findall('action')[-1].text=='switch_scan'
    page=template.find(".//page[@name='yudi_switch_review']")
    assert [a.text for a in page.findall('.//action[@function="yudiHost"]')]==[
        'switch_previous','switch_next','switch_confirm']
    assert {t.get('key') for t in page.findall('action/touch')}=={'home','back'}
    assert (menu/'pages.cpp').read_text().count('=="yudi_switch_review"')==2
    assert (menu/'text.cpp').read_text().count('mText.compare(0,12,"YUDI_SWITCH_")==0')==2
    prep=runpy.run_path(str(TEST/'test_fox_onboard.py'))['PRE']
    prep=prep.replace('PageManager::page=="yudi_wifi_review"',
                      'PageManager::page=="yudi_switch_review" || PageManager::page=="yudi_wifi_review"')
    prep=prep.replace('bool ok=true;',r'''bool ok=true;
    static bool matched;
    bool run_command(const char *path,const char *op,void*,int *code=nullptr) {
        (void)code;
        assert(!strcmp(path,"/system/bin/yudi-recovery.sh"));
        if (!strcmp(op,"switch-check")) return matched;
        assert(!strcmp(op,"switch-run") && !access("state/allow-once",F_OK));
        return matched;
    }''')
    prep=prep.replace('fake_ms=20000','fake_ms=130000')
    prep=prep.replace('static bool same=true;', 'static bool same=true,onlyOne=false;')
    prep=prep.replace('"test","3","020000000004"', '"00000000-0000-4000-8000-000000000001","7","021122334455"')
    prep=prep.replace(r'rows="020000000001 6161\n020000000002 6262\n";',
                      r'rows="020102030405 74657374\n"; if(!onlyOne)rows+="020102030406 74657374\n";')
    drv=(menu/'gui.cpp').read_text()
    core=drv[drv.index('namespace yudi_wifi_menu {'):drv.index('struct YudiRecoveryHost {')]
    command=drv[drv.index('    bool command(bool check)'):drv.index('    void release_input()')]
    handlers=drv[drv.index('void yudi_discard_pick() {'):drv.index('int GUIAction::yudiStatus')]
    code='#include <iostream>\n#include <fstream>\n'+prep+core+command.replace(
        'bool command','bool YudiRecoveryHost::command')+handlers+(TEST/'test_fox_wifi_switch_menu.inc').read_text()
    sp.run(['c++','-std=c++17','-pthread',*FLAGS,'-I',menu,'-x','c++','-','-o',tmp/'menu'],
           input=code,text=True,check=True,timeout=60)


def combined(candidate,tmp):
    # Same real client, slot, owner, LEAVE and approval path as the
    # station-only replay, now driven by the two rendered GUI selections.
    spec=json.loads((candidate/'switch.json').read_text())
    if spec['checks']['WPA']!=S['WPA']:
        return drain(candidate,tmp)
    folder=S['HANDOFF']['stage'](tmp/'tree')
    scan=(folder/'scan.c').read_text()
    (tmp/'octets.inc').write_text(scan[scan.index('static int hex('):scan.index('static int info(')])
    fixture=S['HANDOFF']['checked'](TEST/'fox_wifi_permit.c',
        '587decfd99d75cda30b120f84cde6a6a3f5b7d60e6009d317e16bd9797635e7d')
    src=fixture.replace('int main(', 'int prior_suite(').replace('#include "permit.inc"',
        'static struct {char key[33];int active,closing;} yw_dhcp;\n#include "permit.inc"')
    (tmp/'fixture.inc').write_text(src[:src.rindex('}')]+'return 0;\n}\n')
    sp.run(['cc','-std=c11',*FLAGS,'-I',folder,'-I',tmp,'-I',W/'desktop',
            '-I',W/'desktop/ui','-I',W,TEST/'test_fox_wifi_switch.c',W/'scan-client.c',
            '-o',tmp/'consumer'],check=True,timeout=45)
    with sp.Popen([tmp/'menu'],cwd=tmp,stdin=sp.PIPE,stdout=sp.PIPE,text=True) as menu:
        try:
            assert menu.stdout.readline()=='READY\n'
            sp.run([tmp/'consumer','switch'],check=True,cwd=tmp/'state',timeout=10)
        finally:
            menu.communicate('\n',timeout=5)
        assert menu.returncode==0
    print('PASS menu -> true locked YWA2 -> station, skipped frame, equal SSIDs, '
          'return, lock/sleep, record/remote, changed station, timeout, single and ordinary')


def drain(candidate,tmp):
    # Feed the same GUI-held lock into the actual post-LEAVE station tick.
    api=runpy.run_path(str(W/'switch/menu/release.py'))
    spec=api['projection'](candidate)
    assert spec['checks']['WPA']==api['profiles']()[1]['station']
    folder=runpy.run_path(str(W/'switch/drain/stage.py'))['stage'](tmp/'tree')
    runpy.run_path(str(TEST/'test_fox_wifi_switch_drain.py'))['fixture'](tmp,folder)
    sp.run(['cc','-std=c11',*FLAGS,'-I',folder,'-I',tmp,'-I',W/'desktop',
            '-I',W/'desktop/ui','-I',W,'-Wno-unused-parameter',TEST/'test_fox_wifi_switch_drain.c',
            W/'scan-client.c','-o',tmp/'consumer'],check=True,timeout=45)
    with sp.Popen([tmp/'menu'],cwd=tmp,stdin=sp.PIPE,stdout=sp.PIPE,text=True) as menu:
        try:
            assert menu.stdout.readline()=='READY\n'
            sp.run([tmp/'consumer','fast'],check=True,cwd=tmp/'state',timeout=10)
        finally:
            menu.communicate('\n',timeout=5)
        assert menu.returncode==0
    print('PASS projected GUI lock -> explicit LEAVE -> two temporary removal failures -> one B scan and JOIN')


def launch(candidate,network,tmp):
    # Extract the exact runtime guard only. No calls to the rest of the boot script.
    src=(candidate/'system/bin/yudi-recovery.sh').read_text()
    assert src.index('flock -n 0 <&8')<src.index('switch_require()')
    command=src[src.index('ordered=no\n'):src.index('[ "$(id -u)"')]
    gate=src[src.index('switch_require()'):src.index('[ "$(cat "$release/GRAPHICS")"')]
    guard='set -eu\nerror(){ echo "$1"; exit 23; }\n'+command+gate.replace('/tmp/yudi-wifi/allow-once','"$ticket"')
    path=tmp/'proof'
    path.write_text(guard)
    fw=tmp/'firmware'; fw.mkdir()
    radio=tmp/'rec-wifi'; radio.mkdir()
    ticket=tmp/'ticket'
    guest=network/'switch.kc' if (network/'switch.kc').is_file() else network/'kc.bin'
    shutil.copyfile(guest,fw/'kc.bin')
    shutil.copyfile(candidate/'rec-wifi/wpa_supplicant',radio/'wpa_supplicant')
    import os
    def verify(operation,expected,bin_folder=None):
        check=sp.run(['sh',path,operation],cwd=tmp,capture_output=True,text=True,timeout=15,
                     env=dict(os.environ,release=str(tmp),ticket=str(ticket),
                              bin=str(bin_folder or candidate/'system/bin')))
        assert check.returncode==(23 if expected else 0),(operation,check)
        assert check.stdout.strip()==expected,check
    verify('run','')
    verify('switch-check','')
    verify('switch-run','switch-ticket')
    ticket.write_text('YWA2 dummy\n')
    verify('run','switch-unbound')
    verify('switch-run','')
    wrong=tmp/'missing'
    verify('switch-check','switch-input',wrong)
    (radio/'wpa_supplicant').write_bytes(b'old')
    verify('switch-check','switch-input')
    shutil.copyfile(candidate/'rec-wifi/wpa_supplicant',radio/'wpa_supplicant')
    (fw/'kc.bin').write_bytes(b'base')
    verify('switch-run','switch-input')
    ticket.write_text('YWA1 dummy\n')
    verify('run','')
    print('PASS runtime checks for desktop KC, paired WPA, first-fetch ZIP, required ticket, no normal fallback')


def main(candidate,network):
    spec=json.loads((candidate/'switch.json').read_text())
    assert all(S['sha'](candidate/name)==sha for name,sha in spec['files'].items())
    OUT.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=OUT) as temporary:
        tmp=Path(temporary)
        gui(candidate,tmp)
        combined(candidate,tmp)
        launch(candidate,network,tmp)


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('candidate',type=Path)
    cli.add_argument('network',type=Path)
    args=cli.parse_args()
    main(args.candidate.resolve(),args.network.resolve())
