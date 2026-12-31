#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Prepare a new 26B123 disk in an isolated Linux VM. Never mount APFS on the host."""

import argparse
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import tempfile


RAW_SHA256 = "c8b23c92e66a1c8dd2b991e1278ed697aa04b3992b89682c16825ac2b752d6fb"
KERNEL = "6.8.0-163-generic"
INIT = """#!/bin/busybox sh
export PATH=/usr/bin:/bin
/bin/busybox --install -s /bin
mount -t proc proc /proc
mount -t sysfs sys /sys
mount -t devtmpfs dev /dev
mount -t tmpfs -o size=3500m tmpfs /tmp
echo 4 > /proc/sys/kernel/printk
insmod /libcrc32c.ko && insmod /apfs.ko && sh -e /job.sh
ret=$?
sync
if test "$ret" -ne 0; then dmesg | tail -35; fi
echo "RAW66_GUEST_EXIT=$ret"
poweroff -f
"""
JOB = r"""set -eu
export LC_ALL=C
umask 022
mkdir -p /pre /os /app
cat /proc/partitions
# Reject a different GPT layout before selecting Preboot.
test -b /dev/vda2
test "$(cat /sys/class/block/vda/size)" = 97656250
test "$(cat /sys/class/block/vda2/start)" = 1024040
test "$(cat /sys/class/block/vda2/size)" = 86146488
uuid=B1C12A9D-4029-4518-BD7A-58F9F2A50DB5
mount -t apfs -o ro,vol=1 /dev/vda2 /pre
pre=/pre/$uuid/cryptex1/current
ls -l "$pre"/os.dmg "$pre"/app.dmg
df -k /pre
test "$(stat -c%s "$pre/os.dmg")" = 2896166912
test "$(stat -c%s "$pre/app.dmg")" = 54525952
test "$(cat /sys/class/block/vda/ro)" = 0
test ! -L /pre/Cryptexes
for d in OS App; do
    path="/pre/Cryptexes/$d"
    test -d "$path" && test ! -L "$path" || exit 1
    listing=$(ls -A "$path")
    test -z "$listing"
done

# Keep both source images in RAM. Never mount one container twice while writing.
echo STAGE_IMAGES
for n in os app; do cp "$pre/$n.dmg" "/tmp/$n.dmg"; done
umount /pre
losetup -r /dev/loop0 /tmp/os.dmg
losetup -r /dev/loop1 /tmp/app.dmg
mount -t apfs -o ro /dev/loop0 /os
mount -t apfs -o ro /dev/loop1 /app
test -s /os/System/Library/dyld/dyld_shared_cache_arm64e
test -d /app/System
test -d /app/usr
mount -t apfs -o readwrite,vol=1 /dev/vda2 /pre
for name in OS App; do
  top=$(echo "$name" | tr A-Z a-z)
  echo "EXPAND $name"
  rsync --stats -aH --numeric-ids --sparse "/$top/" "/pre/Cryptexes/$name/"
  sync
  df -k /pre
done
umount /pre
mount -t apfs -o ro,vol=1 /dev/vda2 /pre
for name in OS App; do
  top=$(echo "$name" | tr A-Z a-z)
  echo "VERIFY $name"
  (cd "/$top"; find . -type f | wc -l)
  (cd "/pre/Cryptexes/$name"; find . -type f | wc -l)
  rsync -rcl --dry-run --delete --itemize-changes "/$top/" "/pre/Cryptexes/$name/" >/tmp/verify-$name
  if test -s "/tmp/verify-$name"; then head "/tmp/verify-$name"; exit 8; fi
done
ls -l /pre/Cryptexes/OS/System/Library/dyld/dyld_shared_cache_arm64e
umount /pre
umount /os
umount /app
losetup -d /dev/loop0
losetup -d /dev/loop1
echo PREBOOT_WRITE_DONE
"""


