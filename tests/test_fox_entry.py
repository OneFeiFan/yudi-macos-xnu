"""Exercise the independent OrangeFox action, transfer and return without a device."""
import os
from pathlib import Path
import runpy
import subprocess as sp
import tempfile
import unittest

MENU = Path(__file__).resolve().parents[1] / "tools/boot-menu"
PACK = runpy.run_path(str(MENU / "prepare.py"))


def added_function(prefix):
    lines = (MENU / 'orangefox.patch').read_text().splitlines()
    first = next(i for i, s in enumerate(lines) if s.startswith('+' + prefix))
    last = lines.index('+}', first)
    return '\n'.join(l[1:] for l in lines[first:last + 1]) + '\n'


class FoxEntry(unittest.TestCase):
    @unittest.skipUnless(os.getenv('YUDI_FOX_SOURCE'), 'needs pinned recovery checkout')
    def test_replay(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            PACK['replay'](Path(os.environ['YUDI_FOX_SOURCE']), d, PACK['source_patch']())
            action = (d / 'gui/action.cpp').read_text()
            self.assertLess(action.index('ADD_ACTION(yudiHost)'), action.index('setActionsRunningInCallerThread.insert'))
            gui = (d / 'gui/gui.cpp').read_text()
            for signature in ('int GUIAction::yudiHost(', 'extern "C" int gui_startPage('):
                self.assertIn(added_function(signature), gui)
            self.assertIn('tw_yudi_automated', (d / 'startupArgs.cpp').read_text())
            self.assertIn('tw_yudi_automated', (d / 'twrp.cpp').read_text())
            self.assertNotIn('yudi-', (d / 'twrp.cpp').read_text())
            for text in ('twrp.user.0.decrypt', 'tw_action_thread_running', 'tw_yudi_automated',
                         'TW_ACTION_BUSY', 'TW_ZIP_QUEUE_COUNT', '"/sys/module/xnu"',
                         '"/tmp/yudi-recovery-live"', 'TW_IS_DECRYPTED', 'tw_enable_fastboot'):
                self.assertIn(text, gui)

            self.assertLess(gui.index('if (yudi_requested)', gui.index('loopTimer(input_timeout_ms);')),
                            gui.index('Fox_Channel::HandleInput();'))
            events = (d / 'minuitwrp/events.cpp').read_text()
            self.assertIn('openat(dirfd(dir), de->d_name, O_RDONLY | O_CLOEXEC)', events)
            self.assertIn('open(dev_name, O_RDWR | O_CLOEXEC', (d / 'minuitwrp/graphics_drm.cpp').read_text())
            self.exercise_ready(d, events, gui)

    def exercise_ready(self, d, events, gui):
        # Compile the actual input teardown, touchscreen predicate and readiness
        # guard together. After a rescan the same slot may represent a new device.
        def extract(source, start, end='\n}'):
            pos = source.index(start)
            return source[pos:source.index(end, pos) + len(end)] + '\n'
        startup = (d / 'startupArgs.cpp').read_text()
        code = r'''
#include <linux/input.h>
#include <poll.h>
#include <cassert>
#include <cstdlib>
#include <map>
#include <string>
struct virtualkey {};
''' + extract(events, 'struct position {', '\n};') + extract(events, 'struct ev {', '\n};') + r'''
static struct ev evs[1];
static struct pollfd ev_fds[1];
static unsigned ev_count;
static int close(int fd) { return fd; }
static int ioctl(int fd, unsigned long, input_absinfo *axis) {
    axis->maximum = 100;
    return fd == 42 ? 0 : -1;
}
''' + extract(events, 'bool yudi_touch_ready()') + extract(events, 'void ev_exit(void)') + r'''
static std::map<std::string,int> vars;
static bool remote, stream;
static void *orsout;
#define TW_IS_DECRYPTED "decrypted"
#define TW_ACTION_BUSY "busy"
#define TW_ZIP_QUEUE_COUNT "queued"
struct DataManager {
    static int GetIntValue(std::string k) { return vars[k]; }
    static void SetValue(std::string k, int v) { vars[k]=v; }
    static std::string GetStrValue(std::string) { return "main"; }
};
struct Fox_Remote_State {
    static bool CommandActive(bool legacy) { return remote || legacy; }
    static bool ScreenStreamActive() { return stream; }
};
struct { bool Is_Mounted_By_Path(std::string) { return true; } } PartitionManager;
struct TWFunc { static bool Path_Exists(std::string) { return false; } };
namespace android { namespace base {
static std::string GetProperty(std::string k,std::string) {
    if (k=="ro.product.device") return "yudi";
    assert(k=="twrp.user.0.decrypt");
    return vars["unlocked"] ? "1" : "0";
}
}}
static int geteuid() { return 0; }
static bool idle() { return true; }
''' + extract(gui, '    bool ready() {', '\n    }') + r'''
static void post_decrypt(const std::string& data) {
    const std::string args[]={data};
    const int index=0;
''' + extract(startup, 'if (args[index].find_first_not_of', 'SetValue("tw_yudi_automated", 1);') + r'''
}
int main() {
    ev_count = 1;
    evs[0].down = evs[0].ignored = 1;
    evs[0].vks = static_cast<virtualkey *>(malloc(sizeof(virtualkey)));
    evs[0].vk_count = 1;
    ev_fds[0].fd = 42;
    assert(!yudi_touch_ready());
    ev_exit();
    assert(!ev_count && !evs[0].down && !evs[0].vks);
    ev_count = 1;
    ev_fds[0].fd = 42;
    assert(yudi_touch_ready() && !ready());
    vars["decrypted"] = 1;
    assert(!ready()); // metadata decryption alone is insufficient
    vars["unlocked"] = 1;
    post_decrypt(" \r\n");
    assert(ready());
    remote=true; assert(!ready()); remote=false;
    stream=true; assert(!ready()); stream=false;
    orsout=&vars; assert(!ready()); orsout=nullptr;
    for (auto k : {"tw_action_thread_running","busy","queued","tw_enable_fastboot"}) {
        vars[k]=1; assert(!ready()); vars[k]=0;
    }
    assert(ready());
    post_decrypt("--update_package=/data/update.zip");
    assert(!ready());
}
'''
        target = d / "ready"
        sp.run(["nice", "-n", "16", "c++", "-std=c++14", "-Wall", "-Wextra", "-Werror",
                "-x", "c++", "-", "-o", target], input=code, text=True, check=True)
        sp.run([target], cwd=d, check=True, timeout=5)

    def test_idle_mtp(self):
        # Compile the opt-in patch's actual guards with fake sysfs and a fake child.
        lines = (MENU / "idle-mtp.patch").read_text().splitlines()
        def block(start, stop):
            i = lines.index(start)
            j = lines.index(stop, i + 1)
            return "\n".join(x[1:] for x in lines[i:j+1] if x.startswith(("+", " "))) + "\n"
        guard = block("+bool TWPartitionManager::Pause_MTP_For_Yudi(void) {", "+}")
        host = block("+    bool paused_mtp = false;", "         ev_exit();")
        reap = block("+\t\tconst pid_t child = mtppid;", " \t\tmtp_write_fd = -1;")
        code = r'''
#include "yudi-once.hpp"
#include <cassert>
#include <map>
#define TW_HAS_MTP
#define LOGINFO(...) printf(__VA_ARGS__)
using std::string;
static string link_state="not attached", cable="0", role="none", fault;
static int starts, stops, waits, closes;
static std::map<string,string> props{
    {"sys.usb.controller","a600000.dwc3"}, {"sys.usb.configfs","1"},
    {"sys.usb.mode_ready","1"}, {"sys.usb.ffs.mtp.ready","1"},
    {"sys.usb.config","mtp,adb"}, {"sys.usb.state","mtp,adb"}};
namespace android { namespace base {
string GetProperty(string k,string) {return props.at(k);}
bool ReadFileToString(string k,string* s) {
    if (k=="/sys/class/udc/a600000.dwc3/state") *s=link_state;
    else if (k=="/sys/class/power_supply/usb/online") *s=cable;
    else {assert(k=="/sys/class/usb_role/a600000.ssusb-role-switch/role"); *s=role;}
    return fault!="missing";
}
string Trim(string s) {return s;}
}}
struct DataManager {static int GetIntValue(string) {return fault!="user-disabled";}};
static int check_child(idtype_t kind, id_t pid, siginfo_t *info, int flags) {
    assert(kind==P_PID && pid==82 && flags==(WEXITED|WNOHANG|WNOWAIT));
    if (fault=="exited") info->si_pid=pid;
    return fault=="stale" ? -1 : 0;
}
static int check_port(const char* path, struct stat* st) {
    assert(string(path)=="/sys/class/typec/port0");
    st->st_mode=S_IFDIR;
    return fault=="noport" ? -1 : 0;
}
static int check_partner(const char* path, struct stat*) {
    assert(string(path)=="/sys/class/typec/port0-partner");
    errno=fault=="denied" ? EACCES : ENOENT;
    return fault=="accessory" ? 0 : -1;
}
#define stat(...) check_port(__VA_ARGS__)
#define lstat(...) check_partner(__VA_ARGS__)
#define waitid check_child
struct TWPartitionManager {
    pid_t mtppid=82;
    int mtp_write_fd=11;
    bool Pause_MTP_For_Yudi();
    bool Enable_MTP() {++starts; return fault!="restore";}
    bool Disable_MTP_Impl(bool save) {
        assert(!save);
        int status;
        auto kill=[](int p,int sig){assert(p==82 && sig==SIGKILL);++stops;};
        auto waitpid=[](int p,int*,int flags){
            assert(p==82 && flags==0);
            errno=EINTR;
            return ++waits==1 ? -1 : p;
        };
        auto close=[](int fd){assert(fd==11);++closes;};
''' + reap + r'''
        return true;
    }
} PartitionManager;
''' + guard + r'''
static bool yudi_display_handoff(bool drop) {return !drop || fault!="drop";}
static bool yudi_touch_ready() {return true;}
static int input_attempt;
static int ev_init() {return input_attempt++ ? 0 : -1;}
static void ev_exit() {}
struct Host {
    bool ready(){return true;}
    bool idle(){return true;}
    bool command(bool check){return check ? fault!="check" : fault!="run";}
    void release_input(){}
    void pause(){}
''' + host + r'''
        return false;
    }
};
static void session(string f, int expected) {
    fault=f; starts=stops=waits=closes=input_attempt=0;
    PartitionManager=TWPartitionManager{};
    if (f=="absent") PartitionManager.mtppid=0;
    Host h;
    bool ok=yudi::handoff(h);
    assert(ok==(f!="check" && f!="drop" && f!="run"));
    assert(stops==expected && starts==expected && closes==expected && waits==2*expected);
}
int main() {
    session("",1); session("run",1); session("restore",1);
    for (auto f:{"check","drop","stale","absent","missing","exited","user-disabled","noport","denied","accessory"}) session(f,0);
    for (auto s:{"configured","suspended","powered","unknown",""}) {link_state=s;session("",0);}
    link_state="not attached"; cable="1"; session("",0); cable="0";
    for (auto s:{"host","unknown",""}) {role=s;session("",0);}
    role="device";session("",1);
    for (auto &p:props) {auto old=p.second; p.second=""; session("",0); p.second=old;}
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "mtp"
            sp.run(["c++", "-std=c++14", "-Wall", "-Wextra", "-Werror", "-I", str(MENU),
                    "-x", "c++", "-", "-o", exe], input=code, text=True, check=True)
            sp.run([exe], check=True, timeout=5, stdout=sp.PIPE)

    def test_idle_mtp_reaps_only_its_own_child(self):
        # Leave an unrelated child waitable in the same process group.
        diff = (MENU / 'idle-mtp.patch').read_text().splitlines()
        start = diff.index('+\t\tconst pid_t child = mtppid;')
        end = diff.index(' \t\tmtp_write_fd = -1;', start)
        body = '\n'.join(x[1:] for x in diff[start:end + 1] if x.startswith(('+', ' ')))
        code = r'''
#include "yudi-once.hpp"
#include <cassert>
int main() {
    const pid_t other = fork();
    assert(other >= 0);
    if (!other) _exit(23);
    siginfo_t info = {};
    assert(waitid(P_PID, other, &info, WEXITED | WNOWAIT) == 0);
    int pipefd[2];
    assert(pipe(pipefd) == 0);
    int mtp_write_fd = pipefd[1], status = 0;
    pid_t mtppid = fork();
    assert(mtppid >= 0);
    if (!mtppid) { alarm(3); for (;;) pause(); }
    const pid_t original = mtppid;
    assert(original > 1);
''' + body + r'''
    assert(mtppid == 0 && mtp_write_fd == -1);
    assert(WIFSIGNALED(status) && WTERMSIG(status) == SIGKILL);
    assert(waitpid(original, &status, WNOHANG) == -1 && errno == ECHILD);
    assert(waitpid(other, &status, WNOHANG) == other);
    assert(WIFEXITED(status) && WEXITSTATUS(status) == 23);
    assert(fcntl(pipefd[1], F_GETFD) == -1 && errno == EBADF);
    close(pipefd[0]);
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'mtp-reap'
            sp.run(['c++', '-std=c++14', '-Wall', '-Wextra', '-Werror', '-I', str(MENU),
                    '-x', 'c++', '-', '-o', exe], input=code, text=True, check=True)
            sp.run([exe], check=True, timeout=5)

    def test_transfer_and_return(self):
        # The actual dispatcher and ownership state machine, with no Android
        # device paths accessed. Mock the GUI, input, shell and KMS endpoints.
        code = r'''
#include "yudi-once.hpp"
#include <cassert>
#include <cstring>
#include <fstream>
#include <map>
static std::string events, fault, page="yudi_native";
static bool yudi_main, yudi_requested, simulated;
static int attempts, returned, pauses, failures;
static yudi::Restore yudi_restore;
struct YudiRecoveryHost {
    int code = 0;
    bool ready() { return fault!="busy"; }
    bool command(bool check) {
        events += check ? 'C':'R';
        return check ? fault!="check" : fault!="run";
    }
    void release_input() { events+='i'; }
    bool release_display() { events+='d'; return fault!="drop"; }
    bool resume_display() { events+='D'; return fault!="delayed" || pauses>=2; }
    bool resume_input() { events+='I'; return fault!="delayed" || pauses>=3; }
    bool idle() { return fault!="delayed" || pauses>=1; }
    void pause() { assert(++pauses<5); events+='w'; }
};
static std::map<std::string,std::string> vars;
struct DataManager {
    static void SetValue(std::string k,int v) { vars[k]=std::to_string(v); }
    static void SetValue(std::string k,std::string v) { vars[k]=v; }
    static std::string GetStrValue(std::string k) { return vars[k]; }
};
struct GUIAction { int simulate; int yudiHost(std::string); };
struct PageManager { static std::string GetCurrentPage() { return page; } };
void gui_err(std::string) { ++failures; }
struct Timer { void resetTimerAndUnblank() { ++returned; } } blankTimer;
static void test_pause(int) { events+='s'; }
#define sleep test_pause
''' + added_function('int GUIAction::yudiHost(') + r'''
static int yudi_run_page(const char *name, int, int) {
    assert(++attempts<5);
    if (attempts==1) {
        GUIAction a{simulated};
        assert(a.yudiHost("start")==0);
        assert(vars["tw_gui_done"]=="1" && vars["tw_reboot_arg"].empty());
        return 0;
    }
    assert(!strcmp(name,"main") && !yudi_requested);
    if (fault=="delayed" && attempts==2) return -1;
    if (fault=="delayed" && attempts==3) return 0;
    vars["tw_reboot_arg"]="poweroff"; // explicit later action
    return 0;
}
''' + added_function('extern "C" int gui_startPage(') + r'''
#undef sleep
static bool current_blank_state, drop_error, reclaim_error;
static int drm_fd;
void drm_blank(void*,bool b) { current_blank_state=b; }
int drmDropMaster(int) { return drop_error ? -1 : 0; }
int drmSetMaster(int) { return reclaim_error ? -1 : 0; }
''' + added_function('bool yudi_drm_handoff(') + r'''
static void exercise(std::string f,std::string trace,int errs) {
    fault=f; events.clear(); vars.clear();
    attempts=returned=pauses=failures=0;
    assert(gui_startPage("main",1,0)==0);
    assert(events==trace && failures==errs && returned==1);
    assert(attempts==(f=="delayed"?4:2));
    assert(vars["tw_reboot_arg"]=="poweroff");
}
int main() {
    GUIAction a{0};
    assert(a.yudiHost("start") && !yudi_requested);
    yudi_main=true; fault="busy";
    assert(a.yudiHost("start") && !yudi_requested);
    fault=""; a.simulate=1;
    assert(a.yudiHost("start") && !yudi_requested);
    a.simulate=0; page="fastboot";
    assert(a.yudiHost("start") && !yudi_requested);
    page="yudi_native";
    exercise("", "CidRDI", 0);
    exercise("check", "C", 1);
    exercise("drop", "CidDI", 1);
    exercise("run", "CidRDI", 1);
    exercise("delayed", "CidRwDwDIwIss", 0);
    drm_fd=open("drm.mock",O_RDWR|O_CREAT,0600);
    assert(drm_fd>=0);
    drop_error=true;
    assert(!yudi_drm_handoff(true) && current_blank_state);
    assert(yudi_drm_handoff(false) && !current_blank_state);
    drop_error=false;
    assert(yudi_drm_handoff(true) && current_blank_state);
    assert(fcntl(drm_fd,F_GETFD)&FD_CLOEXEC);
    reclaim_error=true;
    assert(!yudi_drm_handoff(false) && current_blank_state);
    reclaim_error=false;
    assert(yudi_drm_handoff(false) && !current_blank_state);
    close(drm_fd);
    auto idle=[](){return yudi::consumer_gone("module","live");};
    assert(idle());
    assert(!mkdir("module",0700) && !idle() && !rmdir("module"));
    assert(!mkdir("live",0700) && !idle());
    std::ofstream("live/native.pid")<<getpid()<<'\n';
    assert(!idle());
    std::ofstream("live/native.pid")<<"-1";
    assert(!idle());
    std::ofstream("live/native.pid")<<"999999999\n";
    assert(idle());
}
'''
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "handoff"
            sp.run(["nice", "-n", "16", "c++", "-I", MENU, "-std=c++14", "-Wall", "-Wextra",
                    "-Werror", "-x", "c++", "-", "-o", target], input=code, text=True, check=True)
            sp.run([target], cwd=tmp, check=True, timeout=5)


if __name__ == "__main__":
    unittest.main()
