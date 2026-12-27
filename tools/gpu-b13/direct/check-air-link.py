#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compare independent AIR compiles using the same local Turnip link inputs."""
import argparse
from hashlib import sha256
from pathlib import Path
import shlex
import subprocess


def compare(mesa, first, second, dest):
    build = (mesa / "build").resolve(strict=True)
    target = "src/freedreno/vulkan/yudi-tu-pass"
    commands = subprocess.check_output(["ninja", "-t", "commands", target], cwd=build, text=True)
    link = shlex.split(commands.splitlines()[-1])
    if link[:3] != ["aarch64-linux-gnu-g++", "-o", target]:
        raise ValueError("Unknown Turnip link recipe")
    positions = [i for i, value in enumerate(link) if value.endswith("/wire/libyudi_tu_air.a")]
    if len(positions) != 1:
        raise ValueError("Expected one AIR archive in the link")
    libs = [(base / "libyudi_tu_air.a").resolve(strict=True) for base in (first, second)]
    if libs[0].samefile(libs[1]):
        raise ValueError("Use independent AIR build directories")
    dest = dest.resolve()
    dest.mkdir()
    outputs = []
    for index, lib in enumerate(libs):
        output = dest / f"link-{index}"
        args = link.copy()
        args[2], args[positions[0]] = str(output), str(lib)
        subprocess.run(args, cwd=build, check=True)
        print(sha256(output.read_bytes()).hexdigest(), output.name)
        outputs.append(output)
    if outputs[0].read_bytes() != outputs[1].read_bytes():
        raise ValueError("Different executables with only the AIR input changed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("mesa", "first", "second", "dest"):
        parser.add_argument(arg, type=Path)
    opts = parser.parse_args()
    compare(opts.mesa, opts.first, opts.second, opts.dest)
