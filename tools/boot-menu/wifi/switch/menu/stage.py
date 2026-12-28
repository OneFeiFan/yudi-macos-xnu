#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Offline projection onto the selected joint OrangeFox source. Does not install a kit."""
import argparse
import difflib
import hashlib
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
from xml.etree import ElementTree as ET

HERE=Path(__file__).resolve().parent
W=HERE.parents[1]
BOOT=W.parent
ROOT=BOOT.parents[1]
XML='theme/portrait_hdpi/pages/reboot.xml'
WPA='ff5faa7f3938a4206c423a2ca4a0754d01e55a13eb09a86c242f2864c6f0b8d0'
LOCK='f4d5f105efd2eb7efdc348cf933bbedbb2bf121a4b53d958bc99b31fb9a9b9c0'
MENU={
    'objects.hpp':'f0f633b9773cb183e287138613d4cb0585e9cc99740253c579368e7a634a6d85',
    'gui.cpp':'5d7aea05c194d1eb3396ac200669fbbfa6121992fc9a106a22ff5194fb83c539',
    'action.cpp':'3455dd4fe42edc0095360574d2dc1e4090dc032328c521ec6f0abf4c5272327c',
    'text.cpp':'849b0451908e09b22c57b0eb65aa386e67ab6dd35efee46f646aa911cde25538',
    'pages.cpp':'9cdefe4c51e12ec24df2457dc0ee888ff307694028af284481cd64551ad45c7c',
    'yudi-approve.hpp':'870d280d5c56f98a923874dfe73fa572d48d25042ad7c93d3afb7b466583148b',
    'yudi-once.hpp':'c3cb4d996f58ce3aec5e57f75bd1ee8b3eab7986137dfa28048f432ebfccf7da',
    'pick.hpp':'abdd83a6f1925e40643c53b984a044e828b28b200e4a69dd46f5618972b797d3',
    XML:'ebbc02fe470178a7003d4b205dffc746945159960a4e92a5d6e0624fa716391f',
}
HANDOFF=runpy.run_path(str(HERE.parent/'stage.py'))
edit=HANDOFF['replace']


def sha(path):
    if path.is_symlink() or not path.is_file():
        raise ValueError('require a regular file '+path.name)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def desktop(network,client,exchange):
    if sha(W/'desktop/paired.lock.json')!=LOCK:
        raise ValueError('review changed desktop approval lock')
    deps=runpy.run_path(str(BOOT/'power-wake/pair.py'))
    lock=deps['desktop_pair'](network,client)
    # Compare the exact first-fetch bytes. An app name, a receipt or a
    # matching filename alone cannot enable this menu.
    expected=runpy.run_path(str(BOOT/'rec-files.py'))['finder'](client)
    if sha(exchange)!=hashlib.sha256(expected).hexdigest():
        raise ValueError('not the desktop first-fetch package')
    # A guest that forgets pre-LEAVE lists must also be paired with a
    # station that defers a scan while the old profile is being retired.
    selected = WPA
    if lock['schema'] in ('desktop-rescan-v1','desktop-family-v1'):
        selected=json.loads((HERE/'rescan.lock.json').read_bytes())['station']
    return {'KC':lock['kc_sha256'],'ZIP':sha(exchange),'WPA':selected}


