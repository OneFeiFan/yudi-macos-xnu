#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Overlay the optional single-hotspot page onto a staged FILE-9 or FILE-10 menu."""
from pathlib import Path
from xml.etree import ElementTree as ET
import argparse
import difflib

HERE=Path(__file__).resolve().parent
XML='theme/portrait_hdpi/pages/reboot.xml'


def edit(s,key,value,n=1):
    if s.count(key)!=n:
        raise ValueError('Unexpected OrangeFox anchor: '+key[:70])
    return s.replace(key,value)


def page(s):
    item='                <listitem name="macOS · 发送一份文档">'
    old=s[s.index(item):]
    old=old[:old.index('</listitem>')+len('</listitem>')]
    new=edit(edit(old,'发送一份文档','选择本次 Wi-Fi'),'>select<','>wifi_scan<')
    s=edit(s,old,new+'\n'+old)
    mark='        <page name="yudi_pick_select">'
    s=edit(s,mark,(HERE/'page.xml').read_text()+mark)
    ET.fromstring(s)
    return s


def driver(s):
    anchor='#include "yudi-once.hpp"'
    s=edit(s,anchor,anchor+'\n#include "yudi-approve.hpp"\n#include <mutex>\n#include <pthread.h>')
    key='static void flip(void)'
    s=edit(s,key,'''static bool yudi_wifi_page();
static void yudi_wifi_flipped();
static void yudi_wifi_refresh();
void yudi_wifi_cancel();
'''+key)
    s=edit(s,'if (gRecorder != -1)','if (gRecorder != -1 && !yudi_wifi_page())')
    s=edit(s,'\tgr_flip();\n}', '\tgr_flip();\n\tyudi_wifi_flipped();\n}')
    s=edit(s,'if (!Fox_Channel::CapturePendingFrameIfNeeded() &&',
           'if (!yudi_wifi_page() && !Fox_Channel::CapturePendingFrameIfNeeded() &&',2)
    # Do not send a pending screen frame or let an injected action reuse a selection.
    key='\t\tif (Fox_Remote_State::ShouldForceRender())'
    s=edit(s,key,'\t\tyudi_wifi_refresh();\n'+key)
    for statement in ['ors_command_read();','Fox_Channel::HandleInput();']:
        key='\t\t\t\t'+statement
        s=edit(s,key,'\t\t\t{\n\t\t\t\tyudi_wifi_cancel();\n'+key+'\n\t\t\t}')
    key='struct YudiRecoveryHost {'
    s=edit(s,key,(HERE/'menu.cpp.in').read_text()+'\n'+key)
    # command(false) follows release_input + release_display, including MTP.
    key='        return yudi::recovery_command(check, &code);'
    s=edit(s,key,'''        if (!yudi_wifi_menu::handoff(check)) return false;
'''+key)
    key='int GUIAction::yudiHost(std::string arg)\n{\n    YudiRecoveryHost host;'
    s=edit(s,key,key+'''
    if (arg=="wifi_scan") {
        if (simulate || !yudi_main || yudi_requested ||
            !yudi_wifi_menu::local() || !host.ready() || yudi_pick::current().committed)
            return 1;
        yudi_pick::current().clear();
        if (!yudi_wifi_menu::begin()) {
            gui_err("yudi_wifi_busy=Scan still finishing. Try again shortly.");
            return 1;
        }
        gui_changePage("yudi_wifi_review");
        if (!yudi_wifi_page()) { yudi_wifi_cancel();return 1; }
        return 0;
    }
    if (arg=="wifi_previous" || arg=="wifi_next" || arg=="wifi_accept") {
        if (!yudi_wifi_page() || simulate || !yudi_main || yudi_requested ||
            !yudi_wifi_menu::local() || !host.ready()) {
            yudi_wifi_cancel();
            return 1;
        }
        if (!yudi_wifi_menu::choose(arg)) return 1;
        if (arg!="wifi_accept") return 0;
        gr_color(0,0,0,255);
        gr_fill(0,0,gr_fb_width(),gr_fb_height());
        gr_flip();
        yudi_requested=true;
        DataManager::SetValue("tw_gui_done",1);
        return 0;
    }
    yudi_wifi_cancel();''')
    key='        if (!yudi_requested) {'
    s=edit(s,key,key+'\n            yudi_wifi_cancel();')
    key='        auto &request=yudi_pick::current();'
    return edit(s,key,'        yudi_wifi_cancel();\n'+key)


def render(s):
    key='    if (mText.compare(0,13,"YUDI_PRIVATE_")==0) {'
    if s.count(key)!=2:
        raise ValueError('Original file privacy hooks missing')
    pre,mid,post=s.split(key)
    return pre+'''    if (mText=="YUDI_WIFI_LABEL" || mText=="YUDI_WIFI_DETAIL") {
        extern std::string yudi_wifi_text(bool);
        const auto value=yudi_wifi_text(mText=="YUDI_WIFI_DETAIL");
        gr_textEx_scaleW(mRenderX,mRenderY,value.c_str(),fontResource,maxWidth,mPlacement,scaleWidth);
        return 0;
    }
'''+key+mid+'''    if (mText=="YUDI_WIFI_LABEL" || mText=="YUDI_WIFI_DETAIL") { return 0; }
'''+key+post


def focus(s):
    key='void Page::SetPageFocus(int inFocus)\n{'
    s=edit(s,key,key+'''
    extern void yudi_wifi_cancel();
    if (!inFocus && GetName()=="yudi_wifi_review") { yudi_wifi_cancel(); }''')
    key='int PageSet::SetOverlay(Page* page)\n{'
    return edit(s,key,key+'''
    extern void yudi_wifi_cancel();
    if (page && mCurrentPage && mCurrentPage->GetName()=="yudi_wifi_review") {
        yudi_wifi_cancel();
    }''')


def menu(src,out):
    old={k:(src/'gui'/k).read_text() for k in (XML,'gui.cpp','pages.cpp','text.cpp','action.cpp')}
    key='    if (PageManager::GetCurrentPage()=="yudi_pick_review" ||'
    new={XML:page(old[XML]),'gui.cpp':driver(old['gui.cpp']),
         'text.cpp':render(old['text.cpp']),'pages.cpp':focus(old['pages.cpp']),
         'action.cpp':edit(old['action.cpp'],key,'''    if (PageManager::GetCurrentPage()=="yudi_wifi_review") return 1;
'''+key)}
    with out.open('x') as f:
        for k,v in new.items():
            f.writelines(difflib.unified_diff(old[k].splitlines(True),v.splitlines(True),'a/gui/'+k,'b/gui/'+k))


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('operation',choices=('menu',))
    cli.add_argument('source',type=Path)
    cli.add_argument('output',type=Path)
    args=cli.parse_args()
    menu(args.source,args.output)
