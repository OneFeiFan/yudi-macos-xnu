"""Exercise the source exporter in an isolated repository, without a remote."""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import runpy
import subprocess
import tarfile
import tempfile
import unittest


EXPORT = runpy.run_path(str(Path(__file__).resolve().parents[1] / "tools/export-source.py"))["export"]


class SourceSnapshot(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", "-c", "user.name=Fixture",
                                        "-c", "user.email=fixture@example.invalid",
                                        "-c", "commit.gpgsign=false", *args], cwd=self.root)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "repo"
        self.target = Path(temp.name) / "export"
        self.root.mkdir()
        self.git("init", "-q")
        (self.root/"source").mkdir()
        (self.root/"manifests").mkdir()
        (self.root/"manifests/source-inputs.json").write_text(json.dumps({
            "schema": 1, "complete_trees": ["source"], "groups": {"display": ["source/frame.c"]}}))
        (self.root/"source/frame.c").write_text("/* exported */\n")
        (self.root/"source/frame.c").chmod(0o755)
        (self.root/".gitignore").write_text("private/\n*.inc\n")
        self.git("add", ".")
        self.git("update-index", "--chmod=+x", "source/frame.c")
        self.git("commit", "-qm", "fixture")

    def test_only_tracked_files_and_modes(self):
        (self.root/"private").mkdir()
        (self.root/"private/sample").write_text("fixture")
        with contextlib.redirect_stdout(io.StringIO()):
            EXPORT(self.root, self.target)
        info = json.loads((self.target/"source.json").read_text())
        self.assertEqual(info["commit"], self.git("rev-parse", "HEAD").decode().strip())
        with tarfile.open(self.target/"yudi-source.tar.gz") as tar:
            paths = [m.name for m in tar if m.isfile()]
            self.assertEqual(set(paths), {".gitignore", "source/frame.c", "manifests/source-inputs.json"})
            self.assertEqual(set(info["files"]), set(paths))
            self.assertEqual(info["files"]["source/frame.c"]["mode"], "100755")
            self.assertTrue(tar.getmember("source/frame.c").mode & 0o111)
            for name in paths:
                self.assertEqual(info["files"][name]["sha256"],
                                 hashlib.sha256(tar.extractfile(name).read()).hexdigest())
        with self.assertRaisesRegex(ValueError, "new destination"):
            EXPORT(self.root, self.target)

    def test_rejects_omitted_work(self):
        for name, reason in (("source/new.cc", "Uncommitted"), ("source/local.inc", "Ignored input"),
                             ("source/frame.c", "Uncommitted")):
            p = self.root / name
            p.write_text("edited\n")
            with self.assertRaisesRegex(ValueError, reason):
                EXPORT(self.root, self.target)
            self.assertFalse(self.target.exists())
            if name != "source/frame.c":
                p.unlink()
        self.git("add", "source/frame.c")
        with self.assertRaisesRegex(ValueError, "Uncommitted"):
            EXPORT(self.root, self.target)

    def test_rejects_missing_dependency_even_after_commit(self):
        self.git("rm", "-q", "source/frame.c")
        self.git("commit", "-qm", "remove required input")
        with self.assertRaisesRegex(ValueError, "Missing tracked input"):
            EXPORT(self.root, self.target)

    def test_rejects_unlisted_header_in_complete_tree(self):
        (self.root/"source/detail").mkdir()
        (self.root/"source/detail/frame.h").write_text("/* new dependency */")
        self.git("add", "source/detail/frame.h")
        self.git("commit", "-qm", "add unlisted input")
        with self.assertRaisesRegex(ValueError, "Unlisted source inputs.*source/detail/frame.h"):
            EXPORT(self.root, self.target)
        self.assertFalse(self.target.exists())

    def test_rejects_missing_complete_tree(self):
        path = self.root/"manifests/source-inputs.json"
        data = json.loads(path.read_text())
        data["complete_trees"].append("source/missing")
        path.write_text(json.dumps(data))
        self.git("add", "manifests/source-inputs.json")
        self.git("commit", "-qm", "list missing directory")
        with self.assertRaisesRegex(ValueError, "Missing source directory"):
            EXPORT(self.root, self.target)

    def test_rejects_committed_runtime_files(self):
        (self.root/"private").mkdir()
        (self.root/"private/file").write_text("fixture")
        self.git("add", "-f", "private/file")
        self.git("commit", "-qm", "simulate accidental staging")
        with self.assertRaisesRegex(ValueError, "Private or runtime"):
            EXPORT(self.root, self.target)
        self.assertFalse(self.target.exists())

    def test_rejects_export_ignore(self):
        (self.root/".gitattributes").write_text("source/frame.c export-ignore\n")
        self.git("add", ".gitattributes")
        self.git("commit", "-qm", "simulate incomplete archive")
        with self.assertRaisesRegex(ValueError, "Missing archive members"):
            EXPORT(self.root, self.target)
        self.assertFalse(self.target.exists())
