#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check the actual ARM64 executable. This cannot confirm GPU execution."""
import hashlib
import os
from pathlib import Path
import re
import subprocess
import sys


def verify(exe, server=False):
    def read(tool, *args):
        return subprocess.check_output(["aarch64-linux-gnu-" + tool, *args, exe],
                                       env={**os.environ, "LC_ALL": "C"}, text=True)

    if "AArch64" not in read("readelf", "-h"):
        raise ValueError("Expected an ARM64 ELF")
    deps = re.findall(r"Shared library: \[([^]]+)\]", read("readelf", "-d"))
    allowed = {"libz.so.1", "libzstd.so.1", "libstdc++.so.6", "libm.so.6",
               "libgcc_s.so.1", "libc.so.6", "ld-linux-aarch64.so.1", "libdrm.so.2",
               "libelf.so.1", "libexpat.so.1", "libpthread.so.0", "libdl.so.2"}
    if not deps or set(deps) - allowed:
        raise ValueError(f"Unexpected dynamic dependencies {deps}")
    if re.search(r"\bUND\s+(?:vk[A-Z]|vk_icd|xm2v_|yudi_host_render|.*metal2vulkan)",
                 read("readelf", "--dyn-syms", "-W")):
        raise ValueError("Loader or external graphics import")
    symbols = read("nm", "--defined-only", "-C")
    for name in ("tu_knl_kgsl_load(", "tu_queue_submit("):
        if name not in symbols:
            raise ValueError(f"Missing {name}")
    api = (("xr_render", "xm2v_render_pipeline_new", "xm2v_command_buffer_commit",
            "yudi_air_link", "yudi_host_buffer_dma16", "xm2v_library_new_with_data",
            "xm2v_blit_encoder_copy_texture_to_texture", "xm2v_blit_encoder_copy_buffer_to_texture",
            "xm2v_blit_encoder_copy_texture_to_buffer", "xm2v_render_encoder_set_scissor",
            "xm2v_render_encoder_set_viewport", "xm2v_sampler_new", "xm2v_sampler_release",
            "xm2v_render_encoder_set_fragment_texture", "xm2v_render_encoder_set_fragment_sampler")
           if server else ("yudi_run_triangles", "yudi_tu_prepare", "yudi_tu_release",
                           "yudi_tu_surface", "yudi_air_compile"))
    for name in (*api, "tu_GetMemoryFdPropertiesKHR(", "xr_maps_take_fd", "xr_maps_retired"):
        if name not in symbols:
            raise ValueError(f"Missing AIR or shared grant symbol {name}")
    if "metal2vulkan_runtime" in symbols or "metal2vulkan::runtime" in symbols:
        raise ValueError("Unexpected M2V runtime")
    # Inspect the direct TU calls in our own translation unit, not another
    # internal A7xx path that happens to coexist in the final executable.
    record = []
    active = False
    air = []
    in_air = False
    for line in read("objdump", "-dC").splitlines():
        if re.match(r"^[0-9a-f]+ <", line):
            active = ("yudi_run_triangles" in line or "(anonymous namespace)::Run::" in line
                      or "yudi_tu_" in line or (server and (
                          "direct_b13::Run::" in line or "xm2v_" in line)))
            in_air = active or "yudi_air_test" in line or "render_stream" in line or "worker(" in line
        if in_air and re.search(r"\bbl\s+", line):
            air.append(line)
        if active and re.search(r"\bbl\s+", line):
            record.append(line)
    bind = (("tu_CmdCopyBuffer2<(chip)7>", "tu_CmdCopyBufferToImage2<(chip)7>",
             "tu_CmdDrawIndexed<(chip)7>", "tu_CmdBindIndexBuffer2KHR<(chip)7>")
            if server else ("tu_CmdBindVertexBuffers2(",))
    for symbol in (*bind, "tu_CmdDraw<(chip)7>",
                   "tu_CmdCopyImageToBuffer2<(chip)7>", "tu_CmdPipelineBarrier2(",
                   "vk_common_QueueSubmit2"):
        if not any(symbol in line for line in record):
            raise ValueError(f"Missing direct branch to {symbol}")
    print("AArch64: A7XX draw, copy, barrier and QueueSubmit2 direct branches, Turnip KGSL linked")
    if server:
        print("B13 server: blits, fragment texture and sampler, direct A7XX buffer and image upload")
    calls = (("yudi_air_link",) if server else
             ("yudi_air_compile", "yudi_tu_prepare", "yudi_tu_surface", "yudi_tu_release"))
    for name in (*calls, "tu_GetMemoryFdPropertiesKHR("):
        if not any(name in line for line in air):
            raise ValueError(f"Missing branch to {name}")
    print("AIR compiler, external buffer import and grant lifecycle linked, no external renderer")
    print("DT_NEEDED", *deps)
    print("sha256", hashlib.sha256(exe.read_bytes()).hexdigest())


if __name__ == "__main__":
    verify(Path(sys.argv[1]), sys.argv[2:] == ["--server"])