def ramdisk(root, module, crc):
    fs = root / "fs"
    for directory in ("bin", "usr/bin", "dev", "proc", "sys", "tmp"):
        (fs / directory).mkdir(parents=True)
    busybox = shutil.which("busybox")
    rsync = shutil.which("rsync")
    if not busybox or not rsync or "statically linked" not in subprocess.check_output(
            ["file", "-L", busybox], text=True):
        raise ValueError("Need busybox-static and rsync")
    shutil.copy2(busybox, fs / "bin/busybox")
    shutil.copy2(rsync, fs / "usr/bin/rsync")
    libraries = subprocess.check_output(["ldd", rsync], text=True)
    if "not found" in libraries:
        raise ValueError(libraries)
    for name in libraries.split():
        if name.startswith("/"):
            dest = fs / name.lstrip("/")
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(name, dest)
    with (fs / "libcrc32c.ko").open("xb") as output:
        subprocess.run(["zstd", "-dc", crc], check=True, stdout=output)
    shutil.copy2(module, fs / "apfs.ko")
    (fs / "init").write_text(INIT)
    (fs / "init").chmod(0o755)
    (fs / "job.sh").write_text(JOB)
    listing = subprocess.check_output(["find", ".", "-print0"], cwd=fs)
    image = root / "init.cpio"
    with image.open("xb") as output:
        subprocess.run(["cpio", "-0", "--quiet", "-o", "-H", "newc", "-R", "0:0"],
                       cwd=fs, input=listing, stdout=output, check=True)
    return image


def copy_base(source, dest):
    if not source.is_file() or source.stat().st_size != 50_000_000_000:
        raise ValueError("Expected a 50 GB regular disk.raw")
    digest = hashlib.sha256()
    with source.open("rb") as src, dest.open("xb") as dst:
        while data := src.read(8 << 20):
            digest.update(data)
            dst.write(data)
    if digest.hexdigest() != RAW_SHA256:
        raise ValueError("This recipe only supports the documented 26B123 base disk")


def prepare(args):
    kernel = args.kernel_root / "boot" / ("vmlinuz-" + KERNEL)
    crc = args.kernel_root / "lib/modules" / KERNEL / "kernel/lib/libcrc32c.ko.zst"
    if not kernel.is_file() or not crc.is_file() or not args.apfs_module.is_file():
        raise ValueError("Missing guest kernel, libcrc32c or matching apfs.ko")
    qemu = shutil.which("qemu-system-x86_64")
    if not qemu or not os.access("/dev/kvm", os.R_OK | os.W_OK):
        raise ValueError("QEMU with KVM is required")
    # Reserve a private, new directory. Only publish the disk after a clean guest exit.
    args.output.mkdir(mode=0o700)
    if shutil.disk_usage(args.output).free < 51_000_000_000:
        raise ValueError("Need 51 GB free for a private staging disk")
    with tempfile.TemporaryDirectory(dir=args.output) as tmp:
        root = Path(tmp).resolve()
        image = ramdisk(root, args.apfs_module, crc)
        disk = root / "staging.img"
        copy_base(args.base, disk)
        command = [
            qemu, "-nodefaults", "-no-reboot", "-machine", "q35,accel=kvm",
            "-cpu", "host", "-smp", "4", "-m", "6656", "-nic", "none",
            "-monitor", "none", "-display", "none", "-serial", "stdio",
            "-kernel", kernel, "-initrd", image,
            "-append", "console=ttyS0 panic=1 loglevel=4 quiet",
            "-drive", "if=virtio,format=raw,cache=writeback,file=" + str(disk).replace(",", ",,"),
        ]
        log = args.output / "preboot.log"
        with log.open("xb") as output:
            subprocess.run(command, stdin=subprocess.DEVNULL, stdout=output,
                           stderr=subprocess.STDOUT, timeout=3600, check=True)
        lines = log.read_bytes().splitlines()
        if b"RAW66_GUEST_EXIT=0" not in lines or b"PREBOOT_WRITE_DONE" not in lines:
            raise RuntimeError(f"Guest did not finish verification, see {log}")
        disk.rename(args.output / "preboot.img")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path, help="Unmodified 66-layer disk.raw")
    parser.add_argument("output", type=Path, help="New directory for preboot.img and preboot.log")
    parser.add_argument("--kernel-root", type=Path, required=True)
    parser.add_argument("--apfs-module", type=Path, required=True)
    os.umask(0o077)
    prepare(parser.parse_args())
