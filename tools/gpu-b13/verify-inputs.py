#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline comparison with the B13 instrumented input manifest, no device needed."""
import argparse
from hashlib import sha256
import json
from os.path import normpath
from pathlib import Path
import shlex
from subprocess import run
import sys
from tempfile import TemporaryDirectory

root = Path(__file__).resolve().parents[2]


def verify(folder, manifest, section):
    for name, want in manifest[section].items():
        path = folder / name
        if sha256(path.read_bytes()).hexdigest() != want:
            raise ValueError(f"B13 input changed: {name}")
    print(f"{section}: {len(manifest[section])} matched")


def verify_arm_host(folder):
    # B13 draw batching, path-normalized .d inventory. Only the two local trees
    # are covered here. --locked and the pinned toolchain cover other inputs.
    expected = "84adaae33b85bbf53935932ac4b94f6a69cc855cbe99b8eb500f0d0f9fff9ef7"
    depfile = folder / "target/aarch64-unknown-linux-gnu/release/libxnu_m2v.d"
    sources = {}
    stages = set()
    for name in shlex.split(depfile.read_text().split(": ", 1)[1]):
        path = Path(name).resolve(strict=True)
        parts = path.relative_to(folder).parts
        if len(parts) < 3 or not parts[0].startswith("src.") or parts[1] not in {
                "m2v-vendor-local", "xnu-m2v-bridge"}:
            raise ValueError(f"Unexpected B13 dependency: {path}")
        stages.add(parts[0])
        key = "/".join(parts[1:])
        if key not in sources:
            sources[key] = sha256(path.read_bytes()).hexdigest()
    digest = sha256(json.dumps(sources, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if len(stages) != 1 or len(sources) != 983 or digest != expected:
        raise ValueError(f"B13 dependency mismatch: {len(stages)} stages, {len(sources)} files, {digest}")
    print(f"arm64 release dependencies: {len(sources)} matched, sha256={digest}")


def verify_source():
    # The diagnostic patch creates headers which cannot be listed as regular Git files.
    manifest = json.loads((root / "manifests/host-m2v-b13-20261219.json").read_text())
    recipe = json.loads((root / "manifests/source-inputs.json").read_text())
    listed = set().union(*recipe["groups"].values())
    overlay = json.loads((root / "tools/gpu-b13/overlay.json").read_text())
    required = {"tools/gpu-b13/instrumented.patch", "tools/gpu-b13/overlay.json",
                "tools/gpu-b13/runtime.patch", "source/xnulinux/gpu/xnu-m2v-remote/gen.py"}
    required.update(name for name, pair in overlay.items() if name.startswith("source/") and pair[0])
    required.update(map(normpath, manifest["candidate_input_sha256"]))
    for name, digest in manifest["guest_input_sha256"].items():
        key = normpath(name)
        if overlay.get(key) != [None, digest]:
            required.add(key)
    if required - listed:
        raise ValueError(f"Unlisted B13 inputs: {sorted(required - listed)}")

    # The archived B13 header had a second, host-only DMA16 argument.
    # Pin the current shared header in the overlay without rewriting the record.
    header = "source/xnulinux/gpu/xnu-m2v-remote/xnu-map.h"
    manifest["guest_input_sha256"][header] = overlay[header][1]
    # Keep the original B13 record intact. The current guest elides repeated state.
    plugin_path = next(k for k in manifest["guest_input_sha256"] if k.endswith("/XnuCpuMetalPlugin.mm"))
    manifest["guest_input_sha256"][plugin_path] = overlay[normpath(plugin_path)][1]
    verify(root, manifest, "candidate_input_sha256")
    with TemporaryDirectory() as tmp:
        dest = Path(tmp) / "instrumented"
        run([sys.executable, "-B", root / "tools/gpu-b13/prepare.py", dest], check=True)
        verify(dest, manifest, "guest_input_sha256")
        gpu = dest / "source/xnulinux/gpu"
        run([sys.executable, "-B", gpu / "xnu-m2v-remote/gen.py",
             gpu / "xnu-cpu-metal/src/xnu-m2v-bridge/include/xnu_m2v.h", tmp], check=True)
        verify(Path(tmp), manifest, "host_wire_sha256")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm-host", type=Path, metavar="HOST_OUTPUT",
                        help="Check the instrumented ARM64 cross-build dependency file and sources")
    args = parser.parse_args()
    if args.arm_host:
        verify_arm_host(args.arm_host.resolve())
    else:
        verify_source()
