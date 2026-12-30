#!/usr/bin/env python3
"""FILE-12. Replay the new page, kit installation, local transfer and revocation."""
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT/'tools/boot-menu/files/onboard'
KIT = runpy.run_path(str(SRC/'kit.py'))
MENU = runpy.run_path(str(SRC/'stage.py'))
COMBO = runpy.run_path(str(Path(__file__).with_name('fox_menu_fixture.py')))
FIRST = runpy.run_path(str(ROOT/'tests/test_fox_file_first.py'))
OUT = os.getenv('YUDI_PICK_BUILD')
BASE = os.getenv('YUDI_ONBOARD_BASE')
BUILD = os.getenv('YUDI_ONBOARD_BUILD')
FLOW = os.getenv('YUDI_FIRST_FLOW')

PRE = COMBO['PRE'].replace(
    'PageManager::page=="yudi_combined_review") yudi_wifi_cancel();',
    'PageManager::page=="yudi_combined_review" || PageManager::page=="yudi_onboard_review") yudi_wifi_cancel();'
).replace('&& page!="yudi_combined_review")', '&& page!="yudi_combined_review" && page!="yudi_onboard_review")')

CHECK = r'''
int main(int argc,char **argv) {
    assert(argc==2);
    (void)TW_GUI_DONE;
    GUIAction a;
    auto &p=yudi_pick::current();
    YudiRecoveryHost h;
    auto empty=[&]() {
        assert(!p.committed && !p.visible() && p.selected==-1 && !p.first && !p.code[0]);
        assert(!yudi_requested && !yudi_approve::current().committed);
        assert(access("owner",F_OK) && access("work",F_OK) && access("state/allow-once",F_OK));
    };
    auto open=[&]() {
        assert(!a.yudiHost("onboard"));
        assert(PageManager::page=="yudi_onboard_review" && p.first && p.sending && p.visible());
        assert(p.name=="Yudi-Exchange.zip" && !yudi_requested);
    };
    auto paint=[]() {
        yudi_wifi_refresh();
        assert(yudi_pick_visible() && yudi_wifi_page());
        yudi_combined_painted("YUDI_PRIVATE_NAME");
        yudi_combined_painted("YUDI_PRIVATE_CODE");
        yudi_wifi_flipped();
    };
    if (!strcmp(argv[1],"blocked")) {
        assert(a.yudiHost("onboard")==1);empty();
        return 0;
    }
    if (!strcmp(argv[1],"cancel")) {
        open();gui_changePage("main");empty();
        assert(a.yudiHost("onboard_accept")==1);empty();
        open();assert(a.yudiHost("onboard_accept")==1);empty();
        open();paint();p.until=0;assert(a.yudiHost("onboard_accept")==1);empty();
        open();paint();blankTimer.off=true;yudi_wifi_refresh();blankTimer.off=false;empty();
        assert(a.yudiHost("onboard_accept")==1);
        open();paint();Fox_Remote_State::remote=true;
        assert(a.yudiHost("onboard_accept")==1);Fox_Remote_State::remote=false;empty();
        open();paint();gRecorder=1;yudi_wifi_refresh();gRecorder=-1;empty();gui_changePage("main");
        for (const char *other:{"pick","combined_scan","wifi_scan","inbox","onboard"}) {
            open();paint();assert(a.yudiHost(other)==1);empty();
        }
        assert(!a.yudiHost("inbox"));
        assert(a.yudiHost("onboard_accept")==1);empty();
        assert(!a.yudiHost("select"));
        yudi_choose_file("./Download/draft");
        assert(!a.yudiHost("combined_scan"));
        for (int i=0;i<3000;i++) {
            {yudi_wifi_menu::Lock lock(yudi_wifi_menu::guard);
             if (yudi_wifi_menu::phase==yudi_wifi_menu::Phase::ready) break;}
            usleep(500);
        }
        { yudi_wifi_menu::Lock lock(yudi_wifi_menu::guard);
          assert(yudi_wifi_menu::phase==yudi_wifi_menu::Phase::ready); }
        assert(yudi_wifi_menu::selected());
        assert(a.yudiHost("onboard")==1);empty();
        open();paint();gui_changePage("main");empty();
        return 0;
    }
    if (getenv("FIRST_MODE")) {
        assert(!a.yudiHost("select"));
        yudi_choose_file("./Download/draft");
        assert(!p.first && p.visible() && !a.yudiHost("pick"));
    } else {
        open();paint();assert(!a.yudiHost("onboard_accept"));
        assert(p.first);
    }
    assert(yudi_requested && p.committed && cleared==1 && h.command(true));
    assert(p.listener==-1 && h.command(false) && p.listener>=0);
    assert(access("state/allow-once",F_OK));
    puts("ready");fflush(stdout);
    int rc=p.serve(0);
    p.clear();
    return rc<0?4:rc;
}
'''


