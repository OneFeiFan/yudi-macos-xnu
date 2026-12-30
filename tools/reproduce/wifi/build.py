#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Rebuild the five standalone REC Wi-Fi components from pinned inputs."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
MENU = ROOT / "tools/boot-menu"
WIFI = MENU / "wifi"
FILES = MENU / "files"
CC = "aarch64-linux-gnu-gcc"
READELF = "aarch64-linux-gnu-readelf"
VENDOR_LIBS = (
    "ld-linux-aarch64.so.1", "libc.so.6", "libm.so.6", "libslirp.so.0",
    "libglib-2.0.so.0", "libpcre2-8.so.0",
)
INPUTS = ("ubuntu-arm64.sha256", "kit-network.sha256")
COMPONENTS = ("guest.sh", "lease.sh", "link.sh", "wpa_supplicant", "xnu-net")


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def lock(name):
    entries = []
    for row in (WIFI / name).read_text().splitlines():
        digest, origin = row.split()
        entries.append((digest, origin))
    return entries


def from_lock(directory, origin, expected):
    path = directory / Path(origin).name
    if sha(path) != expected:
        raise ValueError(f"SHA-256 mismatch: {path}")
    return path


def run(*command, **kwargs):
    return subprocess.run(command, check=True, **kwargs)


def capture(*command):
    return run(*command, stdout=subprocess.PIPE, text=True).stdout.strip()


SIGNER = "CED62F17BB727A48FC50762E2A15898770574541"


def extract_source(dsc, keyring, target):
    """Require the pinned uploader and dpkg's own source checks, without a user keyring."""
    if not keyring.is_file() or keyring.is_symlink():
        raise ValueError("missing standalone WPA public key")
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        home = Path(tmp)
        keys = home / ".gnupg" / "trustedkeys.gpg"
        keys.parent.mkdir(mode=0o700)
        shutil.copyfile(keyring, keys)
        status = capture("gpgv", "--homedir", keys.parent, "--keyring", keys,
                         "--status-fd", "1", dsc)
        signers = [line.split()[2] for line in status.splitlines()
                   if line.startswith("[GNUPG:] VALIDSIG ")]
        if signers != [SIGNER]:
            raise ValueError("unexpected WPA signer")
        run("dpkg-source", "--require-valid-signature", "-x", dsc, target,
            env=dict(os.environ, HOME=str(home)))


def prepare_station(inputs, station, nonshared):
    sysroot = station / "sys"
    vendor = station / "network"
    link = station / "link"
    for folder in (sysroot, vendor, link):
        folder.mkdir(parents=True)

    package_inputs = lock(INPUTS[0])
    vendor_hashes = {origin: digest for digest, origin in lock(INPUTS[1])}
    package_paths = [from_lock(inputs / "deps", origin, digest)
                     for digest, origin in package_inputs]
    vendor_paths = [from_lock(inputs / "network", name, vendor_hashes[name])
                    for name in VENDOR_LIBS]
    for path in package_paths:
        if path.suffix == ".deb":
            run("dpkg-deb", "-x", path, sysroot)
    dsc, = (path for path in package_paths if path.suffix == ".dsc")
    extract_source(dsc, inputs / "uploader.gpg", station / "wpa")

    upstream = station / "wpa/wpa_supplicant"
    shutil.copyfile(WIFI / "wpa.config", upstream / ".config")
    run("patch", "-s", "--batch", "--forward", "--fuzz=0", "-p1",
        "-i", WIFI / "scan-station.patch", cwd=upstream)
    (upstream / "yudi").mkdir()
    for name in ("scan.c", "scan.h", "scan-abi.h", "scan-run.inc"):
        shutil.copyfile(WIFI / name, upstream / "yudi" / name)
    for path in vendor_paths:
        shutil.copyfile(path, vendor / path.name)
    (link / "libc.so").write_text(
        f"GROUP ( {vendor / 'libc.so.6'} {nonshared} "
        f"AS_NEEDED ( {vendor / 'ld-linux-aarch64.so.1'} ) )\n"
    )
    (link / "libm.so").symlink_to("../network/libm.so.6")
    return {
        **{f"deps/{Path(origin).name}": digest for digest, origin in package_inputs},
        **{f"network/{name}": vendor_hashes[name] for name in VENDOR_LIBS},
    }


