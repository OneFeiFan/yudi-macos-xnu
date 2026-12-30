#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Lifecycle checks use synthetic inputs and no device, SDK or build tree."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
V = runpy.run_path(str(ROOT / "tools/verify.py"))
CONFIG = json.loads((ROOT / V["CATALOG"]).read_bytes())
NODES = V["catalog"](CONFIG)


class Lifecycle(unittest.TestCase):
    def test_separate_migration_and_reproduction(self):
        current = {p for node in NODES.values() for p in node.get("required", [])}
        self.assertFalse(V["inspect_entries"](NODES, current))
        current.remove("tools/boot-menu/recovery-kit.py")
        current.add("vendor/anland/daemon/reintroduced.c")
        result = V["inspect_entries"](NODES, current)
        self.assertTrue(any("recovery-kit.py" in s for s in result))
        self.assertTrue(any("reintroduced.c" in s for s in result))
        self.assertEqual(len(result), 2)
        self.assertIn("shared-rec", NODES["desktop"]["needs"])

    def test_invalid_lifecycle(self):
        for key, change in [
                ("anland", {"until": ""}), ("legacy-menu", {"replacement": "missing"}),
                ("desktop", {"needs": ["android-desktop"]}), ("gpu", {"needs": ["kernel"]}),
                ("management", {"required": ["../private"]}), ("pair", {"checks": ["arbitrary"]})]:
            with self.subTest(key=key):
                data = deepcopy(CONFIG)
                data["components"][key].update(change)
                with self.assertRaises(ValueError):
                    V["catalog"](data)

    def test_docs_and_embedded_assets(self):
        self.assertFalse(V["impact"](NODES, {"README.md", "docs/SOURCE-RELEASE.md"}, CONFIG["documents"])["review"])
        self.assertIn("host", V["impact"](NODES, {"docs/REC-LOCALE.md"})["direct"])
        self.assertEqual(V["impact"](NODES, {"new/unknown.c"})["review"], ["new/unknown.c"])

    def test_recording_is_separate_from_rendering(self):
        r = V["impact"](NODES, {"tools/guest-tests/accept/watch-rec.sh"})
        self.assertEqual((r["direct"], r["downstream"], r["checks"]), (["capture"], [], ["capture"]))
        s = V["impact"](NODES, {"tools/gpu-native/guest/YudiGpu.cpp"})
        self.assertTrue({"kernel", "payload", "desktop", "pair"} <= set(s["downstream"]))

    def test_script_still_uses_removed_sibling(self):
        entries = {"tools/build.sh": 'python3 "$here/recovery-kit.py"\n',
                   "tools/use.py": "file = HERE / 'recovery-kit.py'\n",
                   ".github/workflows/a.yml": "run: python3 tools/recovery-kit.py\n",
                   "docs/old.md": "tools/recovery-kit.py",
                   "tools/old.sh": "# tools/recovery-kit.py\n"}
        hits = V["references"]({"tools/recovery-kit.py"}, entries, entries.__getitem__)
        self.assertEqual(len(hits), 3)
        self.assertFalse(V["references"]({"other/recovery-kit.py"}, entries, entries.__getitem__))

    def test_review_expires_without_hiding_another_caller(self):
        config = {"review_groups": [dict(callers=["tools/build.sh"], removed=["tools/old.py"],
                                         reason="retire the old branch")]}
        files = {"tools/build.sh": "python3 tools/old.py", "tools/other.sh": "python3 tools/old.py"}
        self.assertEqual(len(V["reviews"](config, files.keys(), files.__getitem__)[0]["hits"]), 1)
        files["tools/build.sh"] = "true"
        self.assertFalse(V["reviews"](config, files.keys(), files.__getitem__)[0]["hits"])
        self.assertEqual(len(V["references"]({"tools/old.py"}, files, files.__getitem__)), 1)

    def test_source_boundaries(self):
        recipe = {"schema": 1, "groups": {"demo": ["tools/missing"]}, "complete_trees": ["tools"]}
        issues = V["inventory_problems"](recipe, {"private/disk.img", "tools/not-listed"})
        self.assertEqual(len(issues), 3)

    def test_reuse_and_invalidate(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            for name in ("tools/verify.py", *V["CHECKS"]["capture"]):
                f = root / name
                f.parent.mkdir(exist_ok=True, parents=True)
                f.write_text("# synthetic input\n")
            check = V["cached"]
            with patch.dict(check.__globals__, ROOT=root, commit=lambda _: "example"):
                self.assertEqual(check("capture"), "待验证")
                self.assertEqual(check("capture", True), "通过")
                self.assertEqual(check("capture", True), "复用")
                (root / "tools/guest-tests/accept/watch-rec.sh").write_text("# updated")
                self.assertEqual(check("capture"), "待验证")
                (root / V["CHECKS"]["capture"][0]).write_text("raise SystemExit(1)")
                self.assertEqual(check("capture", True), "失败")
                self.assertEqual(check("capture"), "待验证")

    def test_working_and_committed_inputs_are_separate(self):
        with TemporaryDirectory() as td:
            root = Path(td)
            def git(*args):
                subprocess.run(["git", "-C", td, "-c", "user.name=Test",
                                "-c", "user.email=test@example.invalid",
                                "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
                                *args], check=True, stdout=subprocess.DEVNULL)
            git("init", "-q")
            (root / "tools").mkdir()
            p = root / "tools/demo.sh"
            p.write_text("initial")
            git("add", "tools/demo.sh")
            git("commit", "-qm", "fixture")
            p.write_text("next")
            git("add", "tools/demo.sh")
            q = root / "tools/new.sh"
            q.write_text("local")
            snapshot = V["snapshot"]
            with patch.dict(snapshot.__globals__, ROOT=root):
                rev = V["commit"]("HEAD")
                files, read, delta, extra = snapshot(None, rev)
                self.assertEqual(delta, {"tools/demo.sh", "tools/new.sh"})
                self.assertEqual(extra, {"tools/new.sh"})
                self.assertEqual(read("tools/demo.sh"), "next")
                files, read, delta, extra = snapshot(rev, rev)
                self.assertFalse(delta or extra)
                self.assertNotIn("tools/new.sh", files)
                self.assertEqual(read("tools/demo.sh"), "initial")


if __name__ == "__main__":
    unittest.main()
