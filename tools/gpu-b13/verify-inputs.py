#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline comparison with the B13 instrumented input manifest, no device needed."""
from hashlib import sha256
import json
from pathlib import Path
from subprocess import run
import sys
from tempfile import TemporaryDirectory

root = Path(__file__).resolve().parents[2]
manifest = json.loads((root / "manifests/host-m2v-b13-20261219.json").read_text())


def verify(folder, section):
    for name, want in manifest[section].items():
        path = folder / name
        if sha256(path.read_bytes()).hexdigest() != want:
            raise ValueError(f"B13 input changed: {name}")
    print(f"{section}: {len(manifest[section])} matched")


verify(root, "candidate_input_sha256")
with TemporaryDirectory() as tmp:
    dest = Path(tmp) / "instrumented"
    run([sys.executable, "-B", root / "tools/gpu-b13/prepare.py", dest], check=True)
    verify(dest, "guest_input_sha256")
    gpu = dest / "source/xnulinux/gpu"
    run([sys.executable, "-B", gpu / "xnu-m2v-remote/gen.py",
         gpu / "xnu-cpu-metal/src/xnu-m2v-bridge/include/xnu_m2v.h", tmp], check=True)
    verify(Path(tmp), "host_wire_sha256")
