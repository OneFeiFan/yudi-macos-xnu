# SPDX-License-Identifier: MIT
"""Validate the patched TurnipMetal layout against pinned SurfacePixels.h.
Pass the patched dependency source directory as the only argument.
"""
from pathlib import Path
import os
import subprocess
import sys
import tempfile

root = Path(sys.argv[1]).resolve(strict=True)
texture = (root / "driver/Texture.mm").read_text()
start = texture.index("SurfacePixels pixelsOf(IOSurfaceRef surface, NSUInteger plane) {")
helper = texture[start:texture.index("\n}", start) + 2]
program = r"""
#include <cassert>
#include "SurfacePixels.h"
using NSUInteger = unsigned long;
struct TestSurface {
    SurfacePlane p;
    uint32_t format;
};
using IOSurfaceRef = TestSurface *;
uint32_t IOSurfaceGetPixelFormat(IOSurfaceRef s) { return s->format; }
uint32_t IOSurfaceGetPlaneCount(IOSurfaceRef s) { return s->p.planes; }
uint64_t IOSurfaceGetAllocSize(IOSurfaceRef s) { return s->p.surfaceBytes; }
uint64_t IOSurfaceGetOffsetOfPlane(IOSurfaceRef s, NSUInteger) { return s->p.offset; }
uint64_t IOSurfaceGetWidthOfPlane(IOSurfaceRef s, NSUInteger) { return s->p.width; }
uint64_t IOSurfaceGetHeightOfPlane(IOSurfaceRef s, NSUInteger) { return s->p.height; }
uint64_t IOSurfaceGetBytesPerRowOfPlane(IOSurfaceRef s, NSUInteger) { return s->p.bytesPerRow; }
uint32_t IOSurfaceGetBytesPerElementOfPlane(IOSurfaceRef s, NSUInteger) { return s->p.bytesPerElement; }
uint32_t IOSurfaceGetElementWidthOfPlane(IOSurfaceRef s, NSUInteger) { return s->p.elementPixels; }
uint32_t IOSurfaceGetElementHeightOfPlane(IOSurfaceRef, NSUInteger) { return 1; }
uint32_t IOSurfaceGetCompressionTypeOfPlane(IOSurfaceRef s, NSUInteger) { return s->p.compressionType; }
""" + helper + r"""
static void unchanged(TestSurface s) {
    const auto expected = surfacePixels(s.p);
    const auto actual = pixelsOf(&s, 0);
    assert(actual.offset == expected.offset && actual.bytesPerRow == expected.bytesPerRow);
    assert(actual.bytesPerPixel == expected.bytesPerPixel && actual.flagsBytes == expected.flagsBytes);
    assert(actual.flagsBytesPerRow == expected.flagsBytesPerRow);
}
int main() {
    // The recorded plane geometry with sufficient room for either layout.
    TestSurface s{{0,1280,800,5120,4,1,SurfaceCompressionAgx,1,4194304},0x26424741};
    const auto original = surfacePixels(s.p);
    assert(original.flagsBytesPerRow == 128 && original.flagsBytes == 28672);
    assert(original.offset == 28672 && original.bytesPerRow == 5120);
    for (uint64_t offset : {0ull, 8192ull}) {
        s.p.offset = offset;
        const auto actual = pixelsOf(&s, 0);
        assert(!actual.flagsBytesPerRow && !actual.flagsBytes && actual.offset == offset);
        assert(actual.bytesPerPixel == 4 && actual.bytesPerRow == 5120);
    }
    s.format = 0x26773372; // &w3r
    unchanged(s);
    s.format = 0x26424741;
    s.p.planes = 2;
    unchanged(s);
    s.p.planes = 1;
    s.p.bytesPerElement = 8;
    unchanged(s);
    s.p.bytesPerElement = 4;
    s.p.compressionType = 0;
    unchanged(s);
}
"""
with tempfile.TemporaryDirectory() as d:
    subprocess.run([os.environ.get("CXX", "c++"), "-std=c++20", "-Werror",
                    "-Wno-multichar", "-include", "initializer_list", "-I", root,
                    "-x", "c++", "-", "-o", "layout"], input=program, text=True,
                   cwd=d, check=True)
    subprocess.run(["./layout"], cwd=d, check=True)
print("A730_LAYOUT_OK")
