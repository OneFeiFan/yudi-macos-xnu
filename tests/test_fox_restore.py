# SPDX-License-Identifier: MIT
"""Compile the OrangeFox review, swipe and return path against local fixtures."""
import os
from pathlib import Path
import subprocess as sp
import tempfile
import unittest

MENU = Path(__file__).resolve().parents[1] / "tools/boot-menu"
CURRENT = "abcd" * 16
BEFORE = "1234" * 16


def conf(sha):
    return f"revision=kit-{sha[:16]}\nlauncher_sha256={sha}\n"


def handler(prefix):
    lines = (MENU / "orangefox.patch").read_text().splitlines()
    i = next(j for j, row in enumerate(lines) if row.startswith("+" + prefix))
    return "\n".join(row[1:] for row in lines[i:lines.index("+}", i)+1])


class Review(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.exe = Path(temp.name) / "review"
        # Exercise the real GUI handlers and reader. Stub only Android,
        # root-identity dispatch, and the fixed ramdisk command boundary.
        action = handler("int GUIAction::yudiRestore(")
        assert action.count('"/data/adb/yudi-macos"') == 1
        action = action.replace('"/data/adb/yudi-macos"', "root")
        dispatch = handler('extern "C" int gui_startPage(')
        assert dispatch.count("yudi::restore_command(") == 1
        code = r'''
#include "yudi-once.hpp"
#include <cassert>
#include <cstring>
#include <fstream>
#include <iostream>
#include <map>
static const char *root;
static bool yudi_main, yudi_requested;
static yudi::Restore yudi_restore;
static std::string fault, page="yudi_restore";
static int passes, calls;
static std::map<std::string,std::string> vars;
struct DataManager {
    static void SetValue(std::string k,int v) { vars[k]=std::to_string(v); }
    static void SetValue(std::string k,std::string v) { vars[k]=v; }
    static std::string GetStrValue(std::string k) { return vars[k]; }
};
struct GUIAction { int simulate; int yudiRestore(std::string); };
struct PageManager { static std::string GetCurrentPage() { return page; } };
struct YudiRecoveryHost {
    int code=0;
    bool ready() { return fault!="busy" && !(fault=="late" && !yudi_main); }
    bool command(bool) { code = fault=="battery" ? 73 : fault=="space" ? 72 : 74; return false; }
    void release_input() { abort(); }
    bool release_display() { abort(); }
    bool resume_display() { abort(); }
    bool resume_input() { abort(); }
    bool idle() { abort(); }
    void pause() { abort(); }
};
void gui_err(std::string) { abort(); }
struct Timer { void resetTimerAndUnblank() {} } blankTimer;
namespace yudi {
bool captured(const Restore& request) {
    assert(!yudi_requested && !yudi_main && request.valid() && ++calls==1);
    std::cout << request.current << " " << request.previous << "\n";
    return fault!="failed";
}
}
#define getegid() (fault=="unprivileged"?1:0)
''' + action + r'''
#undef getegid
static int yudi_run_page(const char *name,int,int) {
    assert(++passes<3 && vars["tw_reboot_arg"].empty());
    if (passes==2) {
        assert(!strcmp(name,"yudi_result") && !yudi_requested && yudi_restore.current.empty());
        std::cout << vars.at("tw_yudi_result") << "\n";
        vars["tw_reboot_arg"]="poweroff"; // simulate a separate later operator request
        return 0;
    }
    if (fault=="space" || fault=="battery" || fault=="invalid") {
        yudi_requested=true;
        return 0;
    }
    GUIAction a{fault=="simulated"};
    assert(a.yudiRestore("apply") && !yudi_requested);
    assert(!a.yudiRestore("preview") && !yudi_requested);
    if (fault=="cancel") return 0;
    if (fault=="page") page="main";
    if (fault=="label") vars["tw_yudi_from"]="changed";
    if (fault=="change") {
        // Keep both short IDs unchanged while replacing the full identity.
        auto path=std::string(root)+"/selection-kit-"+vars["tw_yudi_from"]+"/before.conf";
        std::fstream file(path,std::ios::in|std::ios::out);
        file.seekp(-2,std::ios::end);
        file.put('b');
        assert(file);
    }
    if (a.yudiRestore("apply")) {
        assert(!yudi_requested && yudi_restore.current.empty());
        return 0;
    }
    assert(yudi_requested && vars.at("tw_gui_done")=="1" && a.yudiRestore("apply"));
    return 0;
}
''' + dispatch.replace("yudi::restore_command(", "yudi::captured(") + r'''
int main(int argc, char **argv) {
    assert(argc==3);
    root=argv[1]; fault=argv[2];
    assert(gui_startPage("main",1,0)==0);
}
'''
        sp.run(["c++", "-std=c++14", "-Wall", "-Wextra", "-Werror", "-I", MENU,
                "-x", "c++", "-", "-o", cls.exe], check=True, input=code, text=True)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        self.record = root / ("selection-kit-" + CURRENT[:16]) / "before.conf"
        self.record.parent.mkdir(mode=0o700)
        self.active = root / "active.conf"
        for path, sha in ((self.active, CURRENT), (self.record, BEFORE)):
            path.write_text(conf(sha))
            path.chmod(0o600)

    def run_case(self, case, result=""):
        p = sp.run([self.exe, self.root, case], text=True, capture_output=True, timeout=4)
        self.assertEqual(p.returncode, 0, case+p.stderr)
        self.assertEqual(p.stdout, result, case)
        self.assertEqual(self.active.read_text(), conf(CURRENT))
        self.assertFalse((self.root / ".fox-next").exists())

    def test_review_and_confirmation(self):
        for outcome in ("restore", "failed"):
            self.run_case(outcome, CURRENT+" "+BEFORE+"\n"+("restore" if outcome=="restore" else "refused")+"\n")
        for case in ("cancel", "busy", "page", "label", "unprivileged", "simulated", "change"):
            self.run_case(case)
        self.run_case("late", "refused\n")

    def test_no_default_or_untrusted_slot(self):
        flag = self.record.parent/"no-default"
        flag.touch()
        self.run_case("mixed")
        flag.unlink()
        self.record.write_text(conf(CURRENT))
        self.run_case("self")
        self.record.write_text(conf(BEFORE))
        for path in (self.root/".upgrade-pending", self.root/".fox-next"):
            path.symlink_to(self.root/"absent")
            self.run_case("pending")
            path.unlink()
        other = self.root/"other"
        os.link(self.record, other)
        self.run_case("hardlink")
        self.record.unlink()
        self.record.symlink_to(other)
        self.run_case("symlink")
        self.record.unlink()
        self.run_case("missing")

    def test_initial_checks_return_to_recovery(self):
        for fault, result in (("space", "72"), ("battery", "73"), ("invalid", "74")):
            self.run_case(fault, result+"\n")


if __name__ == "__main__":
    unittest.main()
