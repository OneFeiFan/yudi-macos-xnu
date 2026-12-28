#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Opt-in FILE-11 overlay on the matched FILE-9 + WIFI-16 OrangeFox menu."""
import argparse
import difflib
from pathlib import Path
from xml.etree import ElementTree as ET

HERE=Path(__file__).resolve().parent
XML='theme/portrait_hdpi/pages/reboot.xml'


def edit(s,key,value,n=1):
    if s.count(key)!=n:
        raise ValueError('Unexpected joint menu input: '+key[:72])
    return s.replace(key,value)


def page(s):
    start='        <page name="yudi_pick_review">'
    begin=s.index(start)
    end=s.index('</page>',begin)
    review=s[begin:end]
    for src,dst in [(4,'3_2'),(5,'4_1'),(6,'4_2'),(7,'5_1'),(8,'5_2')]:
        review=edit(review,f'%row{src}_1_y%',f'%row{dst}_y%')
    anchor='''            <text style="caption">
                <placement x="%center_x%" y="%slider_text_y%" placement="5"/>'''
    review=edit(review,anchor,'''            <text style="caption">
                <placement x="%col1_x%" y="%row7_1_y%"/>
                <text>同时选择一个开放 Wi-Fi ›</text>
            </text>
            <button style="menu_btn">
                <placement x="%gl_text_x%" y="%row7_1_y%" w="%input_w%" h="%mb_h_hide%"/>
                <action function="yudiHost">combined_scan</action>
            </button>
'''+anchor)
    review=edit(review,'滑动以授权一次并启动 macOS','滑动仅授权本次文件交换并启动 macOS')
    s=s[:begin]+(HERE/'page.xml').read_text()+review+s[end:]
    ET.fromstring(s)
    return s


def driver(s):
    key='static void discard() {'
    s=edit(s,key,(HERE/'combined.cpp.in').read_text()+key+'''
    if (motion.linked) {
        yudi_pick::current().clear();
        motion={};
    }''')
    key='static bool yudi_wifi_page() {\n    return PageManager::GetCurrentPage()=="yudi_wifi_review";'
    s=edit(s,key,'''static bool yudi_wifi_page() {
    const auto page=PageManager::GetCurrentPage();
    return page=="yudi_wifi_review" || page=="yudi_combined_review" || page=="yudi_pick_review";''')
    s=edit(s,'if (!safe || expired()) discard();','if (!safe || expired() || invalid()) discard();',2)
    s=edit(s,'if (phase==Phase::ready && painted==3 && !expired()) shown=true;',
           'if (phase==Phase::ready && painted==(motion.linked?31u:3u) && !expired() && !invalid()) shown=true;')
    key='std::string yudi_wifi_text(bool detail) {'
    s=edit(s,key,'''void yudi_combined_painted(const std::string &field) {
    using namespace yudi_wifi_menu;
    if (PageManager::GetCurrentPage()!="yudi_combined_review") return;
    Lock lock(guard);
    if (phase!=Phase::ready || !motion.linked) return;
    if (field=="YUDI_PRIVATE_OPERATION") painted|=4;
    if (field=="YUDI_PRIVATE_NAME") painted|=8;
    if (field=="YUDI_PRIVATE_CODE") painted|=16;
}
'''+key)
    # No launch on a split or cancelled ticket, even between preflight and
    # the real display handoff. Tear down both resources on a partial arm.
    s=edit(s,'''        if (!check && p.committed && !p.arm()) return false;
        if (!yudi_wifi_menu::handoff(check)) return false;
        return yudi::recovery_command(check, &code);''','''        const bool ok=yudi_wifi_menu::preflight() &&
                      (check || !p.committed || p.arm()) &&
                      yudi_wifi_menu::handoff(check) &&
                      yudi::recovery_command(check, &code);
        if (!ok && yudi_wifi_menu::require_both) yudi_wifi_cancel();
        return ok;''')
    anchor='    if (arg=="wifi_scan") {'
    s=edit(s,anchor,'''    const bool on_pair=PageManager::GetCurrentPage()=="yudi_combined_review";
    if (on_pair || arg.compare(0,9,"combined_")==0) {
        auto &file=yudi_pick::current();
        auto abandon=[&]() {
            yudi_wifi_cancel();
            if (!file.committed) file.clear();
            gui_changePage("main");
            return 1;
        };
        if (simulate || !yudi_main || yudi_requested || !yudi_wifi_menu::local() ||
            !host.ready() || !file.visible()) return abandon();
        if (arg=="combined_scan") {
            if (PageManager::GetCurrentPage()!="yudi_pick_review" ||
                !yudi_wifi_menu::begin() || !yudi_wifi_menu::attach()) return abandon();
            gui_changePage("yudi_combined_review");
            if (PageManager::GetCurrentPage()!="yudi_combined_review") return abandon();
            return 0;
        }
        if (!on_pair || !yudi_wifi_menu::selected() ||
            (arg!="combined_accept" && arg!="combined_next" && arg!="combined_previous"))
            return abandon();
        if (!yudi_wifi_menu::choose("wifi_"+arg.substr(9))) return abandon();
        if (arg!="combined_accept") return 0;
        if (!yudi_wifi_menu::join()) return abandon();
        gr_color(0,0,0,255);
        gr_fill(0,0,gr_fb_width(),gr_fb_height());
        gr_flip();
        yudi_requested=true;
        DataManager::SetValue("tw_gui_done",1);
        return 0;
    }
'''+anchor)
    s=edit(s,'if (!yudi_wifi_page() || simulate || !yudi_main || yudi_requested ||',
           'if (PageManager::GetCurrentPage()!="yudi_wifi_review" || simulate || !yudi_main || yudi_requested ||')
    s=edit(s,'''        yudi_wifi_cancel();
        auto &request=yudi_pick::current();''','''        yudi_wifi_cancel();
        yudi_wifi_menu::require_both=false;
        auto &request=yudi_pick::current();''')
    return s


