#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Create or verify two offline yudi 16 GB boot profiles. No device I/O."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import re
import struct
from tempfile import TemporaryDirectory

PAGE = 4096
SIZE = 192 * 1024 * 1024
CMD = slice(44, 1580)  # Android boot v4, excludes the boot_signature size.
RAMDISK = "9dee0f04f5ab3002b17a70ba02ef3dc000a16db98a395dc7627985c2fadba954"
# Both complete boot images in each pair are pinned independently of the report.
# New firmware, different RAM geometry or a changed ramdisk require separate review.
PAIRS = {
    "device-20261212": {
        "macos": "0b868ade2dfc040656c3f4422fe513d387bdf7dafa4ced78166c06875e76fcbe",
        "android": "4a478ef84f4476c960286fc8cb92e9cf389a0a089db598db9dc287cad3a1f0fa",
        "kernel": "958a83d6acf58fd114cdd42e73d8c482668b131e895b8ac4a3dc205fdd26b5b3",
    },
    "pre.2": {
        "macos": "57fbe97405d2d193903fc5f9a5829f4cfaffc93e723c484de94c230f851aa809",
        "android": "0d650a79f6d61df40046682b8b386e780cbb2f1d3adb2717977eb5daf34cf607",
        "kernel": "46dc5ca910c49166170a8abf46114f7775e48c04bd07353bfdfe16e8ece9cfb8",
    },
}
MEMORY = re.compile(rb"mem=8G fki\.carve_base=0x[0-9A-Fa-f]+ fki\.carve_mb=7424 fki\.carve_shm_mb=1024")


def aligned(n):
    return (n + PAGE - 1) // PAGE * PAGE


def digest(stream, size):
    h = sha256()
    while size:
        block = stream.read(min(size, 1024 * 1024))
        if not block:
            raise ValueError("truncated boot image")
        h.update(block)
        size -= len(block)
    return h.hexdigest()


def inspect(path, mode):
    if path.is_symlink() or not path.is_file() or path.stat().st_size != SIZE:
        raise ValueError(f"{mode}: expected a regular {SIZE}-byte boot image")
    with path.open("rb") as f:
        header = f.read(PAGE)
        if (header[:8] != b"ANDROID!" or struct.unpack_from("<I", header, 40)[0] != 4
                or struct.unpack_from("<I", header, 20)[0] != 1584):
            raise ValueError("expected Android boot header v4")
        kernel, ramdisk = struct.unpack_from("<II", header, 8)
        rd_start = PAGE + aligned(kernel)
        sig_start = rd_start + aligned(ramdisk)
        sig_size = struct.unpack_from("<I", header, 1580)[0]
        if not kernel or not ramdisk or sig_size != PAGE or sig_start + sig_size > SIZE:
            raise ValueError("unexpected boot layout")
        cmd = header[CMD].rstrip(b"\0")
        if (mode == "macos" and not MEMORY.fullmatch(cmd)) or (mode == "android" and cmd):
            raise ValueError(f"{mode}: unexpected boot header command line")
        f.seek(sig_start)
        if f.read(sig_size) != bytes(PAGE):
            raise ValueError("unexpected boot_signature content")
        f.seek(0)
        whole = digest(f, SIZE)
        base = next((name for name, p in PAIRS.items() if p[mode] == whole), None)
        if not base:
            raise ValueError(f"{mode}: unrecognized boot digest, refusing to use this image")
        f.seek(PAGE)
        if digest(f, kernel) != PAIRS[base]["kernel"]:
            raise ValueError("unexpected kernel")
        f.seek(rd_start)
        if digest(f, ramdisk) != RAMDISK:
            raise ValueError("unexpected ramdisk")
        return base


def records(folder):
    base = inspect(folder / "macos.img", "macos")
    if inspect(folder / "android.img", "android") != base:
        raise ValueError("mixed baselines")
    pair = PAIRS[base]
    info = dict(schema=1, target="yudi-16GB", baseline=base, boot_bytes=SIZE,
                runtime_verified=False, verified_boot_checked=False,
                kernel_sha256=pair["kernel"], ramdisk_sha256=RAMDISK,
                boot_sha256={mode: pair[mode] for mode in ("android", "macos")},
                changed_field="boot v4 cmdline [44,1580)",
                android=dict(header_cmdline_empty=True, fki_requested_mib=0),
                macos=dict(linux_limit_gib=8, fki_requested_mib=7424, included_shm_mib=1024))
    return {
        "profiles.json": (json.dumps(info, indent=2, sort_keys=True) + "\n").encode(),
        "SHA256SUMS": "".join(f"{pair[m]}  {m}.img\n" for m in ("android", "macos")).encode(),
    }


def verify(folder):
    for name, data in records(folder).items():
        p = folder / name
        if p.is_symlink() or not p.is_file() or p.stat().st_size != len(data) or p.read_bytes() != data:
            raise ValueError(f"{name} differs from the verified pair")


def build(source, out):
    if out.exists() or out.is_symlink():
        raise FileExistsError(f"choose a new directory: {out}")
    base = inspect(source, "macos")
    out.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp) / "pair"
        stage.mkdir(mode=0o700)
        # Independent sparse files. Never modify or hardlink the input.
        with (source.open("rb") as src, (stage / "macos.img").open("xb") as mac,
              (stage / "android.img").open("xb") as android):
            header = bytearray(src.read(PAGE))
            mac.write(header)
            header[CMD] = bytes(CMD.stop - CMD.start)
            android.write(header)
            while block := src.read(1024 * 1024):
                for target in (mac, android):
                    if block.count(0) == len(block):
                        target.seek(len(block), 1)
                    else:
                        target.write(block)
            for target in (mac, android):
                target.truncate()
        data = records(stage)
        if json.loads(data["profiles.json"])["baseline"] != base:
            raise ValueError("input changed during build")
        for name, value in data.items():
            (stage / name).write_bytes(value)
        stage.rename(out)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    make = actions.add_parser("build")
    make.add_argument("source", type=Path)
    make.add_argument("out", type=Path)
    actions.add_parser("verify").add_argument("out", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "build":
            build(args.source, args.out)
        else:
            verify(args.out)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print("Offline pair checked. Runtime and bootloader acceptance unverified.")
    print(args.out / "profiles.json")


if __name__ == "__main__":
    main()
