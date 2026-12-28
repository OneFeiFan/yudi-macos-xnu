#!/usr/bin/env python3
"""Apply the opt-in menu to a fresh subset and replay its actual GUI handlers."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import xml.etree.ElementTree as ET

ROOT=Path(__file__).resolve().parents[1]
PICK=ROOT/'tools/boot-menu/files'
MENU=os.getenv("YUDI_PICK_ORANGEFOX")
SCRATCH=os.getenv("YUDI_FLOW_OUT")
PREAMBLE=r"""
#define YUDI_PICK_TEST
#include "pick.hpp"
#include <cassert>
static bool yudi_main=true,yudi_requested=false;
static int gRecorder=-1;
static void* orsout=nullptr;
static int TW_IS_DECRYPTED,TW_ACTION_BUSY,cleared;
static const char *TW_GUI_DONE="tw_gui_done";
struct PageManager {
    static std::string page;
    static std::string GetCurrentPage(){return page;}
};
std::string PageManager::page="main";
void yudi_discard_pick();
int gui_changePage(std::string page){
    if(page!="yudi_pick_review") yudi_discard_pick();
    PageManager::page=page;return 0;
}
struct DataManager {
    static int GetIntValue(int){return 1;}
    static void SetValue(const char*,const char*){}
    static void SetValue(const char*,int){}
};
struct Fox_Remote_State {
    static bool capture;
    static bool CommandActive(bool){return false;}
    static bool ScreenStreamActive(){return capture;}
};
bool Fox_Remote_State::capture=false;
struct YudiRecoveryHost {bool ready(){return !TW_ACTION_BUSY && !Fox_Remote_State::capture;}};
struct GUIAction {int simulate=0;int yudiHost(std::string);};
void gui_err(const char*) {}
void gr_color(int,int,int,int){}
void gr_fill(int,int,int,int){}
int gr_fb_width(){return 16;}
int gr_fb_height(){return 16;}
void gr_flip(){cleared++;}
"""
REPLAY=r"""
int main() {
    GUIAction a;
    assert(!a.yudiHost("select") && PageManager::page=="yudi_pick_select");
    yudi_choose_file("./Download/draft");
    assert(PageManager::page=="yudi_pick_review" && yudi_pick_visible());
    gui_changePage("main");
    assert(!yudi_pick_visible() && !yudi_requested);
    assert(!a.yudiHost("inbox") && yudi_pick_visible());
    Fox_Remote_State::capture=true;
    assert(!yudi_pick_visible());
    Fox_Remote_State::capture=false;
    assert(!a.yudiHost("pick") && !yudi_requested);
    TW_ACTION_BUSY=1;
    assert(a.yudiHost("select")==1);
    TW_ACTION_BUSY=0;
    assert(!a.yudiHost("inbox"));
    assert(!a.yudiHost("pick") && yudi_requested && cleared==1);
    assert(yudi_pick::current().committed && !yudi_pick_visible());
    yudi_pick::current().clear();
    yudi_requested=false;
    gui_changePage("yudi_native");
    assert(!a.yudiHost("start") && yudi_requested && !yudi_pick::current().committed);
}
"""


@unittest.skipUnless(MENU and SCRATCH,"needs pinned, patched recovery and private output")
class Recovery(unittest.TestCase):
    def test_helper_permissions_listing_and_lifetime(self):
        # A pre-assembly runtime may be supplied for checking its exact modes.
        # Production ownership is root once staged in the ramdisk.
        with tempfile.TemporaryDirectory(dir=SCRATCH) as temp:
            work=Path(temp).resolve()
            src=ROOT/"tests/fox_files_pick_lifecycle.cpp"
            subprocess.run(["c++","-std=c++17","-O2","-Wall","-Wextra","-Werror",
                            "-I",PICK,src,"-o","lifecycle"],cwd=work,check=True,
                           env=dict(os.environ,TMPDIR=temp))
            args=[work/"lifecycle"]
            if os.getenv("YUDI_PICK_CHECK_USER"):
                args.append(Path(os.environ["YUDI_PICK_CHECK_USER"]).resolve())
            subprocess.run(args,cwd=work,check=True,timeout=12)

    def test_overlay_and_swipe(self):
        src=Path(MENU)
        with tempfile.TemporaryDirectory(dir=SCRATCH) as temp:
            work=Path(temp)
            subset=("gui.cpp","fileselector.cpp","text.cpp","action.cpp","pages.cpp",
                    "theme/portrait_hdpi/pages/reboot.xml","yudi-once.hpp")
            for name in subset:
                (work/'gui'/name).parent.mkdir(exist_ok=True,parents=True)
                shutil.copyfile(src/'gui'/name,work/'gui'/name)
            subprocess.run(["python3","-B",PICK/"pick-ui.py",src,work/"fox.patch"],check=True)
            subprocess.run(["git","apply","--no-index","--whitespace=error","fox.patch"],
                           cwd=work,check=True,env=dict(os.environ,GIT_CEILING_DIRECTORIES=str(work.parent)))
            tree=ET.parse(work/"gui"/subset[5])
            self.assertEqual([v.text for v in tree.findall(".//page[@name='reboot']//action[@function='yudiHost']")],
                             ["select","inbox"])
            self.assertEqual(tree.find(".//page[@name='yudi_pick_review']/slider/action").text,"pick")
            self.assertEqual(tree.find(".//page[@name='yudi_pick_select']//filter").get("folders"),"0")
            gui=(work/"gui/gui.cpp").read_text()
            selected=gui[gui.index("void yudi_discard_pick() {"):gui.index("int GUIAction::yudiStatus")]
            (work/"Download").mkdir()
            (work/"Download/draft").write_bytes(b"mock")
            subprocess.run(["c++","-std=c++17","-O2","-Igui","-x","c++","-","-o","entry"],
                           input=PREAMBLE+selected+REPLAY,text=True,cwd=work,check=True,
                           env=dict(os.environ,TMPDIR=temp))
            subprocess.run(["./entry"],cwd=work,check=True,timeout=5)


if __name__=="__main__":
    unittest.main()
