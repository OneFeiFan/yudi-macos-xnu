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


def prepare(destination, loans=False):
    in_output = loans and (ROOT / "out") in destination.parents
    if destination.exists() or ROOT == destination or (ROOT in destination.parents and not in_output):
        raise ValueError("Use an unused directory outside the source tree or out/ for loan experiments")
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
        if loans:
            extras = ROOT / "source/xnulinux/fki-memory"
            subprocess.run(["git", "apply", "--no-index", "--whitespace=error",
                            extras / "renderer.patch"], cwd=stage, env=env, check=True)
            bridge = stage / "source/xnulinux/gpu/xnu-cpu-metal/src/xnu-m2v-bridge/src"
            shutil.copyfile(extras / "fki_render.rs", bridge / "fki_render.rs")
        stage.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    parser.add_argument("--check-runtime", action="store_true",
                        help="Only verify an already patched m2v-vendor-local directory")
    parser.add_argument("--fki-loans", action="store_true",
                        help="Include the experimental page-aligned renderer and submit receipts")
    args = parser.parse_args()
    if args.fki_loans and args.check_runtime:
        parser.error("--fki-loans applies during staging only")
    if args.check_runtime:
        verify(args.directory, True, 1)
    else:
        prepare(args.directory.resolve(), args.fki_loans)
