#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build an opt-in patch and ramdisk overlay. Does not build or flash recovery.img."""
import argparse
import difflib
import hashlib
import os
from pathlib import Path
import runpy
import shutil
import subprocess as sp
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
MENU = runpy.run_path(str(HERE / "prepare.py"))
DEVICE = "ea948e195f842f20c39ee0cc8a1327058ae668b7"
VOLD = "953de9608eb78380b3c4e39e801c2bc0af7dbddc"
# Exact device-tree patch results before adding the yudi macOS entry.
BOARD = {
    "gui/action.cpp": "33a03a8e1b3248551cc70364ea4812c6c1ca289f92dc37c278b7eeab019e9da0",
    "gui/pages.cpp": "223251fe1829a6e67782d43f0430942de3991370d57aefee0ab4f61a7575c8a7",
    "partition.cpp": "f26d383560088a6c0a354ef1be5f3fc3c63e194a2e362f278a0341edebbfa397",
    "Decrypt.cpp": "ab2cccd1cc77da07ee785cfed345d80bbe5c49351c79abb55371fadc94384466",
}
RAMDISK = Path("device/xiaomi/yudi/recovery/root/system/bin")
SCRIPTS = {
    "yudi-recovery.sh": HERE / "yudi-recovery.sh",
    "yudi-frames.sh": HERE / "frames.sh",
    "yudi-launch.sh": ROOT / "magisk/launch.sh",
    "yudi-select.sh": ROOT / "tools/installer/select-kit.sh",
    "yudi-storage.sh": HERE / "storage/preflight.sh",
    "yudi-stop.sh": ROOT / "tools/installer/stop-guest.sh",
}
REQUIRED = {"msm_kgsl.ko", "msm_drm.ko", "qcom_dma_heaps.ko"}


def sha(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()


def modules(folder):
    # Check only supplied label/order evidence. No vendor binaries in the output.
    load = folder / "modules.load.recovery"
    seq = [Path(name).name for name in load.read_text().split()]
    graph = {}
    for line in (folder / "modules.dep").read_text().splitlines():
        name, _, deps = line.partition(":")
        graph[Path(name).name] = {Path(dep).name for dep in deps.split()}
    need = set(REQUIRED)
    for name in REQUIRED:
        if name not in graph:
            raise ValueError(f"Missing dependency information for {name}")
        need.update(graph[name])
    missing = sorted(n for n in need if n not in seq or not (folder / n).is_file())
    if missing:
        raise ValueError("Incomplete recovery module set: " + ", ".join(missing))
    print("Recovery module list", sha(load), "entries", len(seq), "required", len(need))


def device_patches(device, fox, vold, scratch, patch, idle_patch=None):
    # Check composition in a temporary tree, after the four device patches.
    def read(repo, version, path):
        return sp.check_output(["git", "-C", repo, "show", version + ":" + path])
    files = sp.check_output(["git", "-C", device, "ls-tree", "-r", "--name-only", DEVICE],
                            text=True).splitlines()
    selected = []
    for number in ("0002", "0004", "0005", "0007", "0006"):
        name, = [f for f in files if f.startswith("patches/" + number + "-") and f.endswith(".patch")]
        selected.append(read(device, DEVICE, name))
    scratch.mkdir()
    for name in (*MENU['FILES'], "gui/pages.cpp", "partition.cpp"):
        file = scratch / name
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(read(fox, MENU["FOX"], name))
    (scratch / "Decrypt.cpp").write_bytes(read(vold, VOLD, "Decrypt.cpp"))
    for name in ("gui/pages.cpp", "Decrypt.cpp"):
        (scratch / name).chmod(0o755)
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(scratch.resolve().parent))
    def apply(diff):
        sp.run(["git", "apply", "--no-index", "--whitespace=nowarn", "-"],
               input=diff, cwd=scratch, env=env, check=True)
    for diff in selected:
        apply(diff)
    for name, expected in BOARD.items():
        if sha(scratch / name) != expected:
            raise ValueError(f"Device patch result mismatch for {name}")
    apply(patch)
    if idle_patch:
        for name in ("partitions.hpp", "partitionmanager.cpp"):
            (scratch / name).write_bytes(read(fox, MENU["FOX"], name))
        apply(idle_patch)
    for name in (*SCRIPTS, "yudi-native-display"):
        if "recovery/root/system/bin/" + name in files:
            raise ValueError(f"Unexpected existing file {name}")
    # The device's ramdisk theme overwrites the upstream zh_CN.xml.
    # Derive the device hunk from the same keys, without replacing the file.
    lang = "recovery/root/twres/languages/zh_CN.xml"
    original = read(device, DEVICE, lang).decode().splitlines(True)
    translated = (scratch / MENU["FILES"][3]).read_text().splitlines(True)
    extra = [line for line in translated if '<string name="yudi_' in line]
    pos, = [i for i, line in enumerate(original) if '<string name="rb_system_btn"' in line]
    MENU["check_translations"]("".join(extra), b"yudi_first_login" in patch)
    if any('<string name="yudi_' in line for line in original):
        raise ValueError("Unexpected recovery language overlay")
    new = original[:pos] + extra + original[pos:]
    device_patch = "".join(difflib.unified_diff(original, new, "a/" + lang, "b/" + lang)).encode()
    actual = scratch / lang
    actual.parent.mkdir(parents=True)
    actual.write_bytes("".join(original).encode())
    apply(device_patch)
    if actual.read_bytes() != "".join(new).encode():
        raise ValueError("Recovery language overlay did not apply")
    print("OrangeFox", MENU["FOX"], "device", DEVICE, "patch composition OK")
    return device_patch


