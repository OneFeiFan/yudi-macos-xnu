#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Export a clean Git revision and audit the contents of its source archive."""
import argparse
import hashlib
import json
from pathlib import Path, PurePosixPath
import subprocess
import tarfile
from tempfile import TemporaryDirectory


ROOT = Path(__file__).resolve().parents[1]
RECIPE = "manifests/source-inputs.json"
IGNORED_ROOTS = (".github", "docs", "source", "tools", "tests", "magisk", "vendor", "manifests")
PRIVATE = {".img", ".raw", ".ipsw", ".dmg", ".p12", ".pfx", ".pem",
           ".key", ".kdbx", ".keystore", ".mobileprovision", ".bundle", ".log", ".kext", ".ipa", ".apk", ".bin", ".ips"}


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root)


def require_clean(root):
    changes = git(root, "status", "--porcelain=v1", "--untracked-files=all")
    if changes:
        raise ValueError("Uncommitted paths. Review or archive them first.\n" + changes.decode())
    ignored = git(root, "ls-files", "-z", "-oi", "--exclude-standard", "--", *IGNORED_ROOTS)
    for path in ignored.decode().split("\0"):
        p = PurePosixPath(path)
        if path and "__pycache__" not in p.parts and p.suffix != ".pyc":
            raise ValueError(f"Ignored input under a source directory: {p}")


def inventory(root, rev):
    expected = {}
    for row in git(root, "ls-tree", "-rz", rev).split(b"\0"):
        if not row:
            continue
        fields, name = row.decode().split("\t", 1)
        mode, kind, oid = fields.split()
        path = PurePosixPath(name)
        if kind != "blob" or mode not in {"100644", "100755"}:
            raise ValueError(f"Review external dependency or symbolic link: {name}")
        if (path.suffix.lower() in PRIVATE or {"private", "identity", "inputs"} & set(path.parts)
                or path.name in {"session.json", ".env"} or path.name.startswith(".env.")):
            raise ValueError(f"Private or runtime material in Git: {name}")
        expected[name] = (mode, oid)
    recipe = json.loads(git(root, "show", f"{rev}:{RECIPE}"))
    if recipe.get("schema") != 1 or not recipe.get("groups"):
        raise ValueError("Invalid source input list")
    for group, paths in recipe["groups"].items():
        if not paths or set(paths) - expected.keys():
            raise ValueError(f"Missing tracked input for {group}: {sorted(set(paths)-expected.keys())}")
    listed = set().union(*recipe["groups"].values())
    for directory in recipe.get("complete_trees", []):
        members = {name for name in expected if name.startswith(directory + "/")}
        if not members:
            raise ValueError(f"Missing source directory: {directory}")
        if members - listed:
            raise ValueError(f"Unlisted source inputs in {directory}: {sorted(members - listed)}")
    return expected


def check_archive(archive, expected, algorithm):
    checked = {}
    with tarfile.open(archive, "r:gz") as tar:
        for entry in tar:
            if entry.isdir():
                continue
            if not entry.isfile() or entry.name not in expected or entry.name in checked:
                raise ValueError(f"Unexpected archive member: {entry.name}")
            mode, oid = expected[entry.name]
            if bool(entry.mode & 0o111) != (mode == "100755"):
                raise ValueError(f"Executable bit changed: {entry.name}")
            data = tar.extractfile(entry).read()
            actual = hashlib.new(algorithm, f"blob {len(data)}\0".encode() + data).hexdigest()
            if actual != oid:
                raise ValueError(f"Archive differs from Git: {entry.name}")
            checked[entry.name] = {"mode": mode, "sha256": hashlib.sha256(data).hexdigest()}
    missing = expected.keys() - checked.keys()
    if missing:
        raise ValueError(f"Missing archive members: {sorted(missing)}")
    return checked


def export(root, destination):
    require_clean(root)
    rev = git(root, "rev-parse", "HEAD").decode().strip()
    tree = git(root, "rev-parse", rev + "^{tree}").decode().strip()
    algorithm = git(root, "rev-parse", "--show-object-format").decode().strip()
    expected = inventory(root, rev)
    paths = ("yudi-source.tar.gz", "source.json", "SHA256SUMS")
    if destination.exists():
        raise ValueError(f"Use a new destination: {destination}")
    destination.parent.mkdir(exist_ok=True, parents=True)
    with TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp)
        archive = stage / paths[0]
        git(root, "archive", "--format=tar.gz", "--output", str(archive), rev)
        checked = check_archive(archive, expected, algorithm)
        manifest = dict(schema=1, commit=rev, tree=tree, files=checked)
        (stage / paths[1]).write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n")
        (stage / paths[2]).write_text("".join(
            hashlib.sha256((stage / f).read_bytes()).hexdigest() + "  " + f + "\n"
            for f in paths[:2]))
        require_clean(root)
        if git(root, "rev-parse", "HEAD").decode().strip() != rev:
            raise ValueError("HEAD changed during export")
        destination.mkdir()
        for file in paths:
            (stage / file).rename(destination / file)
    print(f"Checked {len(checked)} tracked files at {rev} (tree {tree})")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path, help="New directory outside the checkout")
    args = parser.parse_args()
    target = args.output.resolve()
    if target == ROOT or ROOT in target.parents:
        parser.error("Choose a directory outside this checkout")
    try:
        export(ROOT, target)
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.error(str(error))
