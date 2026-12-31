#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Relink the REC kernel from the same build’s k27 object records (12 jobs)."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
from pathlib import Path
import runpy
import shlex
import shutil
import subprocess


# Changes that the hosted k27 objects may not have yet.
SHARED = ("0001-linux64-exclude-unowned-ranges", "0002-linux64-host-pages-in-holes", "guest-service")
OPTIONS = ("preboot/0032-linux64-system-preboot.patch", "options/host-events.patch")
SUFFIX = "0033"


def touched(patches):
    """The sources that these patches change. One left out keeps its old object,
    and nothing says that the patch is missing: Preboot was still unmounted
    under launchd, with 0032 in the source."""
    names = [n for p in patches for n in re.findall(r"^\+\+\+ b/(\S+)", p.read_text(encoding="utf-8"), re.M)]
    return {n for n in names if Path(n).suffix in {".c", ".cpp", ".s"}}


def relink(obj, work):
    source = Path(__file__).resolve().parents[3]/"source/xnulinux"
    patches = source/"xnu-patches"
    memory = source/"fki-memory"
    tree = work/"xnu"
    base = obj.parents[1]/"xnu"
    if os.path.lexists(work):
        raise ValueError("choose a new build directory")
    if not (obj/"link.filelist").is_file() or not base.is_dir():
        raise ValueError("need the same build's k27 link records and source")
    if work.resolve().is_relative_to(base.resolve()) or work.resolve().is_relative_to(obj):
        raise ValueError("keep the output outside the input trees")
    work.mkdir(parents=True)
    shutil.copytree(base.resolve(), tree, symlinks=True)
    lib = runpy.run_path(str(source/"scripts/apply-hosted-patches.py"))
    # Start from this build's hosted k27 objects. Reapply only the missing
    # suffix of each series to the private source copy.
    lib["apply_series"](tree, sorted(patches.glob("*.patch")))
    shared = [memory/f"{n}.patch" for n in SHARED]
    lib["apply_series"](tree, shared)
    options = [patches/n for n in OPTIONS]
    for option in options:
        lib["apply_series"](tree, [option])
    # A build option reaches every file, a relink only a few.
    for config in sorted((tree/"config").glob("MASTER*")):
        if config.read_bytes() != (base/"config"/config.name).read_bytes():
            raise ValueError(f"{config.name} changed: build the whole k27 kernel from the patched source first")
    include = tree/"EXTERNAL_HEADERS/linux64"
    for h in sorted((patches/'include').glob('*.h')):
        shutil.copyfile(h, include/h.name)
    for h in ('loan.h', 'guest-loan.h', 'guest-exchange.h', 'guest-service.h'):
        shutil.copyfile(memory/h, include/h)

    # Also what includes the changed headers.
    units = {
        "bsd/net/necp.c", "bsd/kern/kern_exec.c", "bsd/kern/kern_descrip.c", "bsd/kern/kern_mman.c",
        "bsd/vm/vm_unix.c", "bsd/kern/linux64_host.c",
        "osfmk/arm/pmap/pmap.c", "osfmk/arm/pmap/pmap_data.c",
        "osfmk/arm64/arm_vm_init.c", "osfmk/vm/vm_resident.c",
        "osfmk/arm/machine_routines_common.c",
    } | touched(shared+options+[p for p in patches.glob("*.patch") if p.name >= SUFFIX])

    def build(unit):
        relative = Path(unit)
        name = relative.with_suffix(".o").name
        record = obj / relative.parts[0] / "DEVELOPMENT" / f"{name}.json"
        recipe = json.JSONDecoder().raw_decode(record.read_text())[0]
        args = recipe["arguments"]
        src = args.index(recipe["file"])
        original = Path(recipe["file"]).resolve()
        if original != (base/relative).resolve() or args[args.index("-o") + 1] != name:
            raise ValueError("wrong compile input: " + unit)
        args[src] = str(work / "xnu" / relative)
        args[args.index("-o") + 1] = str(work / name)
        args[1:1] = ["-I", str(work / "xnu/osfmk"), "-I", str(work / "xnu/EXTERNAL_HEADERS")]
        args += ["-iquote", str(original.parent), "-fdebug-compilation-dir=yudi/obj"]
        filtered = []
        it = iter(args)
        for arg in it:
            if arg in {"-MF", "-MJ", "-MT", "-MQ"}:
                next(it)
            elif arg not in {"-MMD", "-MD", "-MP"}:
                filtered.append(arg)
        with (work / f"{name}.log").open("w") as log:
            subprocess.run(filtered, cwd=recipe["directory"], stdout=log, stderr=subprocess.STDOUT,
                           env=dict(os.environ, CCC_OVERRIDE_OPTIONS="+-Wno-error=missing-designated-field-initializers"), check=True)
        return name

    with ThreadPoolExecutor(max_workers=12) as pool:
        changed = set(pool.map(build, sorted(units)))
    files = [Path(line) for line in (obj / "link.filelist").read_text().splitlines()]
    for name in changed:
        if sum(item.name == name for item in files) != 1:
            raise ValueError("missing or repeated link input: " + name)
    staged = work / "kernel.filelist"
    staged.write_text("".join(f"{work / item.name if item.name in changed else item}\n" for item in files))
    ld = shlex.split((obj / ".LDFLAGS").read_text().strip("\0\n"))
    archives, = obj.glob("mach*.link/*linkarchives")
    args = ld[:-1] + ["-filelist", staged] + [obj / n for n in
        ("lastkerneldataconst.o", "lastkernelconstructor.o", "nonlto.o", "version.o")] + [
        "-o", work / "kernel-k27.macho", ld[-1]] + shlex.split(archives.read_text())
    with (work / "kernel-link.log").open("w") as log:
        subprocess.run(args, cwd=work, stdout=log, stderr=subprocess.STDOUT, check=True,
                       env=dict(os.environ, GUNYAH_APPLE_TARGET="arm64e-apple-ios26.0", RC_ProjectSourceVersion="12377.121.6"))


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("objects", type=Path)
    cli.add_argument("output", type=Path)
    args = cli.parse_args()
    relink(args.objects.resolve(), args.output.absolute())
