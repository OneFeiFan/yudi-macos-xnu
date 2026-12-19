#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Join the two CI outputs. The controller reads only the listed regular files."""

import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import re
import struct
import tempfile

READER = "read-display-dmabuf"
APP = "YudiPlayback.app/Contents/"
PLAYER = APP + "MacOS/yudi-video-playback"
PLIST = APP + "Info.plist"
SEAL = APP + "_CodeSignature/CodeResources"
FILE_SET = (READER, PLAYER, PLIST, SEAL)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def bounded(root, name, limit=512 * 1024):
    path = root / name
    require(
        path.is_file() and path.resolve() == root.resolve() / name and 0 < path.stat().st_size <= limit,
        "Missing, redirected or oversized acceptance input: " + name,
    )
    return path.read_bytes()


def inventory(files, revision):
    require(re.fullmatch("[a-f0-9]{40}", revision), "Expected a full source revision")
    elf = files[READER]
    require(
        len(elf) > 64
        and elf[:6] == b"\x7fELF\x02\x01"
        and struct.unpack_from("<HH", elf, 16) == (3, 183)
        and b"/system/bin/linker64\x00" in elf,
        "Expected Android arm64 PIE reader",
    )
    mach = files[PLAYER]
    require(
        len(mach) > 32 and struct.unpack_from("<IIII", mach) == (0xFEEDFACF, 0x0100000C, 0, 2),
        "Expected arm64 Mach-O player",
    )
    info = plistlib.loads(files[PLIST])
    require(
        info.get("CFBundleExecutable") == Path(PLAYER).name
        and info.get("CFBundleIdentifier") == "org.yudi.playbackprobe",
        "Wrong player bundle",
    )
    return dict(
        schema=1,
        revision=revision,
        files={name: hashlib.sha256(files[name]).hexdigest() for name in FILE_SET},
    )


def load(root, revision):
    manifest = json.loads(bounded(root, "helpers.json", 4096))
    files = {name: bounded(root, name) for name in FILE_SET}
    require(manifest == inventory(files, revision), "Mismatched helper revision or checksum")
    return files


def package(android, macos, revision, dest):
    for folder, name in [(android, "ANDROID-REVISION"), (macos, "PLAYER-REVISION")]:
        require(bounded(folder, name, 64).decode().strip() == revision, "Mixed helper revisions")
    files = {name: bounded(android if name == READER else macos, name) for name in FILE_SET}
    meta = inventory(files, revision)
    require(not dest.exists(), "Use a new output directory")
    with tempfile.TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "helpers"
        for name, data in files.items():
            path = stage / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            path.chmod(0o755 if name in (PLAYER, READER) else 0o644)
        (stage / "helpers.json").write_text(json.dumps(meta, sort_keys=True, indent=2) + "\n")
        load(stage, revision)
        stage.rename(dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("android", type=Path)
    parser.add_argument("macos", type=Path)
    parser.add_argument("revision")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    package(args.android, args.macos, args.revision, args.output)