def prepare(work):
    kit = work/'kit'
    base = Path(BASE).resolve()
    shutil.copytree(base/'installer/rec-files',kit/'rec-files')
    (kit/'rec-radio/station').mkdir(parents=True)
    shutil.copyfile(base/'installer/rec-radio/station/RUN.sha256',kit/'rec-radio/station/RUN.sha256')
    data = KIT['export'](Path(BUILD).resolve(),kit)
    portable = work/'portable.py'
    shutil.copyfile(SRC/'kit.py',portable)
    root = work/'root'
    user = root/KIT['PREFIX']
    user.mkdir(parents=True)
    for name in KIT['LIBS']:
        shutil.copy2(Path(BUILD)/'user'/name,user/name)
    shutil.copyfile(kit/'rec-files'/KIT['BASE'],user/KIT['BASE'])
    (user/KIT['BASE']).chmod(0o755)
    shutil.move(kit/'rec-radio',work/'unused-radio')
    subprocess.run(['python3','-IB',portable,kit,'--ramdisk',root],cwd=work,
                   check=True,stdout=subprocess.PIPE)
    for name,mode in zip(KIT['RAM'],(0o755,0o644)):
        assert (root/name).stat().st_mode & 0o777==mode
        assert (root/name).stat().st_nlink==1
        assert KIT['sha'](root/name)==data['ram'][name]
    (work/'user').symlink_to(user)
    (work/'flow').symlink_to(Path(FLOW).resolve(strict=True))
    return kit


def compile_gui(work):
    base = Path(BASE)/'link/menu'
    gui = work/'gui'
    for name in ('gui.cpp','pages.cpp','action.cpp','text.cpp','pick.hpp','yudi-approve.hpp',MENU['XML']):
        (gui/name).parent.mkdir(parents=True,exist_ok=True)
        shutil.copyfile(base/'gui'/name,gui/name)
    patch = work/'menu.patch'
    MENU['menu'](work,patch)
    subprocess.run(['git','apply','--no-index','--whitespace=error',patch],cwd=work,check=True,
                   env=dict(os.environ,GIT_CEILING_DIRECTORIES=str(work.parent)))
    drv = (gui/'gui.cpp').read_text()
    core = drv[drv.index('namespace yudi_wifi_menu {'):drv.index('struct YudiRecoveryHost {')]
    command = drv[drv.index('    bool command(bool check)'):drv.index('    void release_input()')]
    handlers = drv[drv.index('void yudi_discard_pick() {'):drv.index('int GUIAction::yudiStatus')]
    code = PRE+core+command.replace('bool command','bool YudiRecoveryHost::command')+handlers
    for name,main in [('picker',CHECK),('paired',COMBO['CHECK'])]:
        subprocess.run(['nice','-n','15','c++','-std=c++17','-pthread','-O1','-Werror','-Wall','-Wextra',
                        '-Igui','-x','c++','-','-o',name],cwd=work,check=True,text=True,input=code+main,
                       env=dict(os.environ,TMPDIR=str(work)))


@unittest.skipUnless(OUT and BUILD and BASE and FLOW and os.getenv('QEMU_AARCH64') and os.getenv('YUDI_RADIO_LIBS'),
                     'needs the staged workday menu, FILE-10 build and paired libslirp harness')