def gui(s):
    hook='static bool require_both=false;'
    s=edit(s,hook,hook+'\n'+(HERE/'pair.inc').read_text())
    s=edit(s,'    if (!require_both) return !motion.linked;',
           '''    if (require_switch && (!ordered.active || phase!=Phase::confirmed ||
                           require_both || motion.linked)) return false;
    if (!require_both) return !motion.linked;''')
    s=edit(s,'static void discard() {','static void discard() {\n    ordered={};')
    s=edit(s,'    const bool ok=item.scan();','''    bool dual;
    {
        Lock lock(guard);
        if (phase==Phase::cancelled) { phase=Phase::idle; reset_frame(); return nullptr; }
        dual=ordered.active;
    }
    const auto before=dual ? yudi_approve::selected() : std::string();
    const bool matched=!dual || (!before.empty() && desktop_ready());
    const bool ok=matched && item.scan() &&
                  (!dual || (before==yudi_approve::selected() && item.hasPair()));''')
    s=edit(s,'    if (phase==Phase::cancelled || !ok || now<0 ||',
           '    ordered.unmatched=!matched;\n    if (phase==Phase::cancelled || !ok || now<0 ||')
    s=edit(s,'static bool begin() {','static bool begin(bool two=false) {')
    s=edit(s,'    phase=Phase::scanning;', '''    ordered={};
    ordered.active=two;
    phase=Phase::scanning;''')
    s=edit(s,'    if (phase==Phase::idle) return true;',
           '    if (phase==Phase::idle) return !require_switch;')
    s=edit(s,'    return item.committed && (check || item.arm());',
           '''    if (ordered.active!=require_switch) return false;
    return item.committed && (check || item.arm());''')
    s=edit(s,'static bool choose(const std::string &arg) {',
           (HERE/'choose.inc').read_text()+'''static bool choose(const std::string &arg) {
    if (in_switch()) return false;''')
    s=edit(s,'    return page=="yudi_wifi_review" ||',
           '    return page=="yudi_switch_review" || page=="yudi_wifi_review" ||')
    s=edit(s,'painted==(motion.linked?31u:3u)',
           'painted==(ordered.active?227u:motion.linked?31u:3u)')
    anchor='std::string yudi_wifi_text(bool detail) {'
    s=edit(s,anchor,(HERE/'labels.inc').read_text()+anchor)
    s=edit(s,'    if (detail) return {};','    if (detail || (ordered.active && phase==Phase::empty)) return {};')
    s=edit(s,'                      yudi::recovery_command(check, &code);',
           '                      yudi_wifi_menu::switch_command(check, &code);')
    s=edit(s,'    if (!ok && yudi_wifi_menu::require_both) yudi_wifi_cancel();',
           '    if (!ok && (yudi_wifi_menu::require_both || yudi_wifi_menu::require_switch)) yudi_wifi_cancel();')
    anchor='    const bool on_pair=PageManager::GetCurrentPage()=="yudi_combined_review";'
    s=edit(s,anchor,(HERE/'action.inc').read_text()+anchor)
    s=edit(s,'        yudi_wifi_menu::require_both=false;',
           '        yudi_wifi_menu::require_both=false;\n        yudi_wifi_menu::require_switch=false;')
    return s


def text(s):
    key='    if (mText=="YUDI_WIFI_LABEL" || mText=="YUDI_WIFI_DETAIL") {'
    a,b,c=s.split(key)
    p='    if (mText.compare(0,12,"YUDI_SWITCH_")==0) {'
    return a+p+'''
        extern std::string yudi_switch_text(const std::string &);
        const auto value=yudi_switch_text(mText);
        gr_textEx_scaleW(mRenderX,mRenderY,value.c_str(),fontResource,maxWidth,mPlacement,scaleWidth);
        return 0;
    }
'''+key+b+p+' return 0; }\n'+key+c


def theme(s):
    start=s.index('                <listitem name="macOS · 选择本次 Wi-Fi">')
    current=s[start:s.index('</listitem>',start)+len('</listitem>')]
    new=edit(edit(current,'选择本次 Wi-Fi','依次批准两个 Wi-Fi'),'>wifi_scan<','>switch_scan<')
    marker='        <page name="yudi_wifi_review">'
    result=edit(edit(s,current,current+'\n'+new),marker,(HERE/'page.xml').read_text()+marker)
    ET.fromstring(result)
    return result


def launcher(source,hashes):
    case='case "$1" in check|run) action=$1 ;; *) error arguments ;; esac'
    source=edit(source,case,'''ordered=no
case "$1" in
    check|run) action=$1 ;;
    switch-check) action=check; ordered=scan ;;
    switch-run) action=run; ordered=run ;;
    *) error arguments ;;
esac''')
    anchor='release=$r/releases/$rev\n'
    if source.index('flock -n 0 <&8')>source.index(anchor):
        raise ValueError('expected the release selection lock before handoff')
    proof=(HERE/'verify.sh.in').read_text()
    for k,digest in hashes.items():
        proof=edit(proof,'@'+k+'@',digest)
    source=edit(source,anchor,anchor+proof)
    return source


