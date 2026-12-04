#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Check each decoded layer in order; adapted from xnulinux-gpu macos27."""

import hashlib
from pathlib import Path
import sys


def validate(manifest, image):
    with manifest.open(encoding="ascii") as rows, image.open("rb") as source:
        for row in rows:
            index, _, _, expanded, expected = row.split()
            remaining = int(expanded)
            digest = hashlib.sha256()
            while remaining:
                chunk = source.read(min(1 << 20, remaining))
                if not chunk:
                    raise ValueError(f"ASIF truncated in layer {index}")
                digest.update(chunk)
                remaining -= len(chunk)
            if digest.hexdigest() != expected:
                raise ValueError(f"ASIF SHA-256 mismatch in layer {index}")
        if source.read(1):
            raise ValueError("ASIF contains bytes after the last layer")


if __name__ == "__main__":
    try:
        validate(Path(sys.argv[1]), Path(sys.argv[2]))
    except (OSError, ValueError) as error:
        raise SystemExit(str(error)) from error
    print("ASIF layer validation passed")
