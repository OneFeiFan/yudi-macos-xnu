#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Build a private opt-in REC delta. Never select a release or touch a disk."""
import hashlib
import io
import os
from pathlib import Path
import re
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "tools/installer"))
from runtime_update import delta
from updates import safe

# The B13 ABI and recovery launcher are paired. A different base needs review.
PINS = {
    "bin/xm2v-hostcall": "3eec3d1d76a6d04cc43a04fa9e3f54e2a8a9f9e5e7a0545046da2b5a5acd0ac1",
    "lib/libxnu_m2v.so": "26dfee96b281e8ff9886947b6cea00989584f51255e2e18048df793430db4793",
    "host-runtime.sh": "87b6361d149722402b2604d4f1646de287057b5c6b17e010dbb03f4219908efb",
}


def digest(data):
    return hashlib.sha256(data).hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def config(sha):
    return f"revision=kit-{sha[:16]}\nlauncher_sha256={sha}\n"


def main(src, host, worker, dst):
    os.umask(0o077)
    conf = (src / "candidate.conf").read_text()
    parent = conf.split("launcher_sha256=")[-1].strip()
    require(re.fullmatch("[0-9a-f]{64}", parent) and conf == config(parent), "base identity")
    old = "kit-" + parent[:16]
    archive = src / (old + ".tar.gz")
    script = (src / "recovery.sh").read_text()
    old_hash = digest(archive.read_bytes())
    for name in ("candidate.conf", "select-kit.sh", "stage-kit.sh", archive.name):
        checksum = old_hash if name == archive.name else digest((src/name).read_bytes())
        require(f"verify {name} {checksum}" in script, "stale " + name)
    require(script.count(old_hash) == 2 and script.count(parent) == 1 and
            script.count(old) == 2 and 'exec sh ./stage-kit.sh "$PWD" "$target" ' + old_hash + '\n' in script,
            "unexpected REC wrapper")
    files, dirs, seen = {}, [], set()
    with tarfile.open(archive) as source:
        for item in source:
            key = item.name.removeprefix("./")
            require((safe(key) or (item.isdir() and key == ".")) and key not in seen, "unsafe kit path")
            seen.add(key)
            if item.isdir():
                dirs.append(item)
                continue
            require(item.isfile() and not item.linkname, "non-file")
            files[key] = (item, source.extractfile(item).read())
    require(digest(files["start.sh"][1]) == parent and files["GRAPHICS"][1].strip() == b"b13",
            "not selected B13 launcher")
    manifest = files["sha256.installed"][1]
    original = {name: digest(data) for name, (_, data) in files.items()
                if name not in ("start.sh", "sha256.installed")}
    require(sorted(manifest.decode().splitlines()) == sorted(f"{h}  {k}" for k, h in original.items()),
            "partial base")
    require(PINS.items() <= original.items() and "bin/yudi-tu-server" not in original, "unpaired ABI")
    runtime = files["host-runtime.sh"][1]
    key = b"    export YUDI_M2V_MULTI=1 "
    require(runtime.count(key) == 1, "unexpected host launcher")
    changes = {"bin/xm2v-hostcall": host.read_bytes(), "bin/yudi-tu-server": worker.read_bytes(),
               "host-runtime.sh": runtime.replace(key, b'    export YUDI_TU_WORKER="$P/bin/yudi-tu-server"\n' + key)}
    for name, data in changes.items():
        if name.startswith("bin/"):
            require(data[:6] == b"\x7fELF\x02\x01" and data[18:20] == b"\xb7\x00", "need arm64 ELF")
    require(b"YUDI_TU_WORKER" in changes["bin/xm2v-hostcall"], "missing worker selector")
    hashes = {**original, **{name: digest(data) for name, data in changes.items()}}
    new_manifest = "".join(f"{hashes[k]}  {k}\n" for k in sorted(hashes)).encode()
    start = files["start.sh"][1]
    require(start.count(digest(manifest).encode()) == 1, "manifest binding")
    changes["sha256.installed"] = new_manifest
    changes["start.sh"] = start.replace(digest(manifest).encode(), digest(new_manifest).encode())
    sha = digest(changes["start.sh"])
    rev = "kit-" + sha[:16]
    require(rev != old and not dst.exists(), "need a new target")
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        stage = Path(tmp)
        for name, data in changes.items():
            meta = tarfile.TarInfo("./" + name)
            meta.mode = 0o600 if name == "sha256.installed" else 0o700
            meta.size = len(data)
            files[name] = (meta, data)
        full = stage / "full.tar"
        with tarfile.open(full, "x") as tar:
            for folder in dirs:
                tar.addfile(folder)
            for item, data in files.values():
                tar.addfile(item, io.BytesIO(data))
        payload = stage / (rev + ".tar.gz")
        count = delta(full, payload, original)
        full.unlink()
        require(count == len(original)-2, "unexpected copy plan")
        with tarfile.open(payload) as transfer:
            reused = set(transfer.extractfile("COPY-FROM").read().decode().splitlines())
            require(reused == set(original) - changes.keys(), "bad delta table")
            actual = {m.name.removeprefix("./"): transfer.extractfile(m).read()
                      for m in transfer if m.isfile() and m.name != "COPY-FROM"}
            require(actual == changes, "unexpected delta contents")
        # runtime_update.delta uses the wall clock for the gzip header.
        # Keep the kit reproducible across machines without changing the installer.
        with payload.open("r+b") as f:
            require(f.read(3) == bytes.fromhex("1f8b08"), "bad gzip header")
            f.seek(4)
            f.write(bytes(4))
        payload_hash = digest(payload.read_bytes())
        script = script.replace(parent, sha).replace(old, rev).replace(digest(conf.encode()), digest(config(sha).encode()))
        script = script.replace(old_hash, payload_hash).replace(
            '"$target" ' + payload_hash + '\n', '"$target" ' + payload_hash + ' ' + parent + '\n')
        for name in ("select-kit.sh", "stage-kit.sh"):
            (stage / name).write_bytes((src / name).read_bytes())
        (stage / "candidate.conf").write_text(config(sha))
        (stage / "recovery.sh").write_text(script)
        stage.rename(dst)
    print(f"{old} -> {rev} reused={count} new={len(changes)} bytes={(dst / payload.name).stat().st_size}")
    print(f"restore while stopped: sh recovery.sh restore  # expect {old}")


if __name__ == "__main__":
    if len(sys.argv) != 5:
        sys.exit("usage: session-kit.py PREPARED PAIRED_HOST TU_WORKER NEW_OUT")
    main(*(Path(a) for a in sys.argv[1:]))