def focus(s):
    s=edit(s,'if (!inFocus && GetName()=="yudi_wifi_review")',
           'if (!inFocus && (GetName()=="yudi_wifi_review" || GetName()=="yudi_combined_review"))')
    s=edit(s,'if (page && mCurrentPage && mCurrentPage->GetName()=="yudi_wifi_review") {',
           '''if (page && mCurrentPage && (mCurrentPage->GetName()=="yudi_wifi_review" ||
        mCurrentPage->GetName()=="yudi_combined_review")) {''')
    return edit(s,'if (name!="yudi_pick_review") yudi_discard_pick();',
                'if (name!="yudi_pick_review" && name!="yudi_combined_review") yudi_discard_pick();')


def render(s):
    key='        gr_textEx_scaleW(mRenderX,mRenderY,value,fontResource,maxWidth,mPlacement,scaleWidth);'
    return edit(s,key,key+'''
        if (visible) {
            extern void yudi_combined_painted(const std::string &);
            yudi_combined_painted(mText);
        }''')


def menu(src,out):
    gui=src/'gui'
    old={k:(gui/k).read_text() for k in (XML,'gui.cpp','action.cpp','pages.cpp','text.cpp')}
    # FILE-10 has a separate console instruction and a different file source.
    # Do not expose combined selection for it without a dedicated review.
    if 'YUDI_PRIVATE_HELP' in old[XML]:
        raise ValueError('Apply to FILE-9 + WIFI-16, before any first-fetch variant')
    key='    if (PageManager::GetCurrentPage()=="yudi_wifi_review") return 1;'
    new={XML:page(old[XML]),'gui.cpp':driver(old['gui.cpp']),
         'text.cpp':render(old['text.cpp']),'pages.cpp':focus(old['pages.cpp']),
         'action.cpp':edit(old['action.cpp'],key,'''    if (PageManager::GetCurrentPage()=="yudi_combined_review") { return 1; }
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
