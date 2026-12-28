#!/usr/bin/env python3
"""Offline FILE-2. Exercise the two scripts and the read-only scalar bridge."""
from pathlib import Path
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
OFFICE = ROOT / "tools/boot-menu/storage"
OUT = ROOT / "out/rec-storage-office-1228"
WIRE = ROOT / "source/xnulinux/xnu-patches/include"
SAMPLER = (OFFICE / "office-sample.sh").read_text()
AGENT = (OFFICE / "office-agent.sh").read_text()

# No guest binaries, registry or desktops are opened. Read synthetic samples
# from a dedicated fd, one row on each pass through the real watch loop.
GUI = r"""
read_tick() { IFS=, read -r now_test word_test blocks_test service_test <&4 || exit 0; }
fake_id() { printf '%s\n' "$TEST_UID"; }
fake_stat() { echo 501; }
fake_pgrep() { [ "$service_test" != logout ]; }
fake_ioreg() {
    case "$word_test" in
        missing) return 1 ;;
        duplicate) printf ' "YudiOfficeStatus" = 1003\n "YudiOfficeStatus" = 1003\n' ;;
        *) printf '  | "YudiOfficeStatus" = %s\n' "$word_test" ;;
    esac
}
fake_date() { echo "$now_test"; }
fake_df() {
    [ "$blocks_test" != missing ] || return 1
    printf 'Filesystem 1024-blocks Used Available Capacity Mounted on\n'
    printf '/dev/disk1s3 12345678 34567 %s 42%% /System/Volumes/Data\n' "$blocks_test"
}
fake_post() {
    [ "$1" = -e ] && [ "$2" = 'on run argv' ] && [ "$3" = -e ] &&
        [ "$4" = 'display notification (item 2 of argv) with title (item 1 of argv)' ] &&
        [ "$5" = -e ] && [ "$6" = 'end run' ] && [ "$#" = 8 ] || exit 99
    printf 'POST %s %s %s\n' "$now_test" "$7" "$8"
    [ "$service_test" != fail ]
}
fake_sleep() { [ "$1" = 15 ] || exit 94; read_tick; }
exec 4<"$HOME/samples"
read_tick
"""
PROGRAMS = dict(id="fake_id", stat="fake_stat", pgrep="fake_pgrep", ioreg="fake_ioreg",
                date="fake_date", df="fake_df", osascript="fake_post", sleep="fake_sleep")

# The ABI harness uses the actual host branch and actual guest include with
# only IOService and the low-level call instruction substituted.
MOCK = r"""
#include <cassert>
#include <cstdio>
#include <cstring>
#include "linux64_abi.h"
#include "office-abi.h"
#define READ_ONCE(x) (x)
static unsigned rec_office, linux64_hook = 1;
static bool old;
static int linux64_call2(enum linux64_call call, unsigned long a1, unsigned long a2) {
    if (old) return 0;
    HOST_HANDLER
    return -1;
}
struct OSSerialize { unsigned sent; };
struct OSNumber {
    unsigned value;
    static OSNumber *withNumber(unsigned long long v, int bits) {
        assert(bits == 32);
        return new OSNumber{static_cast<unsigned>(v)};
    }
    bool serialize(OSSerialize *out) { out->sent=value; return true; }
    void release() { delete this; }
};
using Serializer = bool(*)(void*, void*, OSSerialize*);
struct OSSerializer {
    Serializer cb;
    static OSSerializer *forTarget(void*, Serializer cb) { return new OSSerializer{cb}; }
    void release() { delete this; }
};
struct IOService {
    Serializer cb = nullptr;
    void setProperty(const char *name, OSSerializer *value) {
        assert(!strcmp(name,"YudiOfficeStatus"));
        cb=value->cb;
    }
};
GUEST_HANDLER
int main() {
    IOService entry;
    officePublish(&entry);
    OSSerialize wire = {};
    rec_office = 15*16+7;
    assert(entry.cb(nullptr,nullptr,&wire) && wire.sent==247);
    rec_office = 30*16+15;
    assert(entry.cb(nullptr,nullptr,&wire) && wire.sent==495);
    old=true;
    assert(entry.cb(nullptr,nullptr,&wire) && wire.sent==0);
    old=false;
    rec_office = 0xffffffff;
    assert(entry.cb(nullptr,nullptr,&wire) && wire.sent==0);
    linux64_hook=0;
    rec_office=7;
    assert(entry.cb(nullptr,nullptr,&wire) && wire.sent==0);
    linux64_buf_req malformed{nullptr,1,-1};
    auto addr = reinterpret_cast<unsigned long>(&malformed);
    auto op = static_cast<enum linux64_call>(YUDI_OFFICE_READ);
    assert(linux64_call2(op,addr,0)==-1 && malformed.result==-1);
    assert(linux64_call2(op,addr,YUDI_OFFICE_ABI)==0 && malformed.result==-1);
    assert(linux64_call2(op,0,YUDI_OFFICE_ABI)==-1);
}
"""


