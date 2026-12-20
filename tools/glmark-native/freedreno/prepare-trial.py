#!/usr/bin/env python3
"""Prepare an unselected lab kit from a verified B13 session. No disk writes."""
import argparse
import contextlib
import sys
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tarfile
import tempfile


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def check_manifest(root, name):
    subprocess.run(["sha256sum","-c","--quiet",name],cwd=root,check=True)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    for k in ("state","gl_kit","trixie_lib","dest"):
        p.add_argument(k,type=lambda s: Path(s).resolve())
    p.add_argument("--experimental-apple-gld-kc", type=Path, metavar="KC",
                   help="isolated diagnostic only, requires the matching GLD-capable B13 plugin")
    p.add_argument("--guest-release", type=Path, help="complete B13 development guest release")
    p.add_argument("--guest-firmware", type=Path, help="matching output of the normal guest_pair build")
    a=p.parse_args()
    if bool(a.guest_release) != bool(a.guest_firmware):
        p.error("supply both the guest release and the matching firmware")
    if a.experimental_apple_gld_kc and not a.guest_release:
        p.error("the stock B13 Metal plugin cannot initialize the Apple GLD")
    record=json.loads((a.state/"session.json").read_text())
    launcher=record["launcher"]
    archive=a.state/"prepared"/("kit-"+launcher[:16]+".tar.gz")
    if record.get("upgrade") or sha(archive)!=record["archive"]:
        p.error("expected a verified full B13 archive")
    check_manifest(a.trixie_lib, str(Path(__file__).resolve().with_name("link.sha256")))
    check_manifest(a.gl_kit,"SHA256SUMS")
    check_manifest(a.gl_kit/"model","sha256")
    a.dest.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(dir=a.dest) as t:
        root=Path(t)
        with tarfile.open(archive) as tar:
            if any(not (m.isfile() or m.isdir()) for m in tar.getmembers()):
                p.error("unsafe archive member")
            tar.extractall(root,filter="data")
        start=root/"start.sh"
        inventory=root/"sha256.installed"
        digest=sha(inventory)
        if (sha(start)!=launcher or start.read_text().count(digest)!=1 or
                (root/"GRAPHICS").read_text().strip()!="b13"):
            p.error("launcher mismatch")
        check_manifest(root,"sha256.installed")
        # A trial is private and never selected for the module's next boot.
        files={line.split("  ",1)[1] for line in inventory.read_text().splitlines()}
        def put(src,name):
            shutil.copyfile(src,root/name)
            files.add(name)
        kc=a.experimental_apple_gld_kc
        if a.guest_release:
            # Let the regular installer verify the pair and bind its disk and
            # launch checks. Do not transfer guest files from a host-only build.
            disk=(root/"WORK-DISK").read_text().strip()
            if disk != record["dir"]+"/work.img":
                p.error("unexpected test disk")
            old=(root/"boot-probe.sh").read_text()
            uuids=[re.search(" "+key+"_uuid=([0-9A-F-]{36})",old)[1]
                   for key in ("root","boot","preboot")]
            for name in ("guest-install.sh","MANIFEST.json","yudi-payload.img"):
                put(a.guest_release/name,"guest/"+name)
            for name in ("trustcache.bin","trustcache-manifest.json"):
                put(a.guest_firmware/name,"firmware/"+name)
            if kc:
                put(kc,"firmware/kc.bin")
            inv={k:sha(root/k) for k in files}
            release={"kc":{"kc_sha256":inv["firmware/kc.bin"]},
                     "android_module_sha256":{k.split("/")[1]:v for k,v in inv.items()
                                             if k.startswith("modules/")},
                     "graphics_source":(root/"SOURCE-REVISION").read_text().strip(),
                     "paired_runtime_sha256":inv}
            # Both files are generated on this temporary copy.
            pinned={k:(root/k).read_bytes() for k in ("host-runtime.sh","start-main.sh")}
            inventory.unlink()
            (root/"start-main.sh").unlink()
            binder=Path(__file__).resolve().parents[2]/"device-launch/bind-candidate.py"
            with contextlib.redirect_stdout(sys.stderr):
                runpy.run_path(str(binder))["bind"](root,release,record["inode"],record["bytes"],
                    disk=disk,root_uuid=uuids[0],boot_uuid=uuids[1],preboot_uuid=uuids[2],consumer=record["app"])
            check_manifest(root,"sha256.installed")
            # Rebinding also updates the launcher templates to the local tree.
            # Keep the selected session's startup and heap policy in isolation.
            for name,data in pinned.items():
                (root/name).write_bytes(data)
            digest=sha(inventory)
            files={line.split("  ",1)[1] for line in inventory.read_text().splitlines()}
            record["firmware"]=inv["firmware/trustcache.bin"]
        current=sha(root/"firmware/kc.bin")
        if (root/"boot-probe.sh").read_text().count(current)!=1 or start.read_text().count(digest)!=1:
            p.error("boot pin mismatch")
        put(a.gl_kit/"xm2v-hostcall-fdgl","bin/xm2v-hostcall")
        for lib in ("libEGL.so.1","libGLdispatch.so.0","libOpenGL.so.0"):
            put(a.trixie_lib/lib,"lib/"+lib)
        for lib in ("libEGL_mesa.so.0","libgbm.so.1","libgallium-27.0.0-devel.so"):
            put(a.gl_kit/"model/lib"/lib,"lib/"+lib)
        put(a.gl_kit/"model/vendor.json","share/fdgl.json")
        put(a.gl_kit/"model/mesa.revision","share/mesa.revision")
        worker=root/"host-runtime.sh"
        anchor='    export YUDI_M2V_MULTI=1 '
        if worker.read_text().count(anchor)!=1:
            p.error("host launch format mismatch")
        worker.write_text(worker.read_text().replace(anchor,
            '    export __EGL_VENDOR_LIBRARY_FILENAMES="$P/share/fdgl.json"\n'+anchor))
        inventory.write_text(''.join(f'{sha(root/name)}  {name}\n' for name in sorted(files)))
        start.write_text(start.read_text().replace(digest,sha(inventory)))
        check_manifest(root,"sha256.installed")
        (a.dest/"prepared").mkdir(mode=0o700)
        key=sha(start)
        target=a.dest/"prepared"/("kit-"+key[:16]+".tar.gz")
        with tarfile.open(target,"w:gz",compresslevel=2) as out:
            out.add(root,arcname='.')
        record.update(launcher=key,archive=sha(target),tag="zero-diag-installer-"+key[:16],
                      observed_tag=None,stage="prepared",trial_parent=launcher,trial_kc=current,
                      trial_apple_gld=kc is not None)
        (a.dest/"session.json").write_text(json.dumps(record,indent=2)+"\n")
        print(key,record["archive"])


if __name__=="__main__":
    main()
