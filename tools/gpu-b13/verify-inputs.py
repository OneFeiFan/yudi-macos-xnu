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


def default_input(data):
    """Keep exact fallback lines, stripping only opt-in REC input sections."""
    guard = b"#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1\n"
    state, blocks = "default", 0
    lines = []
    for line in data.splitlines(keepends=True):
        if line == guard:
            if state != "default":
                raise ValueError("Nested REC input guard")
            state = "extension"
            blocks += 1
        elif state != "default" and line == b"#endif\n":
            state = "default"
        elif state == "extension" and line == b"#else\n":
            state = "fallback"
        elif state != "default" and line.lstrip().startswith(b"#") and not line.startswith(b"#include "):
            raise ValueError("Unexpected REC input directive")
        elif state != "extension":
            lines.append(line)
    if state != "default":
        raise ValueError("Unterminated REC input guard")
    return b"".join(lines), blocks


def check_input_extension(folder, measured, extra):
    # Never replace B13's measured input with a fresh digest of today's code.
    # Pin the whole extension separately and also reproduce the original bytes.
    bridge = "source/graphics/display-bridge/mac-anland-fixed-shared.c"
    guest = "source/xnulinux/kexts/XnuInput/XnuInput.cpp"
    expected = {bridge, guest, "source/graphics/display-bridge/bridge-pen.h",
                "source/graphics/display-bridge/bridge-keyboard.h",
                "source/xnulinux/kexts/XnuInput/YudiPenWire.h",
                "source/xnulinux/kexts/XnuInput/YudiPenHID.h",
                "source/xnulinux/kexts/XnuInput/YudiKeyboardHID.h"}
    if set(extra) != expected or (set(extra) & measured.keys()) != {bridge}:
        raise ValueError("Wrong REC input set")
    # Guest reference is the unextended 6a495b8 XnuInput.cpp.
    for path, count, digest in (
        (bridge, 10, measured[bridge]),
        (guest, 13, "9873059551abd0399f3cf802e4c155123f8e52e9e18f12b787f41ae73ad6a525"),
    ):
        original, blocks = default_input((folder / path).read_bytes())
        if blocks != count or sha256(original).hexdigest() != digest:
            raise ValueError("Default input source differs from reference: " + path)
    return {**measured, **extra}


def verify_source():
    # The diagnostic patch creates headers which cannot be listed as regular Git files.
    manifest = json.loads((root / "manifests/host-m2v-b13-20261219.json").read_text())
    addon = json.loads((root / "manifests/rec-inputs.json").read_text())
    manifest["candidate_input_sha256"] = check_input_extension(
        root, manifest["candidate_input_sha256"], addon["pen_input_sha256"])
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