class Onboard(unittest.TestCase):
    wifi = True
    for method in ('configure','lease','address','frame','reject','push','handshake','guest',
                   'start','curl','denied','receive'):
        locals()[method] = getattr(FIRST['First'],method)

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory(dir=OUT)
        cls.addClassCleanup(tmp.cleanup)
        cls.bin = Path(tmp.name).resolve()
        cls.kit = prepare(cls.bin)
        compile_gui(cls.bin)

    def setUp(self):
        FIRST['First'].setUp(self)
        self.controller = self.runtime/KIT['CONTROL']
        shutil.copy2(self.bin/'user'/KIT['CONTROL'],self.controller)
        (self.dir/'state').mkdir(mode=0o700)
        (self.runtime/'active.conf').write_text('revision=kit-'+'b'*16+'\nlauncher_sha256='+'b'*64+'\n')

    def test_layout(self):
        ui = ET.parse(self.bin/'gui'/MENU['XML'])
        review = ui.find(".//page[@name='yudi_onboard_review']")
        self.assertEqual([a.text for a in review.findall('.//action[@function="yudiHost"]')],['onboard_accept'])
        self.assertEqual([a.text for a in ui.findall('.//listitem/action[@function="yudiHost"]')
                          if a.text=='onboard'],['onboard'])
        self.assertEqual({a.get('key') for a in review.findall('action/touch')},{'back','home'})
        self.assertIn('YUDI_PRIVATE_CODE',list(review.itertext()))
        self.assertIn('http://192.168.77.4:8080/get',list(review.itertext()))
        for source in ('action.cpp','pages.cpp'):
            self.assertIn('yudi_onboard_review',(self.bin/'gui'/source).read_text())
        with self.assertRaises(ValueError):
            MENU['menu'](self.bin,self.dir/'double.patch')

    def replay(self,*args):
        done = subprocess.run([self.bin/args[0],*args[1:]],cwd=self.dir,
                              capture_output=True,timeout=10)
        self.assertEqual(done.returncode,0,done.stderr.decode())
        self.assertEqual((done.stdout,done.stderr),(b'',b''))

    def test_cancel_expiry_focus_and_cross_use(self):
        # Both test headers alias ./runtime. Match the private selection
        # directory here. Production keeps it separate from the 0755 helper.
        self.runtime.chmod(0o700)
        self.replay('picker','cancel')

    def test_old_dual_grant(self):
        self.runtime.chmod(0o700)
        self.src.write_bytes(b'synthetic')
        (self.src.parent/'other').write_bytes(b'synthetic')
        self.replay('paired')

    def test_incomplete_pair(self):
        self.controller.chmod(0o777)
        self.replay('picker','blocked')
        self.controller.unlink()
        self.replay('picker','blocked')
        self.controller.symlink_to(self.src)
        self.replay('picker','blocked')

    def test_no_overwrite_and_mixed_kit(self):
        root = self.dir/'image'
        dst = root/KIT['PREFIX']
        shutil.copytree(self.bin/'user',dst)
        (dst/KIT['CONTROL']).unlink()
        existing = dst/KIT['GUEST']
        existing.write_bytes(b'existing')
        with self.assertRaises(FileExistsError):
            KIT['install'](self.kit,root)
        self.assertEqual(existing.read_bytes(),b'existing')
        self.assertFalse((dst/KIT['CONTROL']).exists())
        kit = self.dir/'kit'
        shutil.copytree(self.kit,kit)
        replacement = kit/'rec-onboard'/KIT['CONTROL']
        shutil.copyfile(kit/'rec-files'/KIT['BASE'],replacement)
        manifest = replacement.parent/'onboard.json'
        data = json.loads(manifest.read_bytes())
        data['ram'][KIT['RAM'][0]] = KIT['sha'](replacement)
        manifest.write_text(json.dumps(data))
        with self.assertRaises(ValueError):
            KIT['verify'](kit)

    def test_download(self): self.receive()
    def test_destination_exists(self): self.receive(True)
    def test_wrong_code(self): self.denied('wrong')
    def test_changed_archive(self): self.denied('modified')
    def test_document_cannot_be_downloaded_via_curl(self): self.denied('ordinary')


if __name__ == '__main__':
    unittest.main()
