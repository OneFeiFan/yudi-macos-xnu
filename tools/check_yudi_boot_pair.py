#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Independent offline check using the AOSP unpacker, without writing firmware."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory

import yudi_boot_profiles as profiles

# platform/system/tools/mkbootimg at 808ecd09666ffe0ff5800f02af693abce56eb395
UNPACK_SHA = "a9d260978a63bd06a24b6347e7dee8a28ff96639793caea15dff6aa491316308"


def unpack(tool, image, folder):
    args = subprocess.check_output([sys.executable, "-IB", str(tool), "--boot_img",
                                    str(image), "--out", str(folder), "--format=mkbootimg", "-0"])
    return args.rstrip(b"\n").split(b"\0")


def value(args, key):
    if args.count(key) != 1 or args.index(key) + 1 >= len(args):
        raise ValueError(f"missing or repeated {key!r}")
    return args[args.index(key) + 1]


def check_headers(pair):
    with (pair / "android.img").open("rb") as a, (pair / "macos.img").open("rb") as m:
        x, y = a.read(4096), m.read(4096)
        changed = [i for i, (u, v) in enumerate(zip(x, y)) if u != v]
        if not changed or changed[0] < 44 or changed[-1] >= 1580:
            raise ValueError("unexpected header changes")
        while block := a.read(1 << 20):
            if block != m.read(len(block)):
                raise ValueError("changed payload or partition padding")
        if m.read(1):
            raise ValueError("different sizes")
        return len(changed)


def check(pair, tool, work, vendor=None, recovery=None):
    profiles.verify(pair)
    if sha256(tool.read_bytes()).hexdigest() != UNPACK_SHA:
        raise ValueError("need the pinned AOSP unpack_bootimg.py")
    diff = check_headers(pair)
    for mode in ("android", "macos"):
        args = unpack(tool, pair / (mode + ".img"), work / mode)
        cmd = value(args, b"--cmdline")
        if mode == "android" and cmd or mode == "macos" and not profiles.MEMORY.fullmatch(cmd):
            raise ValueError("unexpected AOSP command line")
    report = dict(changed_header_bytes=diff, same_payload=True, runtime_verified=False)
    for section in ("kernel", "ramdisk", "boot_signature"):
        hashes = {sha256((work / m / section).read_bytes()).hexdigest() for m in ("android", "macos")}
        if len(hashes) != 1:
            raise ValueError(f"different {section}")
        report[section + "_sha256"] = hashes.pop()
    if vendor is not None:
        v = unpack(tool, vendor, work / "vendor")
        r = unpack(tool, recovery, work / "recovery")
        if (work / "recovery/kernel").stat().st_size or not (work / "recovery/ramdisk").stat().st_size:
            raise ValueError("expected a kernel-less yudi recovery ramdisk")
        sources = (value(v, b"--vendor_cmdline"), value(r, b"--cmdline"),
                   (work / "vendor/bootconfig").read_bytes())
        if any(re.search(rb"(?:^|\s)(?:kernel\.)?(?:mem|fki[._]\w+)\s*=", s) for s in sources):
            raise ValueError("memory options already present outside boot.img")
        report.update(recovery_kernel_bytes=0, recovery_cmdline_empty=not sources[1],
                      no_duplicate_memory_args_in_supplied_headers=True,
                      bootloader_cmdline_forwarding="unknown")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pair", type=Path)
    parser.add_argument("unpack_bootimg", type=Path)
    parser.add_argument("--vendor-boot", type=Path)
    parser.add_argument("--recovery", type=Path)
    args = parser.parse_args()
    if bool(args.vendor_boot) != bool(args.recovery):
        parser.error("supply both --vendor-boot and --recovery or neither")
    try:
        with TemporaryDirectory(dir=args.pair.parent) as d:
            print(json.dumps(check(args.pair, args.unpack_bootimg, Path(d),
                                   args.vendor_boot, args.recovery), indent=2))
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        parser.error(str(exc))
