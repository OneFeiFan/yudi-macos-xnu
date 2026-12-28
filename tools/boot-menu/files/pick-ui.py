#!/usr/bin/env python3
"""Generate an opt-in overlay after the pinned OrangeFox menu patches."""
from pathlib import Path
import difflib
import sys
from xml.etree import ElementTree as ET
from hashlib import sha256

HERE=Path(__file__).resolve().parent
XML=Path('theme/portrait_hdpi/pages/reboot.xml')


def change(s,anchor,replacement):
    if s.count(anchor)!=1:
        raise ValueError('Expected the verified yudi recovery menu')
    return s.replace(anchor,replacement)


def menu(s):
    anchor='\t\t\t\t<listitem name="{@yudi_status}">'
    add=''
    for name,op in (('macOS · 发送一份文档','select'),('macOS · 接收一份文档','inbox')):
        add+=f'''                <listitem name="{name}">
                    <condition var1="tw_yudi_automated" op="!=" var2="1"/>
                    <condition var1="tw_back" op="!=" var2="fastboot"/>
                    <icon res="android"/>
                    <action function="overlay"/>
                    <action function="yudiHost">{op}</action>
                </listitem>
'''
    s=change(s,anchor,add+anchor)
    back='''            <template name="gestures"/>
            <action><touch key="back"/><action function="page">main</action></action>
            <action><touch key="home"/><action function="page">main</action></action>
        </page>
'''
    pick='''        <page name="yudi_pick_select">
            <template name="base_ex"/>
            <text style="text_ab_title">
                <placement x="%col1_x%" y="%row1_2_y%" placement="2"/>
                <text>选择 Download 中的一份文档</text>
            </text>
            <fileselector style="fileselector_s">
                <placement x="0" y="%search_files_y%" w="%fileselector_width%" h="%search_files_h%"/>
                <sort name="tw_gui_sort_order"/>
                <icon folder="folder_icon_small" file="file_icon_small"/>
                <filter folders="0" files="1" nav="0" hidden="1"/>
                <path name="tw_yudi_download" default="/data/media/0/Download"/>
                <data name="tw_yudi_single_file"/>
            </fileselector>
'''+back
    review='''        <page name="yudi_pick_review">
            <template name="base_ex"/>
            <text style="text_ab_title">
                <placement x="%col1_x%" y="%row1_2_y%" placement="2"/>
                <text>确认本次文件交换</text>
            </text>
'''
    lines=['YUDI_PRIVATE_OPERATION','YUDI_PRIVATE_NAME','记住下方授权码。返回可取消。','YUDI_PRIVATE_CODE',
           '进入桌面后打开 Exchange.command','15 分钟内连接，传输限时 90 秒。']
    for i,line in enumerate(lines,3):
        review+=f'''            <text style="caption">
                <placement x="%col1_x%" y="%row{i}_1_y%"/>
                <text>{line}</text>
            </text>
'''
    review+='''            <text style="caption">
                <placement x="%center_x%" y="%slider_text_y%" placement="5"/>
                <text>滑动以授权一次并启动 macOS</text>
            </text>
            <slider style="slider_action">
                <placement x="%center_x%" y="%slider_y%" placement="5"/>
                <action function="yudiHost">pick</action>
            </slider>
'''+back
    s=change(s,'\t\t<page name="yudi_status">',pick+review+'\t\t<page name="yudi_status">')
    ET.fromstring(s)
    return s


def gui(s):
    s=change(s,'    bool command(bool check) { return yudi::recovery_command(check, &code); }','''    bool command(bool check) {
        auto &p=yudi_pick::current();
        if (!check && p.committed && !p.arm()) return false;
        return yudi::recovery_command(check, &code);
    }''')
    key='int GUIAction::yudiHost(std::string arg)\n{\n    YudiRecoveryHost host;'
    s=change(s,key,'''void yudi_discard_pick() {
    auto &p=yudi_pick::current();
    if (!p.committed) p.clear();
}
bool yudi_pick_visible() {
    auto &p=yudi_pick::current();
    if (p.visible() && gRecorder==-1 && !Fox_Remote_State::ScreenStreamActive() &&
        !Fox_Remote_State::CommandActive(orsout!=nullptr) &&
        DataManager::GetIntValue(TW_IS_DECRYPTED)==1) return true;
    yudi_discard_pick();
    return false;
}
void yudi_choose_file(const std::string &file) {
    YudiRecoveryHost host;
    if (!yudi_main || yudi_requested || !host.ready() ||
        PageManager::GetCurrentPage()!="yudi_pick_select" ||
        !yudi_pick::current().choose(file)) {
        yudi_discard_pick();
        gui_err("yudi_file_invalid=Choose a regular file of at most 64 MiB.");
        return;
    }
    gui_changePage("yudi_pick_review");
}

'''+key+'''
    auto &p=yudi_pick::current();
    const auto page=PageManager::GetCurrentPage();
    if (arg=="select" || arg=="inbox") {
        p.clear();
        // reboot is an overlay and its action just dismissed it.
        if (simulate || gRecorder!=-1 || !yudi_main || yudi_requested || !host.ready()) return 1;
        if (!yudi_pick::available()) {
            gui_err("yudi_file_missing=File helper missing or unreadable.");
            return 1;
        }
        if (arg=="select") {
            int dir=yudi_pick::download(yudi_pick::root);
            if (dir<0) {
                gui_err("yudi_download_unavailable=Download folder unavailable.");
                return 1;
            }
            close(dir);
            DataManager::SetValue("tw_yudi_download",yudi_pick::root);
            return gui_changePage("yudi_pick_select");
        }
        if (!p.choose("")) return 1;
        return gui_changePage("yudi_pick_review");
    }
    if (arg=="pick") {
        if (page!="yudi_pick_review" || gRecorder!=-1 || simulate || !yudi_main || yudi_requested ||
            !host.ready() || !p.confirm()) {
            p.clear();
            return gui_changePage("main");
        }
        // Erase the visible confirmation before the long preflight.
        gr_color(0,0,0,255);
        gr_fill(0,0,gr_fb_width(),gr_fb_height());
        gr_flip();
        yudi_requested=true;
        DataManager::SetValue("tw_gui_done",1);
        return 0;
    }
    p.clear();''')
    return change(s,'        blankTimer.resetTimerAndUnblank();\n    }\n}', '''        auto &request=yudi_pick::current();
        if ((request.committed || request.result!=-2) && request.result!=0)
            gui_err("yudi_file_unconfirmed=No file receipt. Check destination before retrying.");
        request.result=-2;
        request.clear();
        blankTimer.resetTimerAndUnblank();
    }
}''')