class Office(unittest.TestCase):
    def setUp(self):
        OUT.mkdir(exist_ok=True, parents=True)
        tmp = tempfile.TemporaryDirectory(dir=OUT)
        self.addCleanup(tmp.cleanup)
        self.lab = Path(tmp.name)
        self.env = dict(PATH="/usr/bin:/bin", HOME=str(self.lab),
                        TEST_UID="501", TMPDIR=str(self.lab))
        self.disk = self.lab / "dummy work"
        self.disk.write_bytes(b"unchanged")
        (self.lab / "disk").write_text(str(self.disk))
        self.param = self.lab / "rec_office"
        self.param.write_text("0\n")

    def host(self, stamp, status, pct, fs, action="sample", expected=0):
        program = SAMPLER.replace("/sys/module/xnu/parameters", '"$HOME"')
        program = program.replace("/sys/class/power_supply/battery", '"$HOME"')
        program = program.replace("/proc/uptime", '"$HOME/uptime"')
        program = program.replace("stat -f -c '%a %S'", 'fake_stat')
        self.assertNotIn("/sys/", program)
        self.assertNotIn("/proc/", program)
        (self.lab / "status").write_text(status)
        (self.lab / "capacity").write_text(str(pct))
        (self.lab / "uptime").write_text(f"{stamp}.00 87.22")
        hit = subprocess.run(["/bin/sh", "-s", "--", action, self.disk], timeout=5,
                             input='fake_stat() { echo "$FS"; }\n'+program,
                             text=True, env=dict(self.env, FS=fs))
        self.assertEqual(hit.returncode, expected)
        self.assertEqual(self.disk.read_bytes(), b"unchanged")
        return int(self.param.read_text())

    def watch(self, rows, uid=501, rc=0):
        program = AGENT
        for name, replacement in PROGRAMS.items():
            paths = [p+name for p in ("/usr/bin/", "/usr/sbin/", "/bin/") if p+name in program]
            program = program.replace(paths[0], replacement)
        self.assertNotIn("/sys/", program)
        self.assertNotIn("osascript", program)
        (self.lab / "samples").write_text("".join(
            f"{now},{word},{blocks},{state}\n" for now,word,blocks,state in rows))
        proc = subprocess.run(["/bin/sh", "-s", "--", "--watch"], timeout=5,
                              text=True, input=GUI+program, capture_output=True,
                              env=dict(self.env, TEST_UID=str(uid)))
        self.assertEqual(proc.returncode, rc, proc.stderr)
        return [line for line in proc.stdout.splitlines() if line.startswith("POST ")]

    def test_host_budget_and_binding(self):
        self.assertEqual(self.host(10,"Discharging",0,"65536 4096"), 10*16+15)
        self.assertEqual(self.host(11,"Charging",1,"262144 4096"), 11*16+9)
        self.assertEqual(self.host(12,"Discharging",15,"262145 4096"), 12*16+6)
        self.assertEqual(self.host(13,"Discharging",16,"0 4096"), 13*16+13)
        self.assertEqual(self.host(14,"Discharging","-1","invalid"), 14*16)
        self.assertEqual(self.host(15,"Unknown",0,"-1 4096"), 15*16)
        self.assertEqual(self.host(16,"Full",100,"0 0",action="clear"), 0)
        (self.lab / "disk").write_text("different")
        self.assertEqual(self.host(17,"Discharging",0,"0 4096",expected=1), 0)

    def test_host_to_user_and_logout(self):
        rows = []
        for i,(p,f) in enumerate([(12,262144),(12,262144),(10,200000),(5,65536),(4,32)]):
            t=15*(i+1)
            word=self.host(t,"Discharging",p,f"{f} 4096")
            rows.append((t,word,1048576,"ok"))
        posts=self.watch(rows + [(90,0,0,"logout"), (105,0,0,"ok")])
        self.assertEqual(len(posts),3)
        self.assertIn("macOS 用户卷", posts[0])
        self.assertIn("平板电量", posts[1])
        self.assertIn("平板存储", posts[1])
        self.assertIn("紧急提醒", posts[2])
        self.assertFalse(self.watch(rows,uid=0,rc=1))

    def test_no_stale_sample_or_false_rearm(self):
        rows=[]
        # First warning, one OK, unknown, warning retained, two OK, new incident.
        for n,power in enumerate([2,2,1,0,2,1,1,2],1):
            t=15*n
            rows.append((t,t*16+power,"missing","ok"))
        posts=self.watch(rows)
        self.assertEqual([s.split()[1] for s in posts], ["30","120"])
        self.assertFalse(self.watch([(15,255,"missing","ok"), (30,255,"missing","ok"),
                                     (150,495,"missing","ok"), (165,0,"missing","ok"),
                                     (180,735,"missing","ok"), (195,"duplicate","missing","ok"),
                                     (210,";exit","missing","ok"), (225,2147483648,"?","ok")]))

    def test_home_only_and_delivery_backoff(self):
        rows=[(i*15,"missing",1048576,"fail" if i==0 else "ok") for i in range(7)]
        posts=self.watch(rows)
        self.assertEqual([s.split()[1] for s in posts],["0","60"])
        self.assertNotIn("平板", posts[1])
        self.assertIn("紧急提醒",self.watch([(0,0,1048576,"fail"),(15,0,0,"ok")])[1])

    def test_readonly_guest_bridge(self):
        patch = (OFFICE / "office-host.patch").read_text()
        branch = "\n".join(s[1:] for s in patch.splitlines() if s.startswith("+\t"))
        guest = (OFFICE / "office-guest.h").read_text()
        guest = "\n".join(s for s in guest.splitlines() if not s.startswith("#include"))
        program = MOCK.replace("HOST_HANDLER", branch).replace("GUEST_HANDLER", guest)
        exe = self.lab / "registry"
        subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-x", "c++",
                        "-I", WIRE, "-I", OFFICE, "-", "-o", exe], input=program,
                       text=True, check=True, env=self.env)
        subprocess.run([exe], check=True, timeout=5, env=self.env)


if __name__ == "__main__":
    unittest.main()
