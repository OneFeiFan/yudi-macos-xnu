#!/usr/bin/env python3
"""Offline compile checks only. All patched trees and outputs are temporary."""
import argparse
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "source/xnulinux"
MEM = SRC / "fki-memory"


def guest(work, k27):
    # Reuse compiler flags and generated headers only. Never write into the
    # reference checkout or use a previously built object as evidence.
    tree = k27 / "xnu"
    stage = work / "guest"
    series = sorted((SRC / "xnu-patches").glob("*.patch")) + sorted(MEM.glob("00*.patch"))
    series.append(MEM / "guest-service.patch")
    paths = {Path(line[6:].split("\t")[0]) for patch in series for line in patch.read_text().splitlines()
             if line.startswith(("+++ b/", "--- a/"))}
    for rel in paths:
        if rel.is_absolute() or ".." in rel.parts:
            raise ValueError("invalid patch member")
        if (tree / rel).is_file():
            (stage / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(tree / rel, stage / rel)
    runpy.run_path(str(SRC / "scripts/apply-hosted-patches.py"))["apply_series"](stage, series)
    files = {tree / p.relative_to(stage): p for p in stage.rglob("*") if p.is_file()}
    for p in (SRC / "xnu-patches/include").glob("*.h"):
        files[tree / "EXTERNAL_HEADERS/linux64" / p.name] = p
    for name in ("loan.h", "guest-loan.h", "guest-exchange.h", "guest-service.h"):
        files[tree / "EXTERNAL_HEADERS/linux64" / name] = MEM / name
    overlay = work / "overlay.json"
    overlay.write_text(json.dumps({"version": 0, "use-external-names": True, "roots": [
        {"name": str(k), "type": "file", "external-contents": str(v)} for k, v in files.items()]}))
    for unit in ("vm_resident", "linux64_host"):
        record, = (k27 / "obj").rglob(unit + ".o.json")
        info = json.loads(record.read_text().strip().rstrip(","))
        args = info["arguments"]
        if (args[1] != "-xc" or args[3] != "-o" or args[4] != unit + ".o" or
                any(i.startswith(("-MF", "-MJ", "-serialize", "-save-temps")) for i in args)):
            raise ValueError("Expected a matching K27 Clang compile record")
        args[2] = str(files[Path(args[2])])
        obj, deps = work / (unit + ".o"), work / (unit + ".d")
        args[4] = str(obj)
        args.extend(["-ivfsoverlay", str(overlay), "-MD", "-MF", str(deps), "-Wno-missing-include-dirs"])
        subprocess.run(args, cwd=info["directory"], check=True)
        required = [Path(args[2])]
        if unit == "vm_resident":
            required += [stage / "osfmk/arm/pmap/pmap.h", MEM / "guest-service.h",
                         MEM / "guest-loan.h", MEM / "guest-exchange.h"]
        dependencies = deps.read_text()
        missing = [p for p in required if str(p) not in dependencies]
        if missing or not obj.stat().st_size:
            raise ValueError(f"{unit}: empty object or missing dependencies {missing}")
        print(f"FKI guest object OK: {unit}", flush=True)


def host(work, ack):
    # Keep the experimental exporter out of all normal device bundles.
    for name in ("source/graphics/host", "source/graphics/scanout-provider", "source/xnulinux/xnu-ko",
                 "source/xnulinux/fki-memory", "source/xnulinux/xnu-patches/include"):
        shutil.copytree(ROOT / name, work / name)
    for name in ("iosurface_import.h", "shared_scanout.h"):
        shutil.copyfile(SRC / name, work / "source/xnulinux" / name)
    (work / "tools").mkdir()
    script = work / "tools/build-kmods.sh"
    shutil.copyfile(ROOT / "tools/build-kmods.sh", script)
    modules = work / "modules"
    subprocess.run(["bash", script, ack, modules], cwd=work, check=True,
                   env=dict(os.environ, YUDI_GRAPHICS="b13", YUDI_FKI_EXTENTS="1", YUDI_FKI_LOANS="1"))
    imports = subprocess.check_output(["modprobe", "--dump-modversions", modules / "xnu.ko"], text=True)
    exports, = modules.glob("build.*/graphics/host/Module.symvers")
    def versions(text):
        return {fields[1]: fields[0] for row in text.splitlines()
                if len(fields := row.split()) >= 2}
    actual = versions(imports)
    symbols = versions(exports.read_text())
    symbols.update(versions((ack / "Module.symvers").read_text()))
    for symbol in ("yudi_export_guest_loan", "yudi_older_borrower", "sync_file_get_fence",
                   "dma_fence_get_status", "dma_fence_release", "cancel_delayed_work_sync"):
        if symbol not in actual or actual[symbol] != symbols.get(symbol):
            raise ValueError(f"Missing or mismatched import: {symbol}")
        print(f"FKI temporary module link OK: {symbol} {actual[symbol]}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--k27-out", type=Path, help="prepared k27 folder with xnu/ and obj/ compile records")
    ap.add_argument("--kernel-out", type=Path, help="configured FKI kernel output, requires ACK_BIN")
    args = ap.parse_args()
    if not args.k27_out and not args.kernel_out:
        ap.error("select at least one build")
    (ROOT / "out").mkdir(exist_ok=True)
    with TemporaryDirectory(dir=ROOT / "out") as folder:
        if args.k27_out:
            guest(Path(folder), args.k27_out.resolve())
        if args.kernel_out:
            host(Path(folder), args.kernel_out.resolve())
