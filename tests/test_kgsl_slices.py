"""Compile the actual KGSL VA policy against a bounded virtual address allocator."""
from pathlib import Path
import subprocess
import tempfile
import unittest


class KgslSlices(unittest.TestCase):
    def test_capacity_and_reuse(self):
        driver = Path(__file__).resolve().parents[1] / "source/graphics/host/kgsl_renderer.c"
        src = driver.read_text()
        def section(first, after):
            start = src.index(first)
            return src[start:src.index(after, start)]

        program = r"""
#include <assert.h>
#include <errno.h>
#include <inttypes.h>
#include <stdbool.h>
#include <pthread.h>
#include <stddef.h>
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define drm_dbg(...) ((void)0)
#define drm_err(...) ((void)0)
#define drm_log(...) ((void)0)
#define kgsl_diag_log(...) ((void)0)
#define kgsl_diag_enabled() 0
#define KGSL_MEMFLAGS_VBO (1ull<<34)
#define IOCTL_KGSL_GPUOBJ_ALLOC 1
#define IOCTL_KGSL_GPUOBJ_INFO 2
struct kgsl_gpuobj_alloc { uint64_t size, flags; unsigned id; };
struct kgsl_gpuobj_info { unsigned id; uint64_t gpuaddr; };
struct kgsl_context { int va_slice_idx; };
static uint32_t g_gpu_id;
static uint64_t g_va_size, limit, used, live[16];
static int kgsl_ioctl(int fd, int op, void *ptr) {
    if (op == IOCTL_KGSL_GPUOBJ_INFO) return 0;
    assert(op == IOCTL_KGSL_GPUOBJ_ALLOC);
    struct kgsl_gpuobj_alloc *r = ptr;
    assert(r->flags == KGSL_MEMFLAGS_VBO);
    if (r->size > limit-used) return -1;
    unsigned id=1;
    while (live[id]) ++id;
    live[id]=r->size;
    used+=r->size;
    r->id=id;
    return 0;
}
static int kgsl_free_gpuobj(int fd, unsigned id) {
    assert(id && live[id]);
    used-=live[id];
    live[id]=0;
    return 0;
}
"""
        program += section("static const uint64_t vbo_size_ladder", "/* Filled at probe")
        program += section("#define KGSL_VA_MAX_SLICES", "static const char dma_heap_path")
        program += section("static int\nkgsl_va_slice_claim(", "static int\nkgsl_getprop(")
        program += section("static int\nkgsl_alloc_vbo(", "struct virgl_context *\nkgsl_renderer_create(")
        program += "static int geometry(void) {\n" + section("/* Derive slice geometry", "\n   return 0;") + "return 0;\n}\n"
        program += r"""
static void check(unsigned gpu, unsigned capacity, unsigned expected) {
    g_gpu_id=gpu;
    limit=(uint64_t)capacity<<30;
    uint32_t id;
    uint64_t base;
    assert(!kgsl_alloc_vbo(1,&id,&base,&g_va_size));
    assert(g_va_size==used && !geometry());
    assert(g_va_nslices==expected);
    assert(g_va_slice_size>=2ull<<30);
    assert(g_va_slice_size*expected<=used);
    if (gpu==725 && expected>32) assert(limit-used>=16ull<<30);
    for (unsigned i=0;i<expected;++i) assert(kgsl_va_slice_claim()==(int)i);
    assert(kgsl_va_slice_claim()==-1);
    struct kgsl_context c={.va_slice_idx=(int)expected-1};
    kgsl_va_slice_release(&c);
    assert(kgsl_va_slice_claim()==(int)expected-1);
    kgsl_va_slice_release(&c);
    assert(kgsl_va_slice_claim()==-1);
    for (unsigned i=0;i<expected;++i) {
        c.va_slice_idx=(int)i;
        kgsl_va_slice_release(&c);
    }
    assert(!g_va_slices_used);
    assert(!kgsl_free_gpuobj(1,id) && !used);
}
int main(void) {
    check(725,128,48);
    check(725,112,48);
    check(725,111,40);
    check(725,96,40);
    check(725,95,32);
    check(725,64,32);
    check(725,16,8);
    check(830,128,64);
    check(830,96,32);
    return 0;
}
"""
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / "va-test"
            subprocess.run(["cc", "-std=c11", "-Wall", "-Werror", "-pthread",
                            "-x", "c", "-", "-o", str(exe)], input=program, text=True, check=True)
            subprocess.run([str(exe)], check=True)
