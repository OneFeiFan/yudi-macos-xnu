#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Project the private USB choice page into a fresh integrated OrangeFox menu."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
from shutil import copy2
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET

HERE=Path(__file__).resolve().parent
ROOT=HERE.parents[3]
LAUNCH=runpy.run_path(str(HERE.parent/'launch/build.py'))
XML=Path('theme/portrait_hdpi/pages/reboot.xml')


def digest(p):
    return sha256(p.read_bytes()).hexdigest()


def edit(s,key,repl,n=1):
    if s.count(key)!=n:
        raise ValueError('review OrangeFox anchor '+key[:64])
    return s.replace(key,repl)


def driver(s):
    mark='static bool yudi_wifi_page();'
    s=edit(s,mark,'''static bool yudi_audio_page();
static void yudi_audio_refresh();
static void yudi_audio_flipped();
void yudi_audio_cancel();
'''+mark)
    s=edit(s,'!yudi_wifi_page() && !Fox_Channel::','!yudi_audio_page() && !yudi_wifi_page() && !Fox_Channel::',2)
    s=edit(s,'gRecorder != -1 && !yudi_wifi_page()', 'gRecorder != -1 && !yudi_audio_page() && !yudi_wifi_page()')
    for name in ('flipped','refresh'):
        key='yudi_wifi_'+name+'();\n'
        key='\t'+key
        s=edit(s,key,key+'\t'+('\t' if name=='refresh' else '')+'yudi_audio_'+name+'();\n')
    for cmd in ('ors_command_read();','Fox_Channel::HandleInput();'):
        key='\t\t\t\tyudi_wifi_cancel();\n\t\t\t\t'+cmd
        s=edit(s,key,'\t\t\t\tyudi_audio_cancel();\n'+key)
    key='struct YudiRecoveryHost {'
    s=edit(s,key,'#include "yudi-audio.hpp"\n\n'+key)
    s=edit(s,'const bool ok=yudi_wifi_menu::preflight() &&',
           'const bool ok=yudi_audio::allowed() && yudi_wifi_menu::preflight() &&')
    s=edit(s,'yudi::recovery_command(check, &code);','yudi_audio::command(check, &code);')
    key='int GUIAction::yudiHost(std::string arg)\n{\n    YudiRecoveryHost host;\n'
    s=edit(s,key,key+(HERE/'action.cpp.in').read_text())
    key='        if (!yudi_requested) {\n            yudi_wifi_cancel();'
    s=edit(s,key,key+'\n            yudi_audio::finish();')
    key='        yudi_wifi_menu::require_both=false;'
    return edit(s,key,'        yudi_audio::finish();\n'+key)


def page(s):
    item='                <listitem name="macOS · 选择本次 Wi-Fi">'
    old=s[s.index(item):]
    old=old[:old.index('</listitem>')+len('</listitem>')]
    # Reboot is an overlay. Once it closes, the current page can be main,
    # advanced, etc. Do not start discovery until the explicit review button.
    new=edit(edit(old,'选择本次 Wi-Fi','选择本次 USB 音频输出'),
             'function="yudiHost">wifi_scan<','function="page">yudi_audio_review<')
    s=edit(s,old,new+'\n'+old)
    mark='        <page name="yudi_wifi_review">'
    s=edit(s,mark,(HERE/'page.xml').read_text()+mark)
    ET.fromstring(s)
    return s


def text(s):
    key='    if (mText=="YUDI_WIFI_LABEL" || mText=="YUDI_WIFI_DETAIL") {'
    if s.count(key)!=2:
        raise ValueError('unexpected text handling')
    a,b,c=s.split(key)
    tag=key.replace('YUDI_WIFI','YUDI_AUDIO')
    return a+tag+'''
        extern std::string yudi_audio_text(bool);
        const auto value=yudi_audio_text(mText=="YUDI_AUDIO_DETAIL");
        gr_textEx_scaleW(mRenderX,mRenderY,value.c_str(),fontResource,maxWidth,mPlacement,scaleWidth);
        return 0;
    }
'''+key+b+tag+' return 0; }\n'+key+c


