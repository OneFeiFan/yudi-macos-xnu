#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Copy a file into a sector-padded payload for xnu.ko hostdisk."""

import argparse
import hashlib
from pathlib import Path
import shutil
import stat
import sys

SECTOR_SIZE = 4096


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    source = args.input.absolute()
    output = args.output.absolute()
    if not source.is_file():
        raise ValueError(f"payload source is not a regular file: {source}")
    if output.exists() or output.is_symlink():
        raise ValueError(f"refusing to overwrite payload output: {output}")
    if not output.parent.is_dir():
        raise ValueError(f"payload output parent does not exist: {output.parent}")

    source_bytes = source.stat().st_size
    copied = 0
    with source.open("rb") as reader, output.open("xb") as writer:
        while block := reader.read(1 << 20):
            writer.write(block)
            copied += len(block)
        padding = (-copied) % SECTOR_SIZE
        if padding:
            writer.write(b"\0" * padding)
        output_bytes = copied + padding
        writer.flush()
    output.chmod(0o644)

    info = output.stat()
    if copied != source_bytes or not stat.S_ISREG(info.st_mode):
        output.unlink(missing_ok=True)
        raise ValueError("payload copy did not complete as a regular file")
    print(f"INPUT_SHA256={sha256(source)}")
    print(f"PAYLOAD_SHA256={sha256(output)}")
    print(f"PAYLOAD_BYTES={output_bytes}")
    print(f"PAYLOAD_BLOCKS={output_bytes // SECTOR_SIZE}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (OSError, ValueError) as error:
        print(f"prepare-hostdisk-payload: {error}", file=sys.stderr)
        raise SystemExit(1)