def project(menu,runner,network,client,exchange,station,output):
    if output.exists() or output.is_symlink() or ROOT/'out' not in output.resolve().parents:
        raise ValueError('use a fresh output under out/')
    output.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as path:
        work=Path(path)
        dest=work/'release'
        dest.mkdir()
        hashes=desktop(network,client,exchange)
        src={f:HANDOFF['checked'](menu/'gui'/f,h) for f,h in MENU.items()}
        parts=HANDOFF['checked'](menu/'partitions.hpp',
            '7ac07a1292c7ac1479fef2e0eee13118da172c1f4b204308e26960e00bce3752')
        (dest/'partitions.hpp').write_text(parts)
        hpp=HANDOFF['writer']()
        hpp=edit(hpp,'    bool confirmFirst() {',
                 '    bool hasPair() const { return valid() && rows.size()>1; }\n    bool confirmFirst() {')
        action=edit(src['action.cpp'],'if (PageManager::GetCurrentPage()=="yudi_wifi_review") return 1;',
                    'if (PageManager::GetCurrentPage()=="yudi_switch_review" || PageManager::GetCurrentPage()=="yudi_wifi_review") return 1;')
        pages=edit(src['pages.cpp'],'(GetName()=="yudi_wifi_review" ||',
                   '(GetName()=="yudi_switch_review" || GetName()=="yudi_wifi_review" ||')
        pages=edit(pages,'(mCurrentPage->GetName()=="yudi_wifi_review" ||',
                   '(mCurrentPage->GetName()=="yudi_switch_review" || mCurrentPage->GetName()=="yudi_wifi_review" ||')
        view={**src,XML:theme(src[XML]),'gui.cpp':gui(src['gui.cpp']),'text.cpp':text(src['text.cpp']),
              'pages.cpp':pages,'action.cpp':action,'yudi-approve.hpp':hpp}
        with (dest/'menu.patch').open('x') as delta:
            for f,v in view.items():
                p=dest/'gui'/f
                p.parent.mkdir(parents=True,exist_ok=True)
                p.write_text(v)
                delta.writelines(difflib.unified_diff(src[f].splitlines(True),v.splitlines(True),
                                                      'a/gui/'+f,'b/gui/'+f))
        radio=dest/'rec-wifi/wpa_supplicant'
        radio.parent.mkdir()
        if station.is_file():
            shutil.copyfile(station,radio)
        else:
            stage = HANDOFF['stage'] if hashes['WPA']==WPA else runpy.run_path(
                str(HERE.parent/'drain/stage.py'))['stage']
            tree=stage(work/'tree')
            lease=runpy.run_path(str(W/'lease/stage.py'))
            elf,_=lease['compile_station'](work,station,tree)
            shutil.copyfile(elf,radio)
        if sha(radio)!=hashes['WPA']:
            raise ValueError('unpaired dual-approval station')
        radio.chmod(0o755)
        path=dest/'system/bin'
        path.mkdir(parents=True)
        script=path/'yudi-recovery.sh'
        script.write_text(launcher(runner.read_text(),hashes))
        script.chmod(0o755)
        subprocess.run(['sh','-n',script],check=True)
        bundle=path/'yudi-files/Yudi-Exchange.zip'
        bundle.parent.mkdir()
        shutil.copyfile(exchange,bundle)
        if sha(bundle)!=hashes['ZIP']:
            raise ValueError('first fetch changed')
        desktop_pin = sha(W/'desktop/rescan.lock.json') if (network/'switch.kc').is_file() else LOCK
        if (network/'family.json').is_file():
            desktop_pin = sha(W/'desktop/family.lock.json')
        info=dict(inputs=MENU,runner=sha(runner),desktop=desktop_pin,checks=hashes,
                  files={str(p.relative_to(dest)):sha(p) for p in dest.rglob('*') if p.is_file()},
                  deployed=False)
        (dest/'switch.json').write_text(json.dumps(info,sort_keys=True,indent=2)+'\n')
        dest.rename(output)
        print('Projected dual-choice menu and launch checks',hashes)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for arg in ('menu','runner','network','client','exchange','station','output'):
        parser.add_argument(arg,type=Path)
    a=parser.parse_args()
    project(**{k:v.resolve() for k,v in vars(a).items()})
