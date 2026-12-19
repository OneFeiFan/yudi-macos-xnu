#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Render a private B13 test controller for an already started installer session. No adb calls."""

import argparse
import base64
import hashlib
import json
from pathlib import Path
import re
import runpy
import shutil
import subprocess
import tarfile
import textwrap
import zlib
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
DIAGNOSTICS = HERE.parents[1] / "source/yudi-integration/diagnostics"
PROBES = (
    "arm-gpu-diagnostics",
    "capture-gpu-first-fault",
    "capture-gpu-first-frame",
    "collect-gpu-guest-incident",
    "forward-gpu-guest-log",
)


def checked(value, regex, label):
    if not isinstance(value, str) or not re.fullmatch(regex, value):
        raise ValueError("Invalid " + label)
    return value


def digest(path):
    with path.open("rb") as src:
        h = hashlib.sha256()
        for block in iter(lambda: src.read(1048576), b""):
            h.update(block)
    return h.hexdigest()


def binding(state, *, require_revision=False):
    record = json.loads((state / "session.json").read_bytes())
    launcher = checked(record["launcher"], "[0-9a-f]{64}", "launcher")
    key = "kit-" + launcher[:16]
    archive = state / "prepared" / ("full.tar.gz" if record.get("upgrade") else key + ".tar.gz")
    if digest(archive) != record["full_sha" if record.get("upgrade") else "archive"]:
        raise ValueError("Prepared archive changed")
    with tarfile.open(archive, "r:gz") as bundle:

        def read(name):
            item = bundle.getmember("./" + name)
            if not item.isfile() or item.size > 2**20:
                raise ValueError("Invalid " + name)
            return bundle.extractfile(item).read()

        start = read("start.sh")
        inventory = read("sha256.installed")
        if (
            hashlib.sha256(start).hexdigest() != launcher
            or hashlib.sha256(inventory).hexdigest().encode() not in start
        ):
            raise ValueError("Launcher manifest mismatch")
        files = {}
        for line in inventory.decode().splitlines():
            sha, name = line.split("  ", 1)
            if name in files:
                raise ValueError("Duplicate runtime input")
            files[name] = checked(sha, "[0-9a-f]{64}", "runtime digest")

        def verified(name):
            data = read(name)
            if hashlib.sha256(data).hexdigest() != files[name]:
                raise ValueError("Unbound file: " + name)
            return data.decode().strip()

        guest = json.loads(verified("guest/MANIFEST.json"))
        if verified("GRAPHICS") != "b13" or guest["graphics"] != "b13":
            raise ValueError("Expected the B13 runtime")
        disk = verified("WORK-DISK")
        expected = record["reuse"] if "reuse" in record else record["dir"] + "/work.img"
        if disk != expected or disk == "/data/local/tmp/xnu/mac2.img":
            raise ValueError("Unexpected work disk")
        revision = guest["graphics_source"]
        if require_revision:
            checked(revision, "[0-9a-f]{40}", "graphics source")
            if any(verified(f) != revision for f in ("SOURCE-REVISION", "INSTALLER-REVISION")):
                raise ValueError("Installation and helper sources must match")
        return {
            "REVISION": revision,
            "DISK": checked(
                disk, r"/data/local/tmp/(?:[A-Za-z0-9_-][\w.-]*/)+[A-Za-z0-9_-][\w.-]*\.(?:img|raw)", "disk"
            ),
            "SESSION": checked(record["tag"], r"zero-diag-installer-[a-f0-9]{16}", "session"),
            "CONSUMER": checked(record["app"], r"com\.anland\.consumer(?:\.yudisafefence)?", "consumer"),
            "SERIAL": checked(record["serial"], r"[a-zA-Z0-9_][a-zA-Z0-9_.:-]*", "serial"),
            "RELEASE": "/data/adb/yudi-macos/releases/" + key,
            "PLUGIN": checked(guest["guest_metal_sha256"], r"[0-9a-f]{64}", "plugin digest"),
            "HOST": files["bin/xm2v-hostcall"],
            "LIB": files["lib/libxnu_m2v.so"],
            "BRIDGE": files["bin/display-bridge"],
            "MODULE": files["modules/xnu.ko"],
        }


