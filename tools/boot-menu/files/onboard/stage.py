#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Add the read-only first fetch to the paired FILE-11 OrangeFox tree."""
import argparse
import difflib
from pathlib import Path
import runpy
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE.parent / 'first/stage.py'))
XML = BASE['XML']


def edit(s, anchor, replacement):
    if s.count(anchor) != 1:
        raise ValueError('unmatched FILE-11 anchor: ' + anchor[:80])
    return s.replace(anchor, replacement)


def chooser(s):
    s = BASE['chooser'](s)
    s = edit(s, 'agent=lib+"/yudi-file-picked"',
             'agent=lib+(first?"/yudi-file-first":"/yudi-file-picked")')
    return edit(s,
        '        if (dir>=0 && !fstat(dir,&d) && d.st_uid==owner && !(d.st_mode&0022))',
        '''        struct stat helper{};
        if (dir>=0 && !fstat(dir,&d) && d.st_uid==owner && !(d.st_mode&0022) &&
            !fstatat(dir,"yudi-file-first",&helper,AT_SYMLINK_NOFOLLOW) &&
            S_ISREG(helper.st_mode) && helper.st_uid==owner && (helper.st_mode&07777)==0755)''')


def layout(s):
    start = '                <listitem name="macOS · 发送一份文档">'
    item = s[s.index(start):]
    item = item[:item.index('</listitem>') + len('</listitem>')]
    entry = edit(edit(item, '发送一份文档', '首次领取访达助手'), '>select<', '>onboard<')
    s = edit(s, item, entry + '\n' + item)
    anchor = '        <page name="yudi_pick_review">'
    page = s[s.index(anchor):]
    page = page[:page.index('</page>') + len('</page>')]
    page = edit(page, 'yudi_pick_review', 'yudi_onboard_review')
    page = edit(page, '确认本次文件交换', '首次领取访达助手')
    page = edit(page, 'YUDI_PRIVATE_OPERATION', '仅下载以下内置文件，不授权 Wi-Fi')
    page = edit(page, '记住下方授权码。返回可取消。', '记下本次密码，返回可取消。')
    page = edit(page, '进入桌面后打开 Exchange.command', '15 分钟内打开终端，输入以下命令')
    page = edit(page, '15 分钟内连接，传输限时 90 秒。', '两行间加空格，出现密码提示再输入密码')
    controls = page[page.index('            <text style="caption">\n                <placement x="%col1_x%" y="%row7_1_y%"'):page.index('            </button>')+len('            </button>')]
    page = edit(page, controls, '''            <text style="caption">
                <placement x="%col1_x%" y="%row6_1_y%"/>
                <text>curl -q --noproxy '*' -fu yudi -OJ</text>
            </text>
            <text style="caption">
                <placement x="%col1_x%" y="%row6_2_y%"/>
                <text>http://192.168.77.4:8080/get</text>
            </text>
            <text style="caption">
                <placement x="%col1_x%" y="%row7_1_y%"/>
                <text>保存到当前目录，同名文件不会覆盖。</text>
            </text>''')
    page = edit(page, '滑动仅授权本次文件交换并启动 macOS', '滑动领取一次并启动 macOS')
    page = edit(page, '>pick<', '>onboard_accept<')
    s = edit(s, anchor, page + '\n' + anchor)
    actions = ET.fromstring(s).findall('.//page[@name="yudi_onboard_review"]//action[@function="yudiHost"]')
    if [a.text for a in actions] != ['onboard_accept']:
        raise ValueError('unexpected first fetch actions')
    return s