def build(fox, device, vold, out, idle_mtp=False):
    if out.exists() or out.is_symlink():
        raise ValueError("Use a new kit directory")
    guided = os.environ.get("YUDI_REC_ACCESSIBILITY") == "1"
    patch = MENU["source_patch"](guided)
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        tmp = Path(tmp)
        MENU["replay"](fox, tmp / "menu", patch)
        extra = (HERE / "idle-mtp.patch").read_bytes() if idle_mtp else None
        theme = device_patches(device, fox, vold, tmp / "recovery", patch, extra)
        stage = tmp / "kit"
        dest = stage / RAMDISK
        dest.mkdir(parents=True)
        (stage / MENU["PATCH"]).write_bytes(patch)
        if extra:
            (stage / "idle-mtp.patch").write_bytes(extra)
        (stage / "yudi-device-menu.patch").write_bytes(theme)
        sp.run(["bash", HERE.parent / "boot-native/build.sh", tmp / "bin"], check=True)
        if (b"YUDI_REC_ACCESSIBILITY=1" in (tmp / "bin/yudi-native-display").read_bytes()) != guided:
            raise ValueError("Keyboard hint and display build do not agree")
        for name, path in SCRIPTS.items():
            sp.run(["sh", "-n", path], check=True)
            shutil.copyfile(path, dest / name)
        shutil.copyfile(tmp / "bin/yudi-native-display", dest / "yudi-native-display")
        for file in dest.iterdir():
            file.chmod(0o755)
        (stage / "REVISIONS").write_text(f"recovery={MENU['FOX']}\ndevice={DEVICE}\nvold={VOLD}\n")
        sums = "".join(f"{sha(f)}  {f.relative_to(stage)}\n"
                       for f in sorted(stage.rglob("*")) if f.is_file())
        (stage / "SHA256SUMS").write_text(sums)
        stage.rename(out)
    print("Patch and overlay only", out)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fox", type=Path, required=True)
    ap.add_argument("--device", type=Path, required=True)
    ap.add_argument("--vold", type=Path, required=True)
    ap.add_argument("--vendor-modules", type=Path, help="Optional extracted vendor_boot lib/modules")
    ap.add_argument("--idle-mtp", action="store_true", help="Opt into disconnected MTP handoff for full recovery builds")
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    if args.vendor_modules:
        modules(args.vendor_modules)
    build(args.fox, args.device, args.vold, args.output.absolute(), args.idle_mtp)
