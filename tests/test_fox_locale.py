# SPDX-License-Identifier: GPL-3.0-or-later
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "tools/boot-menu/locale/user-language.sh"


class LocaleTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name) / "desktop"
        self.home.mkdir()
        self.backup = self.home / ".yudi-AppleLanguages-v1"
        self.prefs = self.home / "prefs"
        self.original = ["en", "fr-CA", "de_DE"]
        self.prefs.write_text(json.dumps(self.original))
        stub = self.home / "defaults"
        stub.write_text('''#!/usr/bin/env python3
import os, json, sys, pathlib
p=pathlib.Path(os.environ["HOME"])/"prefs"
op,domain,key,*args=sys.argv[1:]
assert domain=="NSGlobalDomain"
if op=="read" and key=="AppleLocale":
    print("en_US")
elif key=="AppleLanguages" and op=="read-type":
    print("Type is array")
elif key=="AppleLanguages" and op=="read":
    print("(\\n    "+",\\n    ".join(json.dumps(x) for x in json.loads(p.read_text()))+"\\n)")
else:
    assert op=="write" and key=="AppleLanguages" and args[0]=="-array"
    if os.getenv("FAIL_WRITE"): sys.exit(1)
    p.write_text(json.dumps(args[1:]))
''')
        stub.chmod(0o700)
        self.script = SCRIPT.read_text().replace("/Users/", str(self.home.parent)+"/")
        self.script = self.script.replace("/usr/bin/defaults", str(stub))
        for exe in ("id", "stat", "pgrep"):
            self.script = self.script.replace("/usr/bin/"+exe, "mock_"+exe)
        self.script = '''
mock_id() { if [ "$1" = -un ]; then echo desktop; else echo "$uid_test"; fi; }
mock_stat() { case "$3" in /dev/console) echo "$console";; *) echo "$uid_test";; esac; }
mock_pgrep() { test "$finder" = yes; }
''' + self.script

    def call(self, *args, ok=True, **extra):
        env=dict(HOME=str(self.home), PATH=os.environ["PATH"], console="501", uid_test="501", finder="yes")
        result=subprocess.run(["sh","-s","--",*args],input=self.script,text=True,
                              env={**env, **extra},capture_output=True,timeout=5)
        self.assertEqual(result.returncode==0,ok,result.stderr)
        return result.stdout

    def test_default_and_replay(self):
        before=set(self.home.iterdir())
        self.assertIn("en_US", self.call())
        self.assertEqual(set(self.home.iterdir()),before)
        self.call("apply")
        self.assertEqual(json.loads(self.prefs.read_text()), ["zh-Hans", *self.original])
        self.assertIn("unchanged", self.call("apply"))
        self.call("restore")
        self.assertEqual(json.loads(self.prefs.read_text()), self.original)
        self.assertEqual(set(self.home.iterdir()),before)

    def test_desktop_guards(self):
        for args in [dict(uid_test="0",console="0"),dict(console="502"),dict(finder="no")]:
            self.call("apply",ok=False,**args)
        self.call("restore",ok=False)

    def test_existing_and_later_changes(self):
        self.prefs.write_text('["en", "zh-Hant-TW"]')
        self.assertIn("unchanged", self.call("apply"))
        self.call("restore",ok=False)
        self.prefs.write_text('["en"]')
        self.call("apply")
        self.prefs.write_text('["zh-Hans", "ja"]')
        self.call("restore",ok=False)
        self.assertEqual(json.loads(self.prefs.read_text()), ["zh-Hans", "ja"])

    def test_bad_input_and_failed_write(self):
        self.prefs.write_text('["en", "-bad"]')
        self.call("apply",ok=False)
        self.prefs.write_text('["en"]')
        self.call("apply",ok=False,FAIL_WRITE="1")
        self.call("restore")
        self.assertEqual(json.loads(self.prefs.read_text()), ["en"])

    def test_move_explicit_simplified_without_losing_region(self):
        for tag in ("zh-Hans", "zh-Hans-CN", "zh_Hans_SG"):
            with self.subTest(tag=tag):
                old=["zh-Hant-TW", "en-GB", "yue-HK", tag, "fr-CA"]
                self.prefs.write_text(json.dumps(old))
                self.assertIn("chinese-present",self.call("apply"))
                self.assertFalse(self.backup.exists())
                self.call("prefer-hans")
                self.assertEqual(json.loads(self.prefs.read_text()),[tag,*old[:3],"fr-CA"])
                self.assertIn("simplified-first",self.call("prefer-hans",FAIL_WRITE="1"))
                self.call("restore")
                self.assertEqual(json.loads(self.prefs.read_text()),old)
                self.assertFalse(self.backup.exists())

    def test_insert_beside_traditional_or_move_only_first_variant(self):
        for old,want in [
            (["en","zh-Hant-HK"],["zh-Hans","en","zh-Hant-HK"]),
            (["ja","zh-Hans-CN","fr","zh-Hans"],["zh-Hans-CN","ja","fr","zh-Hans"]),
        ]:
            with self.subTest(old=old):
                self.prefs.write_text(json.dumps(old))
                self.call("prefer-hans")
                self.assertEqual(json.loads(self.prefs.read_text()),want)
                self.call("restore")
                self.assertEqual(json.loads(self.prefs.read_text()),old)
        self.prefs.write_text('["zh-Hans-CN", "en"]')
        self.assertIn("simplified-first",self.call("prefer-hans",FAIL_WRITE="1"))
        self.assertFalse(self.backup.exists())

    def test_prefer_refuses_later_changes_or_invalid_backup(self):
        self.prefs.write_text('["en","zh-Hans","fr"]')
        self.call("prefer-hans")
        saved=self.backup.read_text()
        self.prefs.write_text('["zh-Hans","fr","en"]')
        self.call("restore",ok=False)
        self.assertEqual(self.backup.read_text(),saved)
        self.assertEqual(json.loads(self.prefs.read_text()),["zh-Hans","fr","en"])
        self.prefs.write_text('["zh-Hans","en","fr"]')
        for contents in ("en\nzh-Hans\nfr\n", "# prefer-hans 3\nen\nzh-Hans\nfr\n",
                         "# prefer-hans 2\nja\nzh-Hans\nfr\n", "# prefer-hans 0\n--help\n",
                         "en\nfr\n\n", "# prefer-hans 2\n"):
            with self.subTest(contents=contents):
                self.backup.write_text(contents)
                self.call("restore",ok=False)
                self.assertEqual(self.backup.read_text(),contents)
                self.assertEqual(json.loads(self.prefs.read_text()),["zh-Hans","en","fr"])
        self.backup.write_text(saved)
        self.call("restore")
        self.assertEqual(json.loads(self.prefs.read_text()),["en","zh-Hans","fr"])

    def test_legacy_and_interrupted_prefer(self):
        self.backup.write_text("fr-CA\nen\n")
        self.prefs.write_text('["zh-Hans","fr-CA","en"]')
        self.call("restore")
        self.assertEqual(json.loads(self.prefs.read_text()),["fr-CA","en"])
        self.prefs.write_text('["zh-Hant","fr"]')
        self.call("prefer-hans",ok=False,FAIL_WRITE="1")
        self.assertTrue(self.backup.exists())
        self.call("restore",FAIL_WRITE="1")
        self.assertFalse(self.backup.exists())
        self.assertEqual(json.loads(self.prefs.read_text()),["zh-Hant","fr"])


if __name__ == "__main__":
    unittest.main()