BRANCH = '''    // The read-only helper has a private review. Never reuse a document
    // ticket or an earlier radio selection, even during a cancelled scan.
    const bool on_first=PageManager::GetCurrentPage()=="yudi_onboard_review";
    if (on_first || yudi_pick::current().first || arg=="onboard" || arg=="onboard_accept") {
        using namespace yudi_wifi_menu;
        auto &ticket=yudi_pick::current();
        auto abandon=[&]() {
            yudi_wifi_cancel();
            if (!ticket.committed) ticket.clear();
            gui_changePage("main");
            return 1;
        };
        if (yudi_requested || ticket.committed) return 1;
        if (simulate || !yudi_main || !local() || !host.ready()) return abandon();
        bool independent;
        {
            Lock lock(guard);
            independent=phase==Phase::idle && !motion.linked && !require_both;
        }
        if (!independent) return abandon();
        if (arg=="onboard" && !on_first && !ticket.visible() && !ticket.first) {
            if (!yudi_pick::available() || !ticket.choose_first()) {
                gui_err("yudi_onboard_missing=Read-only Finder package unavailable.");
                return abandon();
            }
            { Lock lock(guard); reset_frame(); }
            gui_changePage("yudi_onboard_review");
            if (PageManager::GetCurrentPage()!="yudi_onboard_review") return abandon();
            return 0;
        }
        if (arg!="onboard_accept" || !on_first || !ticket.first || !shown ||
            !ticket.confirm()) return abandon();
        gr_color(0,0,0,255);
        gr_fill(0,0,gr_fb_width(),gr_fb_height());
        gr_flip();
        yudi_requested=true;
        DataManager::SetValue("tw_gui_done",1);
        return 0;
    }
'''


def driver(s):
    anchor = '    const bool on_pair=PageManager::GetCurrentPage()=="yudi_combined_review";'
    s = edit(s, anchor, BRANCH+anchor)
    s = edit(s, 'void yudi_wifi_cancel() {', '''void yudi_wifi_cancel() {
    auto &ticket=yudi_pick::current();
    if (ticket.first && !ticket.committed) ticket.clear();''')
    s = edit(s, ' || page=="yudi_pick_review";',
             ' || page=="yudi_pick_review" || page=="yudi_onboard_review";')
    s = edit(s, '    if (!safe || expired() || invalid()) discard();\n    if (dirty)',
             '''    auto &ticket=yudi_pick::current();
    if (ticket.first && !ticket.committed && (!safe || !ticket.visible())) {
        ticket.clear();
        reset_frame();
    }
    if (!safe || expired() || invalid()) discard();
    if (dirty)''')
    s = edit(s, '    if (phase==Phase::ready && painted==', '''    if (phase==Phase::idle && painted==24u && yudi_pick::current().first &&
        yudi_pick::current().visible()) shown=true;
    if (phase==Phase::ready && painted==''')
    anchor = '    if (PageManager::GetCurrentPage()!="yudi_combined_review") return;'
    return edit(s, anchor, '''    if (PageManager::GetCurrentPage()=="yudi_onboard_review") {
        Lock lock(guard);
        if (field=="YUDI_PRIVATE_NAME") painted|=8;
        if (field=="YUDI_PRIVATE_CODE") painted|=16;
        return;
    }
'''+anchor)


def pages(s):
    s = edit(s, 'GetName()=="yudi_combined_review")) { yudi_wifi_cancel(); }',
             'GetName()=="yudi_combined_review" || GetName()=="yudi_onboard_review")) { yudi_wifi_cancel(); }')
    s = edit(s, 'mCurrentPage->GetName()=="yudi_combined_review")) {',
             'mCurrentPage->GetName()=="yudi_combined_review" || mCurrentPage->GetName()=="yudi_onboard_review")) {')
    return edit(s, ' && name!="yudi_combined_review") yudi_discard_pick();',
                ' && name!="yudi_combined_review" && name!="yudi_onboard_review") yudi_discard_pick();')


def action(s):
    anchor = '    if (PageManager::GetCurrentPage()=="yudi_combined_review") { return 1; }'
    return edit(s, anchor, '    if (PageManager::GetCurrentPage()=="yudi_onboard_review") { return 1; }\n'+anchor)


def menu(src, out):
    gui = src / 'gui'
    chunks = []
    for name, operation in ((XML, layout), ('pick.hpp', chooser), ('gui.cpp', driver),
                            ('action.cpp', action), ('pages.cpp', pages)):
        old = (gui / name).read_text()
        if 'yudi_onboard_review' in old:
            raise ValueError('already onboarded')
        new = operation(old)
        chunks.extend(difflib.unified_diff(old.splitlines(True), new.splitlines(True),
                                          'a/gui/'+name, 'b/gui/'+name))
    with out.open('x') as f:
        f.writelines(chunks)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('operation', choices=('menu',))
    cli.add_argument('source', type=Path)
    cli.add_argument('output', type=Path)
    args = cli.parse_args()
    menu(args.source, args.output)