def text(s):
    # The code and selected name never become a variable, cached GUIText
    # value or log message. The ordinary page renderer overwrites on cancel.
    s='#include "pick.hpp"\nextern bool yudi_pick_visible();\n'+s
    anchor='\tint lineY = mRenderY;'
    s=change(s,anchor,'''    if (mText.compare(0,13,"YUDI_PRIVATE_")==0) {
        auto &p=yudi_pick::current();
        const bool visible=yudi_pick_visible();
        mLastValue=visible?"show":"hide";
        const char *value=!visible ? "" :
            mText=="YUDI_PRIVATE_CODE" ? p.code :
            mText=="YUDI_PRIVATE_NAME" ? p.name.c_str() :
            p.sending ? "发送到 macOS" : "安全收件箱 /data/adb/yudi-macos/file-inbox";
        gr_textEx_scaleW(mRenderX,mRenderY,value,fontResource,maxWidth,mPlacement,scaleWidth);
        return 0;
    }
'''+anchor)
    return change(s,'\tstatic int updateCounter = 3;', '''    if (mText.compare(0,13,"YUDI_PRIVATE_")==0) {
        return (mLastValue=="show")==yudi_pick_visible() ? 0 : 2;
    }
\tstatic int updateCounter = 3;''')


def patch(src,out):
    source=src/'gui'
    if (source/'yudi-once.hpp').read_bytes()!=(HERE.parent/'yudi-once.hpp').read_bytes():
        raise ValueError('Apply current yudi-once header first')
    old={path:(source/path).read_text() for path in (XML,'action.cpp','gui.cpp','yudi-once.hpp',
                                                     'fileselector.cpp','text.cpp','pages.cpp')}
    new=old.copy()
    new[XML]=menu(old[XML])
    key='int GUIAction::screenshotImpl(std::string arg __unused)\n{'
    new['action.cpp']=change(old['action.cpp'],key,key+
        '\n    if (PageManager::GetCurrentPage()=="yudi_pick_review" || PageManager::GetCurrentPage()=="yudi_pick_select") return 1;')
    new['gui.cpp']=gui(old['gui.cpp'])
    new['text.cpp']=text(old['text.cpp'])
    new['pages.cpp']=change(old['pages.cpp'],'int PageManager::ChangePage(std::string name)\n{',
        '''int PageManager::ChangePage(std::string name)
{
    extern void yudi_discard_pick();
    if (name!="yudi_pick_review") yudi_discard_pick();''')
    key='\t\t\tstd::string path = cwd + str;'
    selector='#include "pick.hpp"\n'+old['fileselector.cpp']
    selector=change(selector,'\td = opendir(folder.c_str());','''    const bool picking=mVariable=="tw_yudi_single_file";
    if (picking) {
        int fd=yudi_pick::download(folder);
        if (fd<0) return -1;
        d=fdopendir(fd);
        if (!d) { close(fd);return -1; }
    } else {
        d=opendir(folder.c_str());
    }''')
    selector=change(selector,'\t\tdata.fileName = de->d_name;', '''        data.fileName = de->d_name;
        if (picking && !yudi_pick::listable(dirfd(d),data.fileName,st)) continue;''')
    selector=change(selector,'\t\tdata.fileType = de->d_type;', '        data.fileType = picking ? DT_REG : de->d_type;')
    selector=change(selector,'\t\tstat(path.c_str(), &st);', '        if (!picking) stat(path.c_str(), &st);')
    new['fileselector.cpp']=change(selector,key,key+'''
            if (mVariable=="tw_yudi_single_file") {
                extern void yudi_choose_file(const std::string &);
                yudi_choose_file(path);
                return;
            }''')
    key='    if (pid < 0) return false;'
    new['yudi-once.hpp']='#include "pick.hpp"\n'+change(old['yudi-once.hpp'],key,key+'''
    if (!pair && !strcmp(op,"run") && yudi_pick::current().committed) {
        auto &p=yudi_pick::current();
        p.result=p.serve(pid);
        p.clear();
    }''')
    old['pick.hpp']=''
    new['pick.hpp']=(HERE/'pick.hpp').read_text()
    lines=[]
    for k,v in new.items():
        lines.extend(difflib.unified_diff(old[k].splitlines(True),v.splitlines(True),
            'a/gui/'+str(k) if old[k] else '/dev/null','b/gui/'+str(k)))
    with out.open('x') as stream:
        stream.writelines(lines)
    print("Yudi file menu overlay",sha256(out.read_bytes()).hexdigest())


if __name__=='__main__':
    patch(Path(sys.argv[1]),Path(sys.argv[2]))
