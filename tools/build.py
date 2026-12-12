#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the public components or assemble a private yudi base image."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
from tempfile import TemporaryDirectory
import zipfile

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "manifests/baseline.json"
ANLAND = ROOT / "vendor/anland"
MODULE = ROOT / "magisk"
MODULE_FILES = ("action.sh", "launch.sh", "module.prop", "skip_mount", "version.sh",
                "webroot/index.html", "webroot/style.css", "webroot/channel.js", "webroot/app.js")
ANLAND_SOURCES = ("daemon/daemon.c", "libdisplay_daemon/display_daemon.c", "common/socket_utils.c")


def load_manifest(path):
    info = json.loads(path.read_text(encoding="utf-8"))
    if info.get("schema") != 1:
        raise ValueError(f"Unsupported manifest schema in {path.name}")
    for key in ("version", "device", "macos_build", "runtime_contract"):
        if not isinstance(info.get(key), str) or not info[key]:
            raise ValueError(f"Missing {key} in {path.name}")
    components = info.get("components")
    if not isinstance(components, dict) or not components:
        raise ValueError(f"Missing components in {path.name}")
    for name, item in components.items():
        if not isinstance(item, dict) or not isinstance(item.get("state"), str):
            raise ValueError(f"Missing build state for {name}")
        digest = item.get("sha256")
        if digest is not None and (not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest)):
            raise ValueError(f"Invalid SHA-256 for {name}")
    return info


def verify_module():
    props = dict(line.split("=", 1) for line in (MODULE / "module.prop").read_text().splitlines())
    if props["version"] != load_manifest(MANIFEST)["version"] or not props["versionCode"].isdigit():
        raise ValueError("Module metadata must match the baseline manifest")
    for name in MODULE_FILES:
        data = (MODULE / name).read_bytes()
        if b"\r" in data:
            raise ValueError(f"Convert {name} to Unix line endings")
    for name in ("action.sh", "launch.sh", "version.sh"):
        subprocess.run(["sh", "-n", str(MODULE / name)], check=True)

    # Check the same manifest/launcher gate that the Android Action uses.
    with TemporaryDirectory(prefix="yudi-launch-check-") as temp:
        runtime = Path(temp)
        release = runtime / "releases" / "fixture"
        release.mkdir(parents=True, mode=0o700)
        launcher = release / "start.sh"
        launcher.write_text("#!/bin/sh\nexit 99\n", encoding="utf-8")
        launcher.chmod(0o600)
        digest = hashlib.sha256(launcher.read_bytes()).hexdigest()
        manifest = runtime / "active.conf"
        manifest.write_text(f"revision=fixture\nlauncher_sha256={digest}\n", encoding="utf-8")
        manifest.chmod(0o600)
        argv = ["sh", str(MODULE / "launch.sh"), "--check", str(runtime)]
        subprocess.run(argv, check=True)
        launcher.write_text("modified\n", encoding="utf-8")
        bad = subprocess.run(argv, capture_output=True, text=True)
        if bad.returncode == 0 or "SHA-256 mismatch" not in bad.stderr:
            raise ValueError("Launcher check did not reject a modified script")


def build_module(output):
    verify_module()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for name in MODULE_FILES:
            item = zipfile.ZipInfo(name)
            item.create_system = 3
            item.external_attr = (0o100755 if name.endswith(".sh") else 0o100644) << 16
            archive.writestr(item, (MODULE / name).read_bytes(), compress_type=zipfile.ZIP_DEFLATED)


def build_components(output):
    if not output.parent.is_dir() or output.exists() or output.is_symlink():
        raise ValueError("Use a new output directory with an existing parent")
    verify_module()
    with TemporaryDirectory(prefix=".yudi-build-", dir=output.parent) as temp:
        work = Path(temp)
        stage = work / "components"
        stage.mkdir()
        binary = work / "anland-daemon-linux-arm64"
        subprocess.run(
            ["aarch64-linux-gnu-gcc", "-O2", "-Wall", "-Wextra", "-pthread", "-o", str(binary),
             *(str(ANLAND / name) for name in ANLAND_SOURCES)],
            check=True,
        )
        with tarfile.open(stage / "anland-daemon-linux-arm64.tar.gz", "w:gz") as archive:
            archive.add(binary, arcname=binary.name)
            archive.add(ANLAND / "LICENSE", arcname="LICENSE")
            archive.add(ANLAND / "SOURCE.md", arcname="SOURCE.md")
        build_module(stage / "yudi-macos-magisk.zip")
        stage.rename(output)


def plan_update(installed_path):
    installed = load_manifest(installed_path)
    target = load_manifest(MANIFEST)
    incompatible = [key for key in ("device", "macos_build", "runtime_contract") if installed[key] != target[key]]
    changes = []
    unresolved = []
    for name, item in sorted(target["components"].items()):
        before = installed["components"].get(name, {}).get("sha256")
        after = item.get("sha256")
        if not after:
            unresolved.append(name)
        elif before != after:
            changes.append(name)
    print(json.dumps({
        "from": installed["version"],
        "to": target["version"],
        "incompatible": incompatible,
        "changed_components": changes,
        "unresolved_components": unresolved,
        "ready_for_apply": not incompatible and not unresolved,
    }, indent=2))
    return 1 if incompatible or unresolved else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("verify")
    module = commands.add_parser("module")
    module.add_argument("--output", type=Path, required=True)
    components = commands.add_parser("components")
    components.add_argument("--output", type=Path, required=True)
    image = commands.add_parser("image")
    image.add_argument("--inputs", type=Path, required=True)
    image.add_argument("--output", type=Path, required=True)
    image.add_argument("--check-only", action="store_true")
    image.add_argument("--download", action="store_true")
    update = commands.add_parser("update-plan")
    update.add_argument("--installed", type=Path, required=True)
    args = parser.parse_args()
    try:
        if args.command == "verify":
            verify_module()
        elif args.command == "module":
            build_module(args.output.absolute())
        elif args.command == "components":
            build_components(args.output.absolute())
        elif args.command == "image":
            argv = [sys.executable, str(ROOT / "tools/assemble_image.py"),
                    "--inputs", os.fspath(args.inputs), "--output", os.fspath(args.output)]
            if args.check_only:
                argv.append("--check-only")
            if args.download:
                argv.append("--download")
            return subprocess.run(argv, check=False).returncode
        elif args.command == "update-plan":
            return plan_update(args.installed)
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
