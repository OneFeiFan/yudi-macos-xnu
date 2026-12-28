#!/usr/bin/env python3
"""FILE-11. Real file and radio ticket code, synthetic GUI, radio and boot."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest
from xml.etree import ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
GEN=runpy.run_path(str(ROOT/'tools/boot-menu/wifi/approve/combined/stage.py'))
WIFI=runpy.run_path(str(ROOT/'tests/test_fox_wifi_menu.py'))
MENU=os.environ.get('YUDI_COMBINED_MENU')
OUT=os.environ.get('YUDI_FLOW_OUT')

# Keep the real Pick/Choice code. Only probe and guest launch are substituted.
PRE=WIFI['PRE'].split('namespace yudi_approve {')[0].replace(
    'if (PageManager::page=="yudi_wifi_review")','if (PageManager::page=="yudi_wifi_review" || PageManager::page=="yudi_combined_review")').replace(
    'if(page!="yudi_pick_review")','if(page!="yudi_pick_review" && page!="yudi_combined_review")')+r'''
#define YUDI_APPROVE_TEST
static long long fake_ms=20000;
#include "yudi-approve.hpp"
namespace yudi_approve {
    static bool same=true;
    static std::atomic<bool> hold{false},started{false};
    bool identify(Source& src) {
        src={"test","3","020000000004",same?"one":"two",selected()};
        return true;
    }
    bool scan_once(const string&,string& rows) {
        started=true;
        while(hold) usleep(500);
        rows="020000000001 6161\n020000000002 6262\n";
        return true;
    }
}
'''
CHECK=r'''
using namespace yudi_wifi_menu;
static void await(Phase want){
    for (int i=0;i<2000;++i) {
        {Lock lock(guard);if(phase==want)return;}
        usleep(500);
    }
    assert(false);
}
static void no_leases(){
    assert(access("owner",F_OK)!=0 && access("work",F_OK)!=0);
    assert(access("state/allow-once",F_OK)!=0);
}
static void painted_frame(bool both=true){
    yudi_wifi_refresh();
    assert(!yudi_wifi_text(false).empty() && !yudi_wifi_text(true).empty());
    if (both) {
        assert(yudi_pick_visible());
        yudi_combined_painted("YUDI_PRIVATE_OPERATION");
        yudi_combined_painted("YUDI_PRIVATE_NAME");
        yudi_combined_painted("YUDI_PRIVATE_CODE");
    }
    yudi_wifi_flipped();
}
int main(){
    (void)TW_GUI_DONE;
    GUIAction a;
    YudiRecoveryHost host;
    auto &f=yudi_pick::current();
    auto &w=yudi_approve::current();
    auto finish=[&](){
        yudi_wifi_cancel();
        require_both=false;
        f.clear();
        gui_changePage("main");
        yudi_requested=false;
        assert(!w.committed && !f.committed && f.selected<0);
        no_leases();
    };
    auto choose_file=[&](bool receive){
        if(receive) assert(!a.yudiHost("inbox"));
        else {
            assert(!a.yudiHost("select"));
            yudi_choose_file("./Download/draft");
        }
        assert(PageManager::page=="yudi_pick_review" && f.visible());
        assert(!a.yudiHost("combined_scan"));
        assert(PageManager::page=="yudi_combined_review" && f.visible());
    };
    auto ready=[&](bool receive=false){
        choose_file(receive);
        await(Phase::ready);
        painted_frame();
    };
    auto accept=[&](){
        assert(!a.yudiHost("combined_accept"));
        assert(f.committed && w.committed && yudi_requested && require_both);
        assert(host.command(true));no_leases();
    };
    // Cancellation during a slow scan cannot repopulate an old file.
    yudi_approve::hold=true;
    choose_file(false);
    gui_changePage("main");
    assert(!f.visible() && f.selected<0);
    yudi_approve::hold=false;
    await(Phase::idle);
    finish();
    choose_file(false);await(Phase::ready);
    painted_frame(false);
    assert(a.yudiHost("combined_accept")==1 && !yudi_requested);
    finish();
    ready();assert(!a.yudiHost("combined_next"));
    assert(a.yudiHost("combined_accept")==1 && !yudi_requested);
    finish();
    for(int n=0;n<7;n++){
        ready();
        if(n==0) f.until=yudi_pick::tick()-1;
        if(n==1) fake_ms+=61000;
        if(n==2) yudi_wifi_cancel();
        if(n==3) Fox_Remote_State::capture=true;
        if(n==4) blankTimer.off=true;
        if(n==5) gRecorder=1;
        if(n==6) Fox_Remote_State::remote=true;
        yudi_wifi_refresh();
        assert(a.yudiHost("combined_accept")==1 && !yudi_requested);
        Fox_Remote_State::capture=Fox_Remote_State::remote=false;
        blankTimer.off=false;gRecorder=-1;
        finish();
    }
    ready();
    assert(a.yudiHost("pick")==1 && !yudi_requested);finish();
    ready();
    assert(f.choose("./Download/other"));
    assert(a.yudiHost("combined_accept")==1 && !yudi_requested);finish();
    ready();
    assert(rename("Download/draft","Download/old")==0);
    assert(rename("Download/other","Download/draft")==0);
    assert(a.yudiHost("combined_accept")==1 && !yudi_requested);finish();
    ready();accept();
    assert(truncate("Download/draft",0)==0);
    assert(!host.command(false) && yudi::runs==0);no_leases();finish();
    ready();accept();
    yudi_approve::same=false;
    assert(!host.command(false) && yudi::runs==0);no_leases();
    yudi_approve::same=true;finish();
    ready(true);accept();
    fake_ms+=301000;
    assert(!host.command(false) && yudi::runs==0);no_leases();finish();
    ready();accept();
    assert(!mkdir("work",0700));
    assert(!host.command(false) && yudi::runs==0);
    assert(!rmdir("work"));no_leases();finish();
    ready();accept();
    yudi_wifi_cancel();
    assert(!host.command(false) && yudi::runs==0);no_leases();finish();
    ready();accept();
    yudi::ok=false;
    assert(!host.command(false) && yudi::runs==1);no_leases();
    yudi::ok=true;finish();
    for(int n=0;n<2;n++){
        ready(n);assert(!a.yudiHost("combined_next"));painted_frame();
        assert(!a.yudiHost("combined_previous"));painted_frame();
        assert(!a.yudiHost("combined_next"));painted_frame();
        accept();assert(host.command(false));
        assert(f.listener>=0 && f.sending==!n && access("owner",F_OK)==0);
        const auto record=yudi_approve::line("state/allow-once");
        assert(record.find(" 020000000002 6262")!=std::string::npos);
        finish();
    }
    // Independent paths still work.
    assert(!a.yudiHost("inbox") && !a.yudiHost("pick"));
    assert(host.command(true) && host.command(false) && f.listener>=0);
    assert(access("state/allow-once",F_OK)!=0);finish();
    assert(!a.yudiHost("wifi_scan"));
    await(Phase::ready);painted_frame(false);
    assert(!a.yudiHost("wifi_accept") && host.command(true) && host.command(false));
    assert(f.listener<0 && access("state/allow-once",F_OK)==0);finish();
    gui_changePage("yudi_native");
    assert(!a.yudiHost("start") && host.command(true) && host.command(false));no_leases();
    assert(yudi::runs==6);
}
'''

@unittest.skipUnless(MENU and OUT,'provide the paired FILE-9 + WIFI-16 staged menu')
class Combined(unittest.TestCase):
    def test_picker_and_ticket(self):
        with tempfile.TemporaryDirectory(dir=OUT) as temp:
            work=Path(temp).resolve()
            gui=work/'gui'
            fields=('gui.cpp','pages.cpp','action.cpp','text.cpp','pick.hpp','yudi-approve.hpp',GEN['XML'])
            for name in fields:
                (gui/name).parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(Path(MENU)/'gui'/name,gui/name)
            patch=work/'combined.patch'
            GEN['menu'](work,patch)
            subprocess.run(['git','apply','--no-index','--whitespace=error',patch],cwd=work,check=True,
                           env=dict(os.environ,GIT_CEILING_DIRECTORIES=str(work.parent)))
            tree=ET.parse(gui/GEN['XML'])
            page=tree.find(".//page[@name='yudi_pick_review']")
            self.assertEqual(page.find('button/action').text,'combined_scan')
            self.assertEqual(page.find('slider/action').text,'pick')
            both=tree.find(".//page[@name='yudi_combined_review']")
            self.assertEqual([x.text for x in both.findall('button/action')],['combined_previous','combined_next'])
            self.assertEqual(both.find('slider/action').text,'combined_accept')
            self.assertEqual({k.get('key') for k in both.findall('action/touch')},{'home','back'})
            self.assertIn('yudi_combined_review',(gui/'action.cpp').read_text())
            self.assertIn('yudi_combined_painted(mText)',(gui/'text.cpp').read_text())
            self.assertIn('name!="yudi_combined_review"',(gui/'pages.cpp').read_text())
            drv=(gui/'gui.cpp').read_text()
            core=drv[drv.index('namespace yudi_wifi_menu {'):drv.index('struct YudiRecoveryHost {')]
            command=drv[drv.index('    bool command(bool check)'):drv.index('    void release_input()')]
            handlers=drv[drv.index('void yudi_discard_pick() {'):drv.index('int GUIAction::yudiStatus')]
            code=PRE+core+command.replace('bool command','bool YudiRecoveryHost::command')+handlers+CHECK
            subprocess.run(['nice','-n','15','c++','-std=c++17','-pthread','-O2','-Werror','-Wall','-Wextra',
                            '-Igui','-x','c++','-','-o','exercise'],cwd=work,check=True,text=True,input=code,
                           env=dict(os.environ,TMPDIR=temp))
            for name in ('state','runtime','Download'):
                (work/name).mkdir(mode=0o700)
            (work/'runtime/active.conf').write_text('revision=kit-'+'b'*16+'\nlauncher_sha256='+'b'*64+'\n')
            for name in ('draft','other'):
                (work/'Download'/name).write_bytes(b'synthetic')
            result=subprocess.run(['./exercise'],cwd=work,capture_output=True,timeout=12)
            self.assertEqual(result.returncode,0,result.stderr.decode())
            self.assertEqual((result.stdout,result.stderr),(b'',b''))


if __name__=='__main__':
    unittest.main()
