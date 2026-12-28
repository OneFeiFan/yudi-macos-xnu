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


LABELS = {"yudi_" + s for s in (
    "native rescue swipe blocked failed probe desktop unlock unavailable status readonly "
    "restore restore_missing restore_from restore_to restore_note restore_disk restore_check "
    "restore_swipe result restore_ok restore_failed history_space history_battery "
    "history_blocked history_none history_bad history_changed history_returned history_wait "
    "history_open history_frame history_failed history_kit history_preflight history_disk "
    "history_hardware history_display history_launch history_halt history_incomplete "
    "history_interrupted history_unexpected history_cleanup history_note").split()}


GUIDE = tuple("yudi_first_" + key for key in ("login", "lift", "press", "choose", "fallback", "exit"))


def check_first_use(menu, guided):
    pages = menu.findall(".//page[@name='yudi_native']")
    if len(pages) != 1:
        raise ValueError("Expected one independent start page")
    page = pages[0]
    hints = ["{@" + key + "}" for key in GUIDE] if guided else []
    expected = ["{@yudi_native}", "{@yudi_rescue}", *hints, "{@yudi_swipe}"]
    if [t.text for t in page.findall("text/text")] != expected:
        raise ValueError("Wrong independent start instructions")
    if guided:
        rows = ["3_1", "3_2", "3_3", "4_1", "4_2", "5_1"]
        for node, row in zip(page.findall("text")[2:-1], rows):
            if (node.attrib != {"style": "caption"} or
                    [t.tag for t in node] != ["placement", "text"] or
                    node[0].attrib != {"x": "%col1_x%", "y": "%row" + row + "_y%"}):
                raise ValueError("Unexpected first-use layout")
    if ([(a.get("function"), a.text) for a in page.findall(".//action[@function]")] !=
            [("yudiHost", "start"), ("page", "main"), ("page", "main")] or
            [k.get("key") for k in page.findall("action/touch")] != ["home", "back"] or
            len(page.findall("slider/action[@function='yudiHost']")) != 1):
        raise ValueError("Unexpected launch or cancel action")


def check_translations(text, guided=False):
    # Upstream languages can contain unrelated unescaped markup.
    rows = [line for line in text.splitlines() if '<string name="yudi_' in line]
    entries = ET.fromstring("<strings>" + "".join(rows) + "</strings>")
    expected = LABELS.union(GUIDE) if guided else LABELS
    if (len(entries) != len(expected) or {e.get("name") for e in entries} != expected or
            not all(e.text and e.text.strip() for e in entries)):
        raise ValueError("Invalid translations")
    probe = entries.find("string[@name='yudi_probe']").text
    if "Android" not in probe or not ("重启" in probe or "reboot" in probe.lower()):
        raise ValueError("Android probe must disclose the reboot")


def check_status(menu):
    buttons = [item for item in menu.findall(".//page[@name='reboot']/listbox/listitem")
               if item.get("name") == "{@yudi_status}" or
               any(a.text == "yudi_status" for a in item.findall("action[@function='page']"))]
    pages = menu.findall(".//page[@name='yudi_status']")
    if (len(buttons) != 1 or buttons[0].get("name") != "{@yudi_status}" or len(pages) != 1 or
            [(a.get("function"), a.text) for a in buttons[0].iter("action")] != [
                ("overlay", None), ("page", "yudi_status")]):
        raise ValueError("Missing or unsafe history button")
    page = pages[0]
    if (page.find(".//slider") is not None or
            [(a.get("function"), a.text) for a in page.findall(".//action[@function]")] != [
                ("yudiStatus", "read"), ("page", "main"), ("page", "main")] or
            [k.get("key") for k in page.findall("action/touch")] != ["home", "back"] or
            [t.text for t in page.findall("text/text")] != [
                "{@yudi_status}", "%tw_yudi_summary%", "%tw_yudi_detail%", "%tw_yudi_code%",
                "{@yudi_history_note}", "{@yudi_readonly}"]):
        raise ValueError("Missing or unsafe read-only history page")


def check_restore(menu):
    def actions(e):
        return [(a.get("function"), a.text) for a in e.findall(".//action[@function]")]
    buttons = [item for item in menu.findall(".//page[@name='reboot']/listbox/listitem")
               if item.get("name") == "{@yudi_restore}" or ("page", "yudi_restore") in actions(item)]
    pages = menu.findall(".//page[@name='yudi_restore']")
    results = menu.findall(".//page[@name='yudi_result']")
    cancel = [("page", "main"), ("page", "main")]
    if (len(buttons) != 1 or buttons[0].get("name") != "{@yudi_restore}" or
            actions(buttons[0]) != [("overlay", None), ("page", "yudi_restore")] or
            len(pages) != 1 or len(results) != 1 or actions(results[0]) != cancel):
        raise ValueError("Missing or unsafe restore navigation")
    page = pages[0]
    slider = page.findall("./slider")
    if (len(slider) != 1 or slider[0].get("style") != "slider_action" or
            slider[0].find("condition[@var1='tw_yudi_can_restore'][@var2='1']") is None or
            actions(slider[0]) != [("yudiRestore", "apply")] or
            actions(page) != [("yudiRestore", "preview"), ("yudiRestore", "apply"), *cancel] or
            len(menu.findall(".//action[@function='yudiRestore']")) != 2 or
            any([k.get("key") for k in item.findall("action/touch")] != ["home", "back"]
                for item in (page, results[0])) or
            [t.text for t in page.findall("text/text")] != [
                "{@yudi_restore}", "{@yudi_restore_missing}", "{@yudi_restore_from} %tw_yudi_from%",
                "{@yudi_restore_to} %tw_yudi_to%", "{@yudi_restore_note}", "{@yudi_restore_disk}",
                "{@yudi_restore_check}", "{@yudi_restore_swipe}"]):
        raise ValueError("Unsafe restore confirmation")


def source_patch(guided=False):
    lines = (HERE / "yudi-once.hpp").read_bytes().splitlines(keepends=True)
    return ((HERE / "orangefox.patch").read_bytes() +
            b"--- /dev/null\n+++ b/gui/yudi-once.hpp\n" +
            f"@@ -0,0 +1,{len(lines)} @@\n".encode() +
            b"".join(b"+" + line for line in lines) +
            ((HERE / "first-use.patch").read_bytes() if guided else b""))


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
    guided = b"yudi_first_login" in patch
    check_first_use(pages, guided)
    check_status(pages)
    check_restore(pages)
    for name in FILES[2:4]:
        check_translations((dest / name).read_text(), guided)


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
