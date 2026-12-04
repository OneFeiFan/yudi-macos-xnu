#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build a raw GPT/APFS base disk from private, digest-pinned macOS 27.2 layers."""

import argparse
import hashlib
import importlib.util
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile

VENDOR = Path(__file__).resolve().parents[1] / "vendor" / "macos27"
SCRIPTS = VENDOR / "scripts"
LAYER_COUNT = 66
COMPRESSED_BYTES = 29_930_705_251
ASIF_BYTES = 35_056_099_328
RAW_BYTES = 50_000_000_000
MANIFEST_SHA256 = "dd47a8d7915ee2863f01bfcd74ca0e1a568d4a1e6cf298d2f740c1f301e44f0a"


def absolute_path(value):
    path = Path(value)
    if not path.is_absolute():
        raise argparse.ArgumentTypeError("an absolute path is required")
    return path


def read_manifest():
    manifest = (VENDOR / "data" / "layers.tsv").read_bytes()
    if hashlib.sha256(manifest).hexdigest() != MANIFEST_SHA256:
        raise ValueError("the checked-in layer manifest failed its digest check")
    rows = []
    for line in manifest.decode("ascii").splitlines():
        number, compressed_size, digest, expanded_size, _ = line.split()
        rows.append((int(number), int(compressed_size), digest, int(expanded_size)))
    if (
        [row[0] for row in rows] != list(range(1, LAYER_COUNT + 1))
        or sum(row[1] for row in rows) != COMPRESSED_BYTES
        or sum(row[3] for row in rows) != ASIF_BYTES
    ):
        raise ValueError("the layer manifest does not describe this base disk")
    return rows


def check_space(output_parent):
    # The largest decoded layer is smaller than the raw disk and is removed before conversion.
    required = ASIF_BYTES + RAW_BYTES
    free = shutil.disk_usage(output_parent).free
    if free < required:
        raise ValueError(f"insufficient output space: {free:,} bytes free, {required:,} required")


def check_inputs(directory, layers):
    for number, expected_size, expected_digest, _ in layers:
        path = directory / f"{number:02d}.bin"
        try:
            info = path.stat()
        except FileNotFoundError as error:
            raise ValueError(f"layer {number:02d}: missing") from error
        if not stat.S_ISREG(info.st_mode):
            raise ValueError(f"layer {number:02d}: expected a regular file")
        if info.st_size != expected_size:
            raise ValueError(f"layer {number:02d}: size {info.st_size:,}, expected {expected_size:,}")
        digest = hashlib.sha256()
        with path.open("rb") as source:
            for chunk in iter(lambda: source.read(1 << 20), b""):
                digest.update(chunk)
        if digest.hexdigest() != expected_digest:
            raise ValueError(f"layer {number:02d}: SHA-256 mismatch")


def check_dependencies():
    missing = [command for command in ("bash", "cc", "sgdisk") if shutil.which(command) is None]
    try:
        dependency = importlib.util.find_spec("dissect.hypervisor.disk.asif")
    except ModuleNotFoundError:
        dependency = None
    if dependency is None:
        missing.append("Python package dissect.hypervisor")
    if missing:
        raise ValueError("missing build dependencies: " + ", ".join(missing))


def run_stage(file, *arguments):
    name = file.removesuffix(".sh")
    print(f"{name}: starting", flush=True)
    try:
        subprocess.run(["bash", SCRIPTS / file, *arguments, sys.executable], check=True)
    except subprocess.CalledProcessError as error:
        raise ValueError(f"{name}: failed with exit status {error.returncode}") from error


def build(layers, output):
    check_dependencies()
    with tempfile.TemporaryDirectory(prefix=".yudi-image-", dir=output.parent) as temporary:
        work = Path(temporary)
        run_stage("02-assemble.sh", layers, work)
        run_stage("03-asif2raw.sh", work)
        run_stage("04-verify.sh", work / "disk.raw")
        # Publish exclusively after verification. A concurrent build cannot replace this directory or file.
        output.mkdir(mode=0o700)
        try:
            os.link(work / "disk.raw", output / "disk.raw")
        except OSError:
            output.rmdir()
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--inputs", required=True, type=absolute_path, help="private directory containing layers/01.bin through layers/66.bin")
    parser.add_argument("--output", required=True, type=absolute_path, help="new directory for the verified disk.raw")
    parser.add_argument("--check-only", action="store_true", help="verify private layers and available disk space without building")
    args = parser.parse_args()
    try:
        if os.path.lexists(args.output):
            raise ValueError(f"output already exists: {args.output}")
        if not args.output.parent.is_dir():
            raise ValueError(f"output parent is not an existing directory: {args.output.parent}")
        layers = (args.inputs / "layers").resolve(strict=True)
        check_space(args.output.parent)
        check_inputs(layers, read_manifest())
        print(f"Input check passed: {LAYER_COUNT} layers matched size and SHA-256", flush=True)
        if not args.check_only:
            build(layers, args.output)
            print(f"Verified GPT/APFS base disk: {args.output / 'disk.raw'}")
        return 0
    except (OSError, ValueError) as error:
        print(f"assemble_image: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
