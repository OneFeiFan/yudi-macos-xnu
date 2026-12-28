#!/usr/bin/env python3
"""Replay the one-hotspot GUI against the staged OrangeFox UI and synthetic data."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest
from xml.etree import ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
BOOT=ROOT/'tools/boot-menu'
MENU=os.getenv('YUDI_WIFI_MENU')
WORK=os.getenv('YUDI_FLOW_OUT')
GEN=runpy.run_path(str(BOOT/'wifi/approve/menu/stage.py'))
UI=runpy.run_path(str(ROOT/'tests/test_fox_file_pick_ui.py'))

PRE=UI['PREAMBLE'].replace('void yudi_discard_pick();','''void yudi_discard_pick();
void yudi_wifi_cancel();''').replace('    if(page!=','''    if (PageManager::page=="yudi_wifi_review") yudi_wifi_cancel();
    if(page!=''').replace('struct YudiRecoveryHost {','struct YudiRecoveryHost { bool command(bool); int code=0;').replace(
'static bool CommandActive(bool){return false;}','static bool remote;static bool CommandActive(bool){return remote;}')+r"""
#include <atomic>
#include <mutex>
#include <pthread.h>
struct { bool off=false;bool isScreenOff(){return off;} } blankTimer;
struct { bool forced=false;void set_value(int){forced=true;} } gForceRender;
bool Fox_Remote_State::remote=false;
namespace yudi {
    int runs=0,checks=0;
    bool ok=true;
    bool recovery_command(bool check,int*) { if(check) checks++; else runs++; return ok; }
}
namespace yudi_approve {
    static std::atomic<bool> hold{false},started{false};
    static int grants=0,idx=-1;
    static bool success=true,arm_ok=true;
    struct Choice {
        bool committed=false;
        int at=-1;
        void clear(){committed=false;at=-1;}
        bool scan(){
            started=true;
            while(hold) usleep(1000);
            at=0;
            return success;
        }
        std::string label(){return at<0?"":at?"第二项":"合成 %var% {@key}";}
        std::string detail(){return at<0?"":at?"2/2  02:00:00:00:00:02":"1/2  02:00:00:00:00:01";}
        bool previous(){at=0;return true;}
        bool next(){at=1;return true;}
        bool confirm(){return committed=at>=0;}
        bool arm(){assert(committed);if(!arm_ok)return false;grants++;idx=at;committed=false;return true;}
    };
    Choice& current(){static Choice s;return s;}
}
"""
CHECK=r"""
using namespace yudi_wifi_menu;
static void wait_until(Phase target) {
    for (int i=0;i<1000;++i) {
        { Lock lock(guard);if (phase==target) return; }
        usleep(1000);
    }
    assert(false);
}
static void paint() {
    gForceRender.forced=false;
    yudi_wifi_refresh();
    assert(gForceRender.forced);
    assert(!yudi_wifi_text(false).empty() && !yudi_wifi_text(true).empty());
    yudi_wifi_flipped();
}
int main() {
    (void)TW_GUI_DONE;
    GUIAction a;
    YudiRecoveryHost host;
    auto begin=[&]{
        gui_changePage("main");
        assert(!a.yudiHost("wifi_scan"));
        wait_until(Phase::ready);
        paint();
    };
    auto finish=[&]{
        yudi_wifi_cancel();yudi_requested=false;gui_changePage("main");
    };
    using namespace yudi_approve;
    hold=true;
    assert(!a.yudiHost("wifi_scan"));
    for (int i=0;i<1000 && !started;++i) usleep(1000);
    assert(started && yudi_wifi_text(true).empty());
    gui_changePage("main");
    assert(a.yudiHost("wifi_scan")==1);
    hold=false;
    wait_until(Phase::idle);
    assert(!yudi_requested && current().at==-1);
    success=false;
    assert(!a.yudiHost("wifi_scan"));
    wait_until(Phase::empty);
    assert(a.yudiHost("wifi_accept")==1 && !yudi_requested);
    success=true;
    begin();
    assert(yudi_wifi_text(false)=="合成 %var% {@key}");
    assert(!a.yudiHost("wifi_next"));
    assert(a.yudiHost("wifi_accept")==1 && !yudi_requested);
    assert(yudi_wifi_text(true)=="2/2  02:00:00:00:00:02");
    yudi_wifi_flipped();
    assert(a.yudiHost("wifi_accept")==1 && !yudi_requested);
    paint();
    assert(!a.yudiHost("wifi_previous"));paint();
    assert(!a.yudiHost("wifi_next"));paint();
    assert(!a.yudiHost("wifi_accept") && yudi_requested && current().committed);
    assert(host.command(true) && !grants && !yudi::runs);
    assert(host.command(false) && grants==1 && idx==1 && yudi::runs==1);
    assert(!host.command(false));
    finish();
    begin();arm_ok=false;
    assert(!a.yudiHost("wifi_accept"));
    assert(!host.command(false) && yudi::runs==1);
    finish();arm_ok=true;
    begin();
    {Lock lock(guard);expires=yudi_pick::tick()-1;}
    yudi_wifi_refresh();
    assert(yudi_wifi_text(true).empty() && a.yudiHost("wifi_accept")==1);
    for (int i=0;i<5;++i) {
        begin();
        if(i==0)Fox_Remote_State::remote=true;
        if(i==1)Fox_Remote_State::capture=true;
        if(i==2)gRecorder=50;
        if(i==3)blankTimer.off=true;
        if(i==4)yudi_wifi_cancel();
        yudi_wifi_refresh();
        assert(yudi_wifi_text(true).empty());
        Fox_Remote_State::capture=Fox_Remote_State::remote=false;
        gRecorder=-1;blankTimer.off=false;
        assert(a.yudiHost("wifi_accept")==1 && !yudi_requested && !current().committed);
    }
    gui_changePage("yudi_native");
    assert(!a.yudiHost("start") && host.command(true) && host.command(false));
    assert(grants==1 && yudi::runs==2);
}
"""

@unittest.skipUnless(MENU and WORK,'requires FILE-9 menu and private output')
class WifiMenu(unittest.TestCase):
    def replay(self,first):
        with tempfile.TemporaryDirectory(dir=WORK) as temp:
            dest=Path(temp).resolve()
            gui=dest/'gui'
            for rel in ('gui.cpp','text.cpp','action.cpp','pages.cpp','pick.hpp',GEN['XML']):
                (gui/rel).parent.mkdir(parents=True,exist_ok=True)
                shutil.copyfile(Path(MENU)/'gui'/rel,gui/rel)
            if first:
                fn=runpy.run_path(str(BOOT/'files/first/stage.py'))['menu']
                self.apply(fn,dest,'first')
            self.apply(GEN['menu'],dest,'wifi')
            page=ET.parse(gui/GEN['XML'])
            actions=[a.text for a in page.findall(".//page[@name='reboot']//action[@function='yudiHost']")]
            self.assertEqual(actions,(['first'] if first else [])+['wifi_scan','select','inbox'])
            body=page.find(".//page[@name='yudi_wifi_review']")
            self.assertEqual([a.text for a in body.findall('button/action')],['wifi_previous','wifi_next'])
            self.assertEqual(body.find('slider/action').text,'wifi_accept')
            self.assertEqual({a.get('key') for a in body.findall('action/touch')},{'home','back'})
            drv=(gui/'gui.cpp').read_text()
            self.assertIn('#include "yudi-approve.hpp"',drv)
            self.assertEqual(drv.count('!yudi_wifi_page() && !Fox_Channel::CapturePendingFrameIfNeeded()'),2)
            self.assertIn('yudi_wifi_cancel();\n        auto &request=yudi_pick::current();',drv)
            self.assertEqual((gui/'pages.cpp').read_text().count('extern void yudi_wifi_cancel()'),2)
            self.assertIn('if (PageManager::GetCurrentPage()=="yudi_wifi_review") return 1;', (gui/'action.cpp').read_text())
            core=drv[drv.index('namespace yudi_wifi_menu {'):drv.index('struct YudiRecoveryHost {')]
            command=drv[drv.index('    bool command(bool check)'):drv.index('    void release_input()')]
            handlers=drv[drv.index('void yudi_discard_pick() {'):drv.index('int GUIAction::yudiStatus')]
            code=PRE+core+command.replace('bool command','bool YudiRecoveryHost::command')+handlers+CHECK
            subprocess.run(['nice','-n','15','c++','-std=c++17','-pthread','-O2','-Wall','-Wextra','-Werror',
                            '-Igui','-x','c++','-','-o','exercise'],check=True,input=code,text=True,
                           cwd=dest,env=dict(os.environ,TMPDIR=temp))
            result=subprocess.run(['./exercise'],cwd=dest,capture_output=True,timeout=6)
            self.assertEqual(result.returncode,0,result.stderr.decode())
            self.assertEqual((result.stdout,result.stderr),(b'',b''))

    @staticmethod
    def apply(fn,dest,name):
        out=dest/(name+'.patch')
        fn(dest,out)
        subprocess.run(['git','apply','--no-index','--whitespace=error',out],check=True,cwd=dest,
                       env=dict(os.environ,GIT_CEILING_DIRECTORIES=str(dest.parent)))

    def test_file9(self): self.replay(False)
    def test_file10(self): self.replay(True)


if __name__=='__main__':
    unittest.main()