def build_net_pick(station, sources, output):
    """Use the network utility's source projection and flags from FILE-8."""
    run(sys.executable, "-IB", MENU / "share/stage.py", sources)
    inc = station / "sys/usr/include"
    vendor = station / "network"
    run(CC, "-std=gnu11", "-O2", "-Wall", "-Wextra", "-Werror", "-fPIE", "-pie",
        "-fstack-protector-strong", "-Wl,-z,noexecstack,-z,relro,-z,now",
        f"-I{sources}", f"-I{FILES}", f"-I{inc}/aarch64-linux-gnu", f"-I{inc}",
        f"-L{station / 'link'}", f"-Wl,-rpath-link,{vendor}",
        "-DYUDI_REC_RESOLVER", "-DYUDI_WIFI_ROUTE=1", "-Wno-unused-parameter",
        sources / "xnu_net.c", vendor / "libslirp.so.0", "-o", output / "xnu-net")
    shutil.copyfile(sources / "guest.sh", output / "guest.sh")


def verify(component_dir):
    expected = json.loads((ROOT / "manifests/native-components.json").read_text())["files"]
    records = {}
    mismatches = []
    for name in COMPONENTS:
        path = component_dir / name
        path.chmod(0o755)
        if name.endswith(".sh"):
            run("sh", "-n", path)
        else:
            header = capture(READELF, "-h", path).splitlines()
            if not any(line.split() == ["Machine:", "AArch64"] for line in header):
                raise ValueError(f"expected an AArch64 ELF: {path}")
        rel = f"rec-wifi/{name}"
        actual = sha(path)
        print(f"{actual}  {rel}", flush=True)
        records[rel] = actual
        if actual != expected[rel]:
            mismatches.append(f"{rel}: expected {expected[rel]}, built {actual}")
    if mismatches:
        raise ValueError("component SHA-256 mismatch\n" + "\n".join(mismatches))
    return records


def build(inputs, output):
    if not output.parent.resolve().is_relative_to(ROOT / "out"):
        raise ValueError("choose a new output directory under out/")
    if output.exists() or output.is_symlink():
        raise ValueError(f"output already exists: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    nonshared = Path(capture(CC, "-print-file-name=libc_nonshared.a")).resolve(strict=True)
    with tempfile.TemporaryDirectory(prefix=".wifi-build-", dir=output.parent) as work:
        work = Path(work)
        station = work / "station"
        hashes = prepare_station(inputs, station, nonshared)
        result = work / "result"
        result.mkdir()
        components = result / "rec-wifi"
        components.mkdir()
        wpa = work / "wpa"
        run(sys.executable, "-IB", WIFI / "native/build.py", "wpa", station, wpa)
        for name in ("wpa_supplicant", "lease.sh", "link.sh"):
            shutil.copyfile(wpa / name, components / name)
        build_net_pick(station, work / "network-source", components)
        report = {
            "schema": 1,
            "architecture": "AArch64",
            "dsc_signer": SIGNER,
            "inputs": hashes,
            "tools": {
                "python": sys.version.split()[0],
                "gcc": capture(CC, "--version").splitlines()[0],
                "ld": capture("aarch64-linux-gnu-ld", "--version").splitlines()[0],
                "libc_nonshared.a": sha(nonshared),
            },
            "files": verify(components),
        }
        (result / "receipt.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
        result.rename(output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    os.environ["LC_ALL"] = "C"
    for name in ("MAKEFLAGS", "MFLAGS", "MAKEOVERRIDES", "GNUMAKEFLAGS"):
        os.environ.pop(name, None)
    try:
        build(args.inputs.resolve(strict=True), args.output.absolute())
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{parser.prog}: {error}\n")


if __name__ == "__main__":
    main()
