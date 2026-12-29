#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reuse the Turnip link for AIR comparison or an isolated KGSL test."""
import argparse
from hashlib import sha256
from pathlib import Path
import shlex
import subprocess


def recipe(mesa):
    build = (mesa / "build").resolve(strict=True)
    target = "src/freedreno/vulkan/yudi-tu-pass"
    commands = subprocess.check_output(["ninja", "-t", "commands", target], cwd=build, text=True)
    link = shlex.split(commands.splitlines()[-1])
    if link[:3] != ["aarch64-linux-gnu-g++", "-o", target]:
        raise ValueError("Unknown Turnip link recipe")
    positions = [i for i, value in enumerate(link) if value.endswith("/wire/libyudi_tu_air.a")]
    if len(positions) != 1:
        raise ValueError("Expected one AIR archive in the link")
    return build, link, positions[0]


def isolated_check(exe):
    # Inspect the linked binary. The test and the server share Mesa and AIR
    # but only the latter may acquire a B13 hostcall endpoint.
    data = exe.read_bytes()
    symbols = subprocess.check_output(
        ["aarch64-linux-gnu-nm", "--defined-only", exe], text=True)
    names = {line.split()[-1] for line in symbols.splitlines() if line.strip()}
    if b"/dev/xnu-hostcall" in data or {"xr_render", "xr_maps_take_fd"} & names:
        raise ValueError("Isolated KGSL test contains a B13 host endpoint")
    if b"/dev/dma_heap/system" not in data or not {
            "yudi_air_link", "xm2v_render_pipeline_new", "xm2v_command_buffer_commit",
            "xm2v_render_encoder_set_fragment_sampler"} <= names:
        raise ValueError("Isolated test missing DMA heap or AIR rendering")
    print(sha256(data).hexdigest(), exe.name)


def hardware(mesa):
    # Same compiled xr_pass.cc and static AIR/Turnip objects. A different
    # main replaces the entire hostcall archive for the isolated test.
    build, link, _ = recipe(mesa)
    fixture, = (i for i, arg in enumerate(link) if arg.endswith("/wire/libfixture.a"))
    source = Path(__file__).resolve().with_name("kgsl-test.c")
    obj = build / "kgsl-test.o"
    subprocess.run(["aarch64-linux-gnu-gcc", "-std=gnu11", "-O2", "-Wall", "-Werror",
                    "-I", build.parent / "wire", "-c", source, "-o", obj], check=True)
    output = build.parent / "kgsl-check"
    link[2], link[fixture] = str(output), str(obj)
    subprocess.run(link, cwd=build, check=True)
    isolated_check(output)


def compare(mesa, first, second, dest):
    build, link, position = recipe(mesa)
    libs = [(base / "libyudi_tu_air.a").resolve(strict=True) for base in (first, second)]
    if libs[0].samefile(libs[1]):
        raise ValueError("Use independent AIR build directories")
    dest = dest.resolve()
    dest.mkdir()
    outputs = []
    for index, lib in enumerate(libs):
        output = dest / f"link-{index}"
        args = link.copy()
        args[2], args[position] = str(output), str(lib)
        subprocess.run(args, cwd=build, check=True)
        print(sha256(output.read_bytes()).hexdigest(), output.name)
        outputs.append(output)
    if outputs[0].read_bytes() != outputs[1].read_bytes():
        raise ValueError("Different executables with only the AIR input changed")


if __name__ == "__main__":
    import sys
    if len(sys.argv) == 3 and sys.argv[1] == "--kgsl":
        hardware(Path(sys.argv[2]))
        sys.exit(0)
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("mesa", "first", "second", "dest"):
        parser.add_argument(arg, type=Path)
    opts = parser.parse_args()
    compare(opts.mesa, opts.first, opts.second, opts.dest)
