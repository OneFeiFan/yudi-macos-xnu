# SPDX-License-Identifier: MIT
"""A slow or faulty GPU delays a frame. It must not end the display program."""
from pathlib import Path
import subprocess as sp
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
DRM = Path('/usr/include/libdrm')

FILES = r'''
#include <assert.h>
#include <stddef.h>
#include <stdint.h>
typedef uint32_t u32;
typedef int32_t s32;
struct file { int refs; };
#define DEFINE_MUTEX(x) static int x
#define EXPORT_SYMBOL(x) _Static_assert(1, #x)
#define ARRAY_SIZE(a) (sizeof(a)/sizeof((a)[0]))
static void mutex_lock(int *m) { assert(!*m); *m = 1; }
static void mutex_unlock(int *m) { assert(*m); *m = 0; }
static struct file *get_file(struct file *f) { ++f->refs; return f; }
@CODE@
int main(void)
{
    struct file a = {0}, b = {0};
    assert(!yudi_gpu_panel_file(7));
    panel_files[7] = (struct yg_panel_file){7, &a};
    assert(yudi_gpu_panel_file(7) == &a && a.refs == 1);
    // 64 jobs later the same entry covers the older job, never a newer one.
    panel_files[7] = (struct yg_panel_file){71, &b};
    assert(yudi_gpu_panel_file(7) == &b && !yudi_gpu_panel_file(135) && !yudi_gpu_panel_file(0));
    // Across the wrap of the sequence number.
    panel_files[3] = (struct yg_panel_file){3, &a};
    assert(yudi_gpu_panel_file(UINT32_MAX - 60) == &a);
    panel_files[3] = (struct yg_panel_file){UINT32_MAX - 60, &a};
    assert(!yudi_gpu_panel_file(3));
}
'''


def compile_and_run(source, name, *flags):
    with tempfile.TemporaryDirectory() as d:
        sp.run(['gcc', '-std=gnu11', '-Wall', '-Wextra', '-Werror', '-Wno-unused-function', '-O1', '-g',
                '-fsanitize=address,undefined', '-fno-sanitize-recover=all', *flags, str(source), '-o', f'{d}/{name}', '-lm'], check=True)
        sp.run([f'{d}/{name}'], check=True, stdout=sp.DEVNULL, timeout=60, env={'ASAN_OPTIONS': 'detect_leaks=0'})


class Wait(unittest.TestCase):
    @unittest.skipUnless(DRM.is_dir(), 'needs libdrm-dev')
    def test_display(self):
        include = (DRM, *(ROOT/d for d in ('tools/boot-native', 'source/xnulinux', 'tools/boot-menu/panel', 'tools/boot-menu/trackpad',
                                           'source/xnulinux/kexts/XnuDisplay')))
        compile_and_run(ROOT/'tests/panel_wait.c', 'wait', *(f'-I{d}' for d in include))

    def test_fence_table(self):
        text = (ROOT/'tools/gpu-native/host/yudi_gpu.c').read_text()
        code = text[text.index('static DEFINE_MUTEX(panel_files_lock);'):text.index('static int yg_panel_watch_job(')]
        with tempfile.TemporaryDirectory() as d:
            source = Path(d)/'files.c'
            source.write_text(FILES.replace('@CODE@', code.replace('static DEFINE_MUTEX', 'DEFINE_MUTEX')))
            compile_and_run(source, 'files')


if __name__ == '__main__':
    unittest.main()
