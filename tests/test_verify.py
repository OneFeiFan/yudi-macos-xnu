#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Lifecycle checks use synthetic inputs and no device, SDK or build tree."""
from copy import deepcopy
import json
from pathlib import Path
import runpy
import subprocess
from tempfile import TemporaryDirectory
from types import SimpleNamespace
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



class MacWorktrees(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.main = self.base / "main"
        self.kernel = self.base / "kernel"
        self.fox = self.base / "fox"
        self.main.mkdir()
        (self.main / "manifests").mkdir()
        (self.main / V["CATALOG"]).write_text(json.dumps(CONFIG))
        self.run_check = V["run"]
        ctx = patch.dict(self.run_check.__globals__, ROOT=self.main)
        ctx.start()
        self.addCleanup(ctx.stop)

    @staticmethod
    def git(root, *args):
        return subprocess.check_output(
            ["git", "-C", str(root), "-c", "user.name=Test", "-c", "user.email=test@example.invalid",
             "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false", *args]).decode().strip()

    def init(self, repo):
        path = getattr(self, repo)
        path.mkdir(exist_ok=True)
        self.git(path, "init", "-q", "-b", V["BRANCHES"][repo])
        nodes, _ = V["repo_catalog"](CONFIG, repo, NODES)
        for node in nodes.values():
            for filename in node.get("required", []):
                f = path / filename
                if f.exists() or filename == "macos/integration":
                    continue
                f.parent.mkdir(exist_ok=True, parents=True)
                f.write_text("fixture\n")
        if repo == "kernel":
            (path / "patches/fixes/series.json").write_text('{"common": [], "fki": []}')
        if repo == "fox":
            (path / "macos/versions.json").write_text(json.dumps(dict(integration="a"*40, fki="b"*40)))
            self.git(path, "update-index", "--add", "--cacheinfo", "160000," + "a"*40 + ",macos/integration")
            (path / "macos/integration").mkdir()
        self.git(path, "add", ".")
        self.git(path, "commit", "-qm", "fixture")

    def check(self, repo, mode="plan", base=None, rev=None):
        return self.run_check(SimpleNamespace(mode=mode, repo=repo, kernel=self.kernel, fox=self.fox,
                                              base=base, rev=rev))

    def test_independent_worktrees_and_optional_fixes(self):
        self.init("kernel")
        series = self.kernel / "patches/fixes/series.json"
        diff = series.with_name("demo.diff")
        diff.write_text("new")
        self.assertTrue(self.check("kernel")["issues"])
        series.write_text('{"common":[{"file":"demo.diff"}],"fki":[]}')
        result = self.check("kernel")
        self.assertFalse(result["issues"] or result["checks"] or result["main_consumers"])
        self.assertEqual(result["direct"], ["fki-fixes"])
        (self.kernel / "source/test.c").write_text("new")
        self.assertIn("gpu", self.check("kernel")["main_consumers"])
        (self.kernel / "patches/series").write_text("old")
        self.assertTrue(self.check("kernel")["issues"])
        self.assertFalse(self.fox.exists())

    def test_android_and_wrong_upstream_refused_without_switch(self):
        self.init("kernel")
        self.git(self.kernel, "branch", "pad6max")
        with self.assertRaises(ValueError):
            self.check("kernel", base="pad6max", rev="HEAD")
        self.git(self.kernel, "switch", "-q", "pad6max")
        dirty = self.kernel / "source/Makefile"
        dirty.write_text("Android only")
        with self.assertRaises(ValueError):
            self.check("kernel")
        self.assertEqual(self.git(self.kernel, "branch", "--show-current"), "pad6max")
        self.assertEqual(dirty.read_text(), "Android only")
        self.init("main")
        self.assertFalse(self.check("main")["issues"])
        result = self.check("all")
        self.assertTrue(result["issues"])
        self.assertFalse(result["repositories"]["main"]["issues"])

    def test_fox_pair_is_scoped_to_selected_snapshot(self):
        self.init("fox")
        (self.fox / "macos/versions.json").write_text(json.dumps(dict(integration="c"*40, fki="b"*40)))
        result = self.check("fox")
        self.assertTrue(result["issues"])
        self.assertEqual(result["main_consumers"], ["pair"])
        self.assertFalse(self.check("fox", "sync", "HEAD", "HEAD")["issues"])
        (self.fox / "macos/ramdisk/system/bin/yudi-launch.sh").unlink()
        self.assertTrue(any("fox-stock" in s for s in self.check("fox")["issues"]))

    def test_deleted_references_are_not_waived_by_cache(self):
        self.init("kernel")
        old = self.kernel / "tools/old.sh"
        old.write_text("true")
        caller = old.with_name("caller.sh")
        caller.write_text("sh tools/old.sh\n")
        self.git(self.kernel, "add", "tools")
        self.git(self.kernel, "commit", "-qm", "add")
        self.git(self.kernel, "rm", "-q", "tools/old.sh")
        self.git(self.kernel, "commit", "-qm", "remove")
        first = self.check("kernel", "sync", "HEAD~1", "HEAD")
        self.assertEqual(len(first["references"]), 1)
        again = self.check("kernel", "sync", "HEAD~1", "HEAD")
        self.assertTrue(again["references_reused"] and again["issues"])
        caller.write_text("true")
        self.git(self.kernel, "commit", "-qam", "migrate")
        fixed = self.check("kernel", "sync", "HEAD~2", "HEAD")
        self.assertFalse(fixed.get("references_reused") or fixed["issues"])

    def test_moving_heads_are_not_a_release_check(self):
        for repo in V["BRANCHES"]:
            self.init(repo)
        tree = self.git(self.kernel, "rev-parse", "HEAD:source")
        lock = self.main / "manifests/native-rec.json"
        lock.write_text(json.dumps(dict(fki="b"*40, fki_source=tree, launcher_sha256="c"*64)))
        with patch.dict(self.run_check.__globals__, cached=lambda _: "待验证"):
            result = self.check("all", "status")
        self.assertFalse(result["issues"])
        self.assertFalse(result["comparison"]["kernel_head_matches_lock"])
        self.assertTrue(result["comparison"]["kernel_source_at_head_matches_lock"])
        self.assertTrue(result["comparison"]["kernel_pins_agree"])
        self.git(self.fox, "branch", "-m", "main")
        with self.assertRaises(ValueError):
            self.check("fox")
        self.assertFalse(self.check("kernel")["issues"])

    def test_bad_consumer_rejected(self):
        for key, target in [("fki-source", "missing"), ("fki-fixes", "fki")]:
            raw = deepcopy(CONFIG)
            raw["repositories"]["kernel"]["components"][key]["affects"] = [target]
            with self.assertRaises(ValueError):
                V["repo_catalog"](raw, "kernel", NODES)


if __name__ == "__main__":
    unittest.main()
