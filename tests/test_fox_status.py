# SPDX-License-Identifier: MIT
"""Offline status page. No tablet, room for two tiny data files and one C++ fixture."""
from pathlib import Path
import hashlib
import os
import runpy
import subprocess as sp
import tempfile
import unittest

MENU = Path(__file__).resolve().parents[1] / "tools/boot-menu"
PACK = runpy.run_path(str(MENU / "prepare.py"))
PATCH = (MENU / "orangefox.patch").read_text()
SHA = "0123456789abcdef" * 4
BOOT = "01234567-abcd-1234-9876-0123456789ab"
ACTIVE = f"revision=kit-{SHA[:16]}\nlauncher_sha256={SHA}\n"


class FoxStatus(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.exe = Path(tmp.name) / "reader"
        # Replace only the fixed test directory and the Android/UI dependencies.
        lines = PATCH.splitlines()
        start = lines.index("+int GUIAction::yudiStatus(std::string arg)")
        handler = "\n".join(row[1:] for row in lines[start:lines.index("+}", start) + 1])
        assert handler.count('"/data/adb/yudi-macos"') == 1
        handler = handler.replace('"/data/adb/yudi-macos"', "root")
        code = r'''
#include "yudi-once.hpp"
#include <cassert>
#include <iostream>
#include <map>
static const char *root;
static bool yudi_main = true, yudi_requested, ready = true;
struct YudiRecoveryHost { bool ready() { return ::ready; } };
struct GUIAction { int simulate; int yudiStatus(std::string); };
struct PageManager { static std::string GetCurrentPage() { return "yudi_status"; } };
static std::map<std::string,std::string> vars;
struct DataManager {
    static void SetValue(std::string key, std::string value) {
        assert(key=="tw_yudi_summary" || key=="tw_yudi_detail" || key=="tw_yudi_code");
        vars[key] = value;
    }
};
std::string gui_lookup(std::string key, std::string) { return key; }
// Only the dispatcher's Android root gate is mocked. File ownership and mode
// checks in the included header use the actual invoking user's uid and gid.
static int group;
#define getegid() group
''' + handler + r'''
#undef getegid
int main(int argc, char **argv) {
    assert(argc==2);
    root=argv[1];
    GUIAction action{0};
    assert(action.yudiStatus("start") && vars.empty());
    assert(!action.yudiStatus("read") && vars.size()==3);
    std::cout << vars["tw_yudi_summary"] << "|" << vars["tw_yudi_detail"]
              << "|" << vars["tw_yudi_code"] << "\n";
    for (int i=0; i<5; ++i) {
        action.simulate=i==0;
        yudi_main=i!=1;
        yudi_requested=i==2;
        ready=i!=3;
        group=i==4 ? 1 : 0;
        vars["tw_yudi_detail"]="old";
        vars["tw_yudi_code"]="old";
        assert(!action.yudiStatus("read"));
        assert(vars["tw_yudi_summary"]=="yudi_history_blocked");
        assert(vars["tw_yudi_detail"].empty() && vars["tw_yudi_code"].empty());
    }
}
'''
        sp.run(["c++", "-Wall", "-Wextra", "-Werror", "-std=c++14", "-fno-exceptions",
                "-I", MENU, "-x", "c++", "-", "-o", cls.exe],
               text=True, input=code, check=True)
        source = (MENU / "yudi-recovery.sh").read_text()
        cls.writer = source[source.index("record() ("):source.index("publish() {")].replace(
            "0:0:600:1", f"{os.geteuid()}:{os.getegid()}:600:1")

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.active = self.root / "active.conf"
        self.active.write_text(ACTIVE)
        self.active.chmod(0o600)
        self.record = self.root / ".recovery-result"

    def publish(self, step="return", status="returned", reason="none"):
        script = ('set -eu\numask 077\nr=$1 sha=$2 boot=$3 owner=27 step=$4 result_ready=1\n'
                  + self.writer + '\nrecord "$5" "$6"\n')
        sp.run(["sh", "-c", script, "test", self.root, SHA, BOOT, step, status, reason],
               check=True, timeout=5)

    def expect(self, summary, detail="", code=""):
        def snapshot():
            return {f.name: (f.lstat().st_ino, f.lstat().st_mtime_ns) for f in self.root.iterdir()}
        before = snapshot()
        result = sp.run([self.exe, self.root], check=True, text=True, capture_output=True, timeout=3)
        self.assertEqual(result.stdout, f"yudi_history_{summary}|"
                         + (f"yudi_history_{detail}" if detail else "") + f"|{code}\n")
        self.assertEqual(before, snapshot())

    def test_writer_to_page(self):
        self.expect("none")
        self.publish("selection", "running")
        self.expect("open", "wait", "selection")
        self.publish("monitor", "presented")
        self.expect("open", "frame", "monitor")
        self.publish("monitor", "failed", "display-lost")
        self.expect("failed", "display", "monitor / display-lost")
        self.publish("cleanup", "failed", "halt-unconfirmed")
        self.expect("failed", "halt", "cleanup / halt-unconfirmed")
        self.publish()
        (self.root / ".fox-next").write_text("pending")
        self.expect("returned")
        self.active.write_text(ACTIVE.replace(SHA, SHA[:-1]+"a"))
        self.expect("changed")  # same short revision, different complete SHA
        self.active.write_text(ACTIVE)
        (self.root / ".upgrade-pending").mkdir()
        self.expect("bad")

    def test_reject_untrusted_results(self):
        self.publish()
        data = self.record.read_text()
        for text in (data + "reason=none\n", data[:-1], data.replace("YUDI_REC1", "YUDI_REC2"),
                     data.replace("return\n", "launch\n"), data.replace("none", "disk"),
                     data.replace("returned", "presented"), data.replace("returned", "running"),
                     data.replace(BOOT, "a"*36), data.replace("-27\n", "-0\n"),
                     data.replace("returned", "failed"), data.replace("none", "%tw_secret%"),
                     data.replace("\n", "\r\n"), data + "\0", "X" * 321):
            self.record.write_text(text)
            self.expect("bad")
        self.record.write_text(data)
        self.record.chmod(0o644)
        self.expect("bad")
        self.record.chmod(0o600)
        self.active.write_text(ACTIVE + ACTIVE)
        self.expect("bad")
        self.active.write_text(ACTIVE)
        old = self.root / "old"
        os.link(self.record, old)
        self.expect("bad")
        self.record.unlink()
        self.record.symlink_to(old)
        self.expect("bad")
        self.record.unlink()
        os.mkfifo(self.record, 0o600)
        self.expect("bad")

    def test_failure_codes(self):
        self.publish("prepare", "failed", "tracing")
        source = self.record.read_text()
        for detail, reasons in {
            "kit": ["graphics", "unpaired"], "preflight": ["preflight"],
            "disk": ["disk", "ownership", "state", "logs", "collision", "storage"],
            "space": ["space"], "battery": ["battery"],
            "hardware": ["tracing", "trace-instances"], "launch": ["launcher"],
            "display": ["native-exited", "native-timeout", "display-lost"],
            "halt": ["halt-unconfirmed"], "incomplete": ["incomplete-session"],
            "interrupted": ["interrupted"], "unexpected": ["unexpected"], "cleanup": ["cleanup"]
        }.items():
            for reason in reasons:
                self.record.write_text(source.replace("reason=tracing", "reason=" + reason))
                self.expect("failed", detail, "prepare / " + reason)
        for reason in ("none", "unknown", "input %tw_private%", "bad\tvalue"):
            self.record.write_text(source.replace("reason=tracing", "reason=" + reason))
            self.expect("bad")


class StatusKit(unittest.TestCase):
    def test_menu_and_ramdisk_pairing(self):
        # Use only the yudi hunks so this check also works without OrangeFox.
        check = runpy.run_path(str(MENU / "check-ramdisk.py"))
        with tempfile.TemporaryDirectory() as tmp:
            kit, root = Path(tmp) / "kit", Path(tmp) / "root"
            kit.mkdir()
            sums = []
            def put(name, data, executable=False):
                p = root / name
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_bytes(data)
                if executable:
                    p.chmod(0o755)
                return p
            def bind(name, data):
                sums.append(hashlib.sha256(data).hexdigest() + "  " + name + "\n")
            source = PACK["source_patch"]()
            (kit / PACK["PATCH"]).write_bytes(source)
            bind(PACK["PATCH"], source)
            for command in check["COMMANDS"]:
                put("system/bin/" + command, b"tool", True)
            for name in check["OVERLAY"]:
                data = ((MENU / name).read_bytes() if name == "yudi-recovery.sh" else b"tool")
                put("system/bin/" + name, data, True)
                bind(check["PREFIX"] + name, data)
            for name in ("fsync", "ln", "printf"):
                put("system/bin/"+name, b"tool", True)
            # Like the recovery binary below, use a marker in the standalone fixture.
            # With the device tree, test the actual selector against its ramdisk lock.
            selector_data = b"restore-reviewed"
            if device := os.getenv("YUDI_FOX_DEVICE"):
                macos = Path(device) / "macos"
                rel = "system/bin/yudi-select.sh"
                selector_data = (macos / "ramdisk" / rel).read_bytes()
                digest = hashlib.sha256(selector_data).hexdigest()
                self.assertIn(f"{digest}  {rel}", (macos / "ramdisk.sha256").read_text().splitlines())
            for name, data in (("yudi-select.sh", selector_data),
                               ("yudi-storage.sh", (MENU / "storage/preflight.sh").read_bytes())):
                put("system/bin/" + name, data, True)
                bind(check["PREFIX"] + name, data)
            (kit / "SHA256SUMS").write_text("".join(sums))
            binary = put("system/bin/recovery", b"yudiHost /system/bin/yudi-recovery.sh tw_yudi_automated "
                         b"yudiStatus .recovery-result YUDI_REC1 yudiRestore "
                         b"/system/bin/yudi-select.sh restore-reviewed", True)
            put("system/lib64/libminuitwrp.so", b"yudi_display_handoff yudi_touch_ready drmDropMaster")
            put("init.recovery.service.rc", b"service recovery /system/bin/recovery")
            def additions(name):
                chunk = PATCH.split("+++ b/" + name + "\n", 1)[1].split("--- a/", 1)[0]
                return "\n".join(l[1:] for l in chunk.splitlines() if l.startswith("+"))
            buttons, pages = additions(PACK["FILES"][1]).split('<page name="yudi_native">')
            xml = ('<pages><page name="reboot"><listbox>' + buttons +
                   '</listbox></page><page name="yudi_native">' + pages + '</pages>')
            menu = put("twres/pages/reboot.xml", xml.encode())
            for code, lang in zip(("en", "zh_CN"), PACK["FILES"][2:4]):
                words = additions(lang)
                put("twres/languages/" + code + ".xml", words.encode())
            verify = lambda: check["check"](kit, root)
            self.assertEqual(verify(), [])
            menu.write_text(xml.replace('function="yudiStatus"', 'function="reboot"'))
            self.assertIn("Missing or unsafe read-only history page", verify())
            menu.write_text(xml.replace('function="yudiRestore">preview', 'function="yudiRestore">apply'))
            self.assertIn("Unsafe restore confirmation", verify())
            menu.write_text(xml)
            selector = root/"system/bin/yudi-select.sh"
            good = selector.read_bytes()
            selector.write_bytes(good+b"# wrong version")
            self.assertIn("invalid recovery helper: yudi-select.sh", verify())
            selector.write_bytes(good)
            labels = root / "twres/languages/zh_CN.xml"
            labels.write_text(words.replace("重启到 Android 后检查 macOS", "仅检查"))
            self.assertTrue(any("disclose" in failure for failure in verify()))
            labels.write_text(words)
            binary.write_bytes(binary.read_bytes().replace(b"yudiStatus", b""))
            self.assertIn("missing recovery history reader", verify())


if __name__ == "__main__":
    unittest.main()