def workload(values, app=None):
    """Send repository fixtures through the existing line-oriented guest console."""
    runner = (HERE / "workload/runner.sh.in").read_text()
    runner = re.sub(r"@([A-Z]+)@", lambda m: values[m[1]], runner)
    subprocess.run(["sh", "-n"], input=runner, text=True, check=True)
    payloads = {
        "runner.sh": runner.encode(),
        "site.rb": (HERE / "workload/site.rb").read_bytes(),
        "browser.html": (HERE.parent / "guest-tests/safari/stress.html").read_bytes(),
        "sampler.rb": (DIAGNOSTICS / "sample-guest-cpu.rb").read_bytes(),
    }
    result = []
    if app:
        result.append(
            'mkdir -p "$v/YudiPlayback.app/Contents/MacOS" "$v/YudiPlayback.app/Contents/_CodeSignature"'
        )
        payloads.update(app)
    for name, data in payloads.items():
        code = 'data=Zlib::Inflate.inflate(STDIN.read.unpack1("m"));'
        code += 'abort "fixture checksum" unless Digest::SHA256.hexdigest(data)==ARGV[1];'
        code += 'File.open(ARGV[0],"wx",0644){|f| f.write(data)}'
        result.append(
            f"""/usr/bin/ruby -rzlib -rdigest -e '{code}' "$v/{name}" {hashlib.sha256(data).hexdigest()} <<'B13_FILE'"""
        )
        result.extend(textwrap.wrap(base64.b64encode(zlib.compress(data, 9)).decode(), 160))
        result.append("B13_FILE")
    if app:
        result.extend(
            [
                'chmod 0755 "$v/YudiPlayback.app/Contents/MacOS/yudi-video-playback"',
                '/usr/bin/codesign --verify --deep --strict "$v/YudiPlayback.app"'
                " || { echo YUDI_PREP_MISSING_player_signature; exit 1; }",
            ]
        )
    return "\n".join(result)


def render(values, dest, helpers=None):
    values = dict(values)
    reader = None
    if helpers:
        module = runpy.run_path(str(HERE / "helpers/package.py"))
        files = module["load"](helpers, values["REVISION"])
        manifest = module["inventory"](files, values["REVISION"])
        reader = files.pop(module["READER"])
        values["READER"] = "/data/local/tmp/yudi-combo-ring-" + values["TAG"] + "/diag/read-display-dmabuf"
        values["WORKLOAD"] = workload(values, files)
    else:
        values["WORKLOAD"] = workload(values) + '\nln -s "$p/YudiPlayback.app" "$v/YudiPlayback.app"'

    dest = dest.resolve()
    if dest.exists() or dest.is_relative_to(HERE):
        raise ValueError("Choose a new private output directory outside tools/gpu-b13")
    dest.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=dest.parent) as tmp:
        stage = Path(tmp) / "controller"
        templates = HERE / "combo"
        scripts = list(templates.rglob("*.sh"))
        if len(scripts) != 23:
            raise ValueError("Incomplete combo script set")
        for source in scripts:
            script = stage / source.relative_to(templates)
            script.parent.mkdir(parents=True, exist_ok=True)
            text = re.sub(r"@([A-Z]+)@", lambda m: values[m[1]], source.read_text())
            script.write_text(text)
        abc = stage / "abc"
        diag = abc / "diag"
        if reader:
            binary = diag / "read-display-dmabuf"
            binary.write_bytes(reader)
            binary.chmod(0o700)
            (diag / "helpers.json").write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n")
        for name in PROBES:
            shutil.copyfile(DIAGNOSTICS / (name + ".sh"), diag / (name + ".sh"))
        for p in stage.rglob("*.sh"):
            shell = "sh" if p.parent == diag or p.name == "sched.sh" else "bash"
            subprocess.run([shell, "-n", p], check=True)
        (diag / "manifest").write_text("".join(f"{digest(p)}  {p.name}\n" for p in sorted(diag.iterdir())))
        (abc / "diag.id").write_text(values["TAG"] + "\n")
        with tarfile.open(abc / "diag.tar.gz", "x:gz") as tar:
            for p in sorted(diag.iterdir()):
                tar.add(p, arcname=p.name)
        (abc / "diag.sha256").write_text(digest(abc / "diag.tar.gz") + "  diag.tar.gz\n")
        stage.chmod(0o700)
        stage.rename(dest)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", required=True, type=Path)
    parser.add_argument("--tag", required=True, help="Unique suffix for combo-ring-...")
    tools = parser.add_mutually_exclusive_group(required=True)
    tools.add_argument("--helpers", type=Path, help="Extracted matching yudi-b13-helpers artifact")
    tools.add_argument("--reader", help="Legacy device reader path, requires a preinstalled guest player")
    parser.add_argument(
        "--fixture", required=True, help="Guest fixture directory name under /private/var/tmp"
    )
    parser.add_argument("--login", required=True, help="macOS console user name")
    parser.add_argument("--uid", required=True, help="macOS console uid")
    parser.add_argument("--output", required=True, type=Path)
    a = parser.parse_args()
    values = binding(a.state, require_revision=bool(a.helpers))
    values.update(
        TAG=checked(a.tag, "[a-z0-9][a-z0-9_-]{0,31}", "tag"),
        LOGIN=checked(a.login, "[a-zA-Z_][a-zA-Z0-9_-]{0,30}", "login"),
        UID=checked(a.uid, "[1-9][0-9]{1,8}", "uid"),
    )
    if a.reader:
        values["READER"] = checked(
            a.reader, r"/data/(?:[a-zA-Z0-9_-][a-zA-Z0-9_.-]*/)*[a-zA-Z0-9_-][a-zA-Z0-9_.-]*", "reader"
        )
    values["FIXTURE"] = checked(a.fixture, "[a-zA-Z0-9][a-zA-Z0-9_-]{0,55}", "fixture")
    render(values, a.output, a.helpers)
    print(a.output / "full.sh", "combo-ring-" + a.tag, values["SESSION"])


if __name__ == "__main__":
    main()