def focus(s):
    key='void Page::SetPageFocus(int inFocus)\n{'
    s=edit(s,key,key+'''
    extern void yudi_audio_cancel();
    if (!inFocus && GetName()=="yudi_audio_review") yudi_audio_cancel();''')
    key='int PageSet::SetOverlay(Page* page)\n{'
    return edit(s,key,key+'''
    extern void yudi_audio_cancel();
    if (page && mCurrentPage && mCurrentPage->GetName()=="yudi_audio_review") yudi_audio_cancel();''')


def action(s):
    key='    if (PageManager::GetCurrentPage()=="yudi_wifi_review") return 1;'
    return edit(s,key,key.replace('wifi','audio')+'\n'+key)


def bp(s):
    return edit(s,'    srcs: [\n        "gui.cpp",','''    local_include_dirs: ["yudi-usb/vendor/anland/common"],
    srcs: [
        "yudi-usb/tools/boot-menu/audio-work/launch/local.c",
        "yudi-usb/vendor/anland/common/socket_utils.c",
        "gui.cpp",''')


def project(menu,out,android=None):
    menu,out=menu.resolve(),out.resolve()
    if out.exists() or ROOT/'out' not in out.parents or out.is_relative_to(menu):
        raise ValueError('choose a fresh directory under out/, separate from the input')
    out.parent.mkdir(exist_ok=True,parents=True,mode=0o700)
    with TemporaryDirectory(dir=out.parent) as td:
        temp=Path(td)
        result=temp/'menu'
        gui=result/'gui'
        gui.mkdir(parents=True)
        inputs={}
        changes={XML:page,Path('gui.cpp'):driver,Path('pages.cpp'):focus,
                 Path('action.cpp'):action,Path('text.cpp'):text}
        for src in [*(menu/'gui').rglob('*'),menu/'partitions.hpp']:
            if src.is_symlink():
                raise ValueError('unreviewed symlink')
            if not src.is_file(): continue
            inputs[src.relative_to(menu).as_posix()]=digest(src)
            dest=result/src.relative_to(menu)
            dest.parent.mkdir(exist_ok=True,parents=True)
            copy2(src,dest)
        for f,transform in changes.items():
            p=gui/f
            p.write_text(transform(p.read_text()))
        if android:
            blueprint=android/'bootable/recovery/gui/Android.bp'
            inputs['gui/Android.bp']=digest(blueprint)
            (gui/'Android.bp').write_text(bp(blueprint.read_text()))
        copy2(HERE/'menu.hpp',gui/'yudi-audio.hpp')
        # Reuse only pinned AUDIO-14 source inputs. No GNU static library is
        # embedded into Android. Both .c files build as C against Bionic.
        base=temp/'owner'
        original=LAUNCH['stage'](base)
        for file in original['inputs']:
            path=Path(file)
            if path.suffix not in ('.c','.h'): continue
            dst=gui/'yudi-usb'/path
            dst.parent.mkdir(exist_ok=True,parents=True)
            copy2(base/path,dst)
        copy2(base/LAUNCH['SHELL'],result/'yudi-recovery-audio.sh')
        gen={f.name:digest(f) for f in HERE.iterdir() if f.is_file()}
        outputs={str(p.relative_to(result)):digest(p) for p in result.rglob('*') if p.is_file()}
        meta=dict(inputs=inputs,launcher=original,generator=gen,files=outputs,stage='offline only')
        (result/'audio-menu.json').write_text(json.dumps(meta,sort_keys=True,indent=2)+'\n')
        result.rename(out)
        return meta


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('menu',type=Path)
    cli.add_argument('output',type=Path)
    cli.add_argument('--android',type=Path)
    args=cli.parse_args()
    rec=project(args.menu,args.output,args.android)
    print('Projected',len(rec['files']),'files. Owner',rec['launcher']['script'])
