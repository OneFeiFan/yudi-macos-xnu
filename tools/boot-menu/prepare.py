#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build only the opt-in yudi pair, with no writes to the recovery checkout."""
import argparse
import hashlib
import os
from pathlib import Path
import runpy
import subprocess
import tempfile
from xml.etree import ElementTree as ET
import zipfile

HERE = Path(__file__).resolve().parent
FOX = "0f7831d3240f4c3925a0b5fd7d2c907ddf8704c2"
PATCH = "yudi-orangefox-once.patch"
MODULE = "yudi-macos-fox-experimental.zip"
FILES = ("gui/action.cpp", "gui/theme/portrait_hdpi/pages/reboot.xml",
         "gui/theme/common/languages/en.xml", "gui/theme/extra-languages/languages/zh_CN.xml",
         "gui/gui.cpp", "gui/objects.hpp", "startupArgs.cpp", "twrp.cpp",
         "minuitwrp/events.cpp", "minuitwrp/graphics.cpp", "minuitwrp/graphics_drm.cpp")


def source_patch():
    lines = (HERE / "yudi-once.hpp").read_bytes().splitlines(keepends=True)
    return ((HERE / "orangefox.patch").read_bytes() +
            b"--- /dev/null\n+++ b/gui/yudi-once.hpp\n" +
            f"@@ -0,0 +1,{len(lines)} @@\n".encode() +
            b"".join(b"+" + line for line in lines))


def replay(fox, dest, patch):
    for name in FILES:
        path = dest / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(subprocess.check_output(["git", "-C", fox, "show", f"{FOX}:{name}"]))
    # Do not apply in a parent checkout even when dest is under out/.
    env = dict(os.environ, GIT_CEILING_DIRECTORIES=str(dest.resolve().parent))
    subprocess.run(["git", "apply", "--no-index", "--whitespace=error", "-"],
                   env=env, cwd=dest, input=patch, check=True)
    if (dest / "gui/yudi-once.hpp").read_bytes() != (HERE / "yudi-once.hpp").read_bytes():
        raise ValueError("Wrong staged header")
    pages = ET.parse(dest / FILES[1])
    for mode in ("desktop", "probe", "native"):
        name = "yudi_" + mode
        buttons = [item.findall("action") for item in pages.findall(".//page[@name='reboot']/listbox/listitem")
                   if any(a.text == name for a in item.findall("action[@function='page']"))]
        if len(buttons) != 1 or [(a.get("function"), a.text) for a in buttons[0]] != [
                ("overlay", None), ("page", name)]:
            raise ValueError(f"Expected one menu entry clearing the overlay before {name}")
        actions = pages.findall(f".//page[@name='{name}']/slider/action")
        route = ("yudiHost", "start") if mode == "native" else ("reboot", "yudi-" + mode)
        if len(actions) != 1 or (actions[0].get("function"), actions[0].text) != route:
            raise ValueError("Missing or ambiguous confirmation")
    for name in FILES[2:4]:
        # Upstream language packs can contain unescaped markup in unrelated entries.
        keys = [line for line in (dest / name).read_text().splitlines() if '<string name="yudi_' in line]
        entries = ET.fromstring("<strings>" + "".join(keys) + "</strings>")
        if len(entries) != 9 or {e.get("name") for e in entries} != {
                "yudi_desktop", "yudi_probe", "yudi_unlock", "yudi_unavailable",
                "yudi_native", "yudi_rescue", "yudi_swipe", "yudi_blocked", "yudi_failed"}:
            raise ValueError("Invalid translations")


def module(base, out):
    runpy.run_path(str(HERE.parent / "build.py"))["build_module"](base)
    with zipfile.ZipFile(base) as src, zipfile.ZipFile(out, "x") as dst:
        for item in src.infolist():
            data = src.read(item)
            if item.filename == "module.prop":
                data = b"".join(
                    b"name=Yudi macOS Launcher (OrangeFox experiment)\n" if line.startswith(b"name=")
                    else b"description=Manual launch or a single OrangeFox request after Android unlock.\n"
                    if line.startswith(b"description=") else line for line in data.splitlines(keepends=True))
            dst.writestr(item, data)
        for name in ("service.sh", "host.sh", "frames.sh"):
            script = HERE / name
            subprocess.run(["sh", "-n", script], check=True)
            item = zipfile.ZipInfo(name)
            item.create_system = 3
            item.external_attr = 0o100755 << 16
            dst.writestr(item, script.read_bytes(), compress_type=zipfile.ZIP_DEFLATED)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--fox", type=Path, required=True, help=f"Recovery git repo containing {FOX}")
    ap.add_argument("--output", type=Path, required=True)
    args = ap.parse_args()
    out = args.output.absolute()
    if out.exists() or out.is_symlink():
        ap.error("Provide a new output directory")
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        stage = Path(tmp) / "pair"
        stage.mkdir()
        patch = source_patch()
        replay(args.fox, Path(tmp) / "recovery", patch)
        (stage / PATCH).write_bytes(patch)
        module(Path(tmp) / "manual.zip", stage / MODULE)
        (stage / "SHA256SUMS").write_text("".join(
            f"{hashlib.sha256((stage / file).read_bytes()).hexdigest()}  {file}\n"
            for file in (PATCH, MODULE)))
        stage.rename(out)
    print("Recovery source patch and opt-in module only", FOX, out)


if __name__ == "__main__":
    main()
