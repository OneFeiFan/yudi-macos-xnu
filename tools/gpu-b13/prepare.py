#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Make a separate instrumented GPU source tree from the B13 snapshot."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MANIFEST = json.loads((HERE / "overlay.json").read_text())


def verify(root, runtime, column):
    for name, digests in MANIFEST.items():
        if name.startswith("crates/") != runtime:
            continue
        entry = root / name
        got = sha256(entry.read_bytes()).hexdigest() if entry.is_file() else None
        if got != digests[column]:
            raise ValueError(f"Unexpected input or output for {name}")


def prepare(destination):
    if destination.exists() or ROOT == destination or ROOT in destination.parents:
        raise ValueError("Use an unused directory outside the source tree")
    destination.parent.mkdir(parents=True, exist_ok=True)
    verify(ROOT, False, 0)
    with TemporaryDirectory(dir=destination.parent) as tmp:
        stage = Path(tmp) / "stage"
        for directory in ("source/xnulinux/gpu", "tools/gpu-b13"):
            shutil.copytree(ROOT / directory, stage / directory,
                            ignore=shutil.ignore_patterns("__pycache__", "target", ".git"))
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        env["GIT_CEILING_DIRECTORIES"] = tmp
        subprocess.run(["git", "apply", "--no-index", "--whitespace=nowarn",
                        HERE / "instrumented.patch"], cwd=stage, env=env, check=True)
        verify(stage, False, 1)
        stage.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--check-runtime", action="store_true",
                        help="Only verify an already patched m2v-vendor-local directory")
    args = parser.parse_args()
    if args.check_runtime:
        verify(args.directory, True, 1)
    else:
        prepare(args.directory.resolve())
