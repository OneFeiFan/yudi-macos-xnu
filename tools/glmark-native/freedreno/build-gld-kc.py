#!/usr/bin/env python3
"""Opt in to the system AppleMetalOpenGLRenderer for an isolated yudi KC."""
import argparse
import hashlib
import json
from pathlib import Path
import plistlib
import shutil
import subprocess
import sys
import tempfile


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def entry(kc_path):
    from fileset_kc import Kernelcache
    data = kc_path.read_bytes()
    kc = Kernelcache(data)
    sec = next(x["sections"][0] for x in kc.segments if x["name"] == "__PRELINK_INFO")
    off = kc.file_offset(sec["va"], sec["size"])
    pl = plistlib.loads(data[off:off + sec["size"]].split(b"\0", 1)[0])
    hits = [e for e in pl["_PrelinkInfoDictionary"]
            if e.get("CFBundleIdentifier") == "org.xnulinux.driver.XnuCpuMetal"]
    if len(hits) != 1:
        raise ValueError("expected one XnuCpuMetal")
    return hits[0]["IOKitPersonalities"]["XnuCpuMetal"]


def main():
    p = argparse.ArgumentParser(description=__doc__)
    for name in ("kit_kernel", "stock", "guest_kernel", "current_kc", "output"):
        p.add_argument(name, type=lambda s: Path(s).resolve())
    a = p.parse_args()
    root = a.kit_kernel
    meta = json.loads((root / "kernel.json").read_text())
    if sha(a.stock) != meta["stock_sha256"] or a.output.exists():
        p.error("stock mismatch or destination exists")
    subprocess.run(["sha256sum", "-c", "--quiet", "SHA256SUMS"], cwd=root, check=True)
    sys.path.insert(0, str(root / "scripts"))
    spec = json.loads((root / "drivers/XnuCpuMetal.json").read_text())
    if spec["personalities"]["XnuCpuMetal"].get("IOGLBundleName") is not None:
        p.error("already has a GL renderer")
    name = "AppleMetalOpenGLRenderer"
    with tempfile.TemporaryDirectory(dir=a.output.parent) as d:
        tmp = Path(d)
        driver = tmp / "XnuCpuMetal.json"
        for trial in (False, True):
            kc = tmp / ("trial" if trial else "baseline")
            if trial:
                spec["personalities"]["XnuCpuMetal"]["IOGLBundleName"] = name
                driver.write_text(json.dumps(spec))
            drivers = [driver if trial and x == "XnuCpuMetal" else root / "drivers" / (x + ".json")
                       for x in meta["drivers"]]
            subprocess.run([sys.executable, "-B", "scripts/kc-build.py", a.stock, a.guest_kernel,
                            kc, "--keep", *meta["keep"], "--native", *drivers], cwd=root, check=True)
            if not trial and sha(kc) != sha(a.current_kc):
                p.error("base KC differs from current KC; preserve the currently loaded patches")
        subprocess.run([sys.executable, "-B", "scripts/verify-hosted-kc.py", kc], cwd=root, check=True)
        old, new = entry(a.current_kc), entry(kc)
        if "IOGLBundleName" in old or new != {**old, "IOGLBundleName": name}:
            p.error("unexpected accelerator properties")
        with kc.open("rb") as src, a.output.open("xb") as dst:
            shutil.copyfileobj(src, dst)
        print(f"previous={sha(a.current_kc)} candidate={sha(a.output)} IOGLBundleName={name}")


if __name__ == "__main__":
    main()
