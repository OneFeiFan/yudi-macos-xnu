#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Read the unpacked recovery ramdisk, never the Android system or build inputs."""
import argparse
import hashlib
import os
from pathlib import Path
import stat
import struct
from xml.etree import ElementTree as ET

COMMANDS = """awk cat chmod cmp cp cut dd dirname dmesg flock getprop grep head id
insmod mkdir mknod mktemp mount mv nohup pgrep readlink rm rmdir rmmod sed seq setsid sh sha256sum
sleep stat tail timeout touch tr umount""".split()
OVERLAY = ("yudi-native-display", "yudi-launch.sh", "yudi-stop.sh", "yudi-frames.sh", "yudi-recovery.sh")
PREFIX = "device/xiaomi/yudi/recovery/root/system/bin/"


def check_image(image):
    # yudi BoardConfig.mk uses the normal boot kernel, not a second
    # kernel in the recovery partition. Decode v4 fields before unpacking.
    size = image.stat().st_size
    if not 4096 < size <= 104857600:
        raise ValueError("Outside the recovery partition size")
    with image.open("rb") as stream:
        head = stream.read(4096)
        magic, kernel, ramdisk, _, length, version = struct.unpack_from("<8sIIII16xI", head)
        if (magic, kernel, length, version) != (b"ANDROID!", 0, 1584, 4):
            raise ValueError("Expected a kernel-free Android v4 recovery")
        if not 4 < ramdisk <= size - 4096:
            raise ValueError("Truncated recovery ramdisk")
        if stream.read(4) not in (bytes.fromhex("02214c18"), bytes.fromhex("04224d18")):
            raise ValueError("Expected an LZ4 recovery ramdisk")
        stream.seek(-64, os.SEEK_END)
        if stream.read(4) != b"AVBf":
            raise ValueError("Missing recovery AVB footer")


def check(kit, root):
    root = root.resolve(strict=True)
    issues = []
    sums = {name: value for value, name in
            (line.split("  ", 1) for line in (kit / "SHA256SUMS").read_text().splitlines())}

    def read(name, executable=False, applet=False):
        path = root / name
        # Android applets are relative links to toolbox or toybox.
        if path.is_symlink() and applet:
            target = os.readlink(path)
            if target in ("toybox", "toolbox"):
                path = path.with_name(target)
        if (path.is_symlink() or not path.resolve().is_relative_to(root)
                or not path.is_file()):
            issues.append(f"missing or unexpected link: {name}")
            return b""
        if path.stat().st_size == 0:
            issues.append(f"empty file: {name}")
        mode = path.stat().st_mode
        if executable and (not mode & stat.S_IXUSR or mode & 0o022):
            issues.append(f"bad mode: {name}")
        return b"" if applet else path.read_bytes()

    for name in COMMANDS:
        read("system/bin/" + name, True, True)
    for name in OVERLAY:
        data = read("system/bin/" + name, True)
        if data and hashlib.sha256(data).hexdigest() != sums.get(PREFIX + name):
            issues.append(f"kit mismatch: {name}")
    for name, markers in (
        ("system/bin/recovery", (b"yudiHost", b"/system/bin/yudi-recovery.sh", b"tw_yudi_automated")),
        ("system/lib64/libminuitwrp.so", (b"yudi_display_handoff", b"yudi_touch_ready", b"drmDropMaster")),
        ("init.recovery.service.rc", (b"service recovery /system/bin/recovery",))
    ):
        data = read(name, name == "system/bin/recovery")
        if data and not all(token in data for token in markers):
            issues.append(f"missing handoff: {name}")
    pages = read("twres/pages/reboot.xml")
    if pages:
        menu = ET.fromstring(pages)
        native = menu.findall(".//page[@name='yudi_native']/slider/action[@function='yudiHost']")
        buttons = [item.findall("action") for item in menu.findall(".//page[@name='reboot']/listbox/listitem")
                   if any(a.text == "yudi_native" for a in item.findall("action[@function='page']"))]
        if len(native) != 1 or native[0].text != "start" or len(buttons) != 1:
            issues.append("missing or duplicate independent boot action")
        elif [(a.get("function"), a.text) for a in buttons[0]] != [("overlay", None), ("page", "yudi_native")]:
            issues.append("independent boot confirmation obscured by reboot overlay")
    for lang in ("zh_CN", "en"):
        data = read(f"twres/languages/{lang}.xml")
        if data and any(data.count(f'<string name="yudi_{key}">'.encode()) != 1
                        for key in ("native", "rescue", "swipe", "blocked", "failed")):
            issues.append(f"missing or duplicate menu translations: {lang}")
    return issues


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kit", type=Path)
    parser.add_argument("ramdisk", type=Path)
    args = parser.parse_args()
    errors = check(args.kit, args.ramdisk)
    if errors:
        raise SystemExit("\n".join(errors))
    print("Ramdisk content OK. Boot, decryption, KMS and guest execution are untested.")
