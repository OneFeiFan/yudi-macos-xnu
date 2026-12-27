#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Pin the rest of the Android tree. Never reset or edit an external checkout."""
from pathlib import Path
import os
import re
import subprocess as sp
import sys

REFS = Path(__file__).with_name("fox16.refs")


def git(folder, *args):
    return sp.check_output(["git", "--no-optional-locks", "-C", folder, *args])


def check(base, out, *, revisions_only=False):
    pinned = {}
    for line in REFS.read_text().splitlines():
        rev, path = line.split("  ")
        if not re.fullmatch("[0-9a-f]{40}", rev) or not re.fullmatch("[a-zA-Z0-9_./+-]+", path):
            raise ValueError("Invalid OrangeFox dependency pin")
        if path in pinned or path.startswith("/") or ".." in Path(path).parts:
            raise ValueError(f"Invalid project: {path}")
        pinned[path] = rev
    actual = set((base / ".repo/project.list").read_text().splitlines())
    actual -= {"bootable/recovery", "system/vold", "device/xiaomi/yudi"}
    if set(pinned) != actual:
        raise ValueError(f"Unexpected project set: {sorted(actual ^ set(pinned))}")
    if not revisions_only:
        out.mkdir()
    restored = 0
    for name, rev in pinned.items():
        project = base / name
        if git(project, "rev-parse", "HEAD").decode().strip() != rev:
            raise ValueError(f"Expected {name} at {rev}")
        if revisions_only:
            continue
        # Include staged and unstaged changes. Only ordinary modified files
        # have a safe one-to-one replacement in the isolated build view.
        delta = git(project, "diff", "--no-renames", "--name-status", "-z", "HEAD").split(b"\0")[:-1]
        for i in range(0, len(delta), 2):
            rel = Path(os.fsdecode(delta[i + 1]))
            src = project / rel
            if (delta[i] != b"M" or not src.is_file() or src.resolve() != src
                    or not src.is_relative_to(project) or "\n" in str(rel)):
                raise ValueError(f"Use a clean build input for {name}/{rel}")
            mode = git(project, "ls-tree", rev, "--", str(rel)).split(b" ", 1)[0]
            if mode not in (b"100644", b"100755"):
                raise ValueError(f"Unexpected file type: {src}")
            dst = out / name / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(git(project, "cat-file", "blob", f"{rev}:{rel}"))
            dst.chmod(int(mode, 8) & 0o777)
            restored += 1
    print("Pinned projects", len(pinned), "isolated replacement files", restored)


if __name__ == "__main__":
    check(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(),
          revisions_only=sys.argv[3:] == ["--revisions-only"])
