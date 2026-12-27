// SPDX-License-Identifier: GPL-2.0-or-later
// Exercise the real copy loop against a test file. No live process or driver.
#define main reader_main
#include "../tools/gpu-b13/helpers/read-display-dmabuf.c"
#undef main
#include <assert.h>
#include <stdarg.h>

static int calls, reject;

int __wrap_ioctl(int fd, unsigned long op, ...) {
    assert(fd >= 0 && op == DMA_BUF_IOCTL_SYNC);
    va_list ap;
    va_start(ap, op);
    struct dma_buf_sync *s = va_arg(ap, struct dma_buf_sync *);
    va_end(ap);
    ++calls;
    assert(calls <= 2);
    assert(s->flags == (DMA_BUF_SYNC_READ | (calls == 1 ? DMA_BUF_SYNC_START : DMA_BUF_SYNC_END)));
    if (calls == reject) { errno = EIO; return -1; }
    return 0;
}

static int metadata(char *s, size_t size) {
    FILE *f = fmemopen(s, strlen(s), "r");
    assert(f);
    int result = matches(f, size);
    fclose(f);
    return result;
}

int main(int argc, char **argv) {
    assert(argc == 2);
    assert(number("0") == 0 && number("-2") < 0 && number("3F") < 0);
    assert(number("2147483648") < 0);
    char direct[] = "display-bridge\0/data/local/tmp/display_daemon.sock\0fallback\0" "1280\0" "800\0input";
    char loader[] = "/kit/lib/ld-linux-aarch64.so.1\0--library-path\0/kit/lib\0"
        "/kit/bin/display-bridge\0/data/local/tmp/display_daemon.sock\0fallback\0" "1920\0" "1080\0input";
#ifdef YUDI_RECOVERY_SCANOUT
    char panel[] = "/system/bin/yudi-native-display\0/tmp/yudi-recovery-live/display.sock";
    assert(frame_bytes(panel, sizeof panel) == 21430272);
    assert(!frame_bytes(panel, sizeof panel - 1));
    panel[sizeof panel - 2] = 'X';
    assert(!frame_bytes(panel, sizeof panel));
    assert(!frame_bytes(direct, sizeof direct));
    assert(!frame_bytes(loader, sizeof loader));
    assert(metadata("size:\t21430272\nexp_name:\tsystem\n", 21430272));
    assert(!metadata("size:\t20736000\nexp_name:\tsystem\n", 21430272));
    assert(!metadata("size:\t21430272\nexp_name:\tyudi-dma16\n", 21430272));
#else
    assert(frame_bytes(direct, sizeof direct) == 4096000);
    assert(frame_bytes(loader, sizeof loader) == 1920 * 1080 * 4);
    assert(!frame_bytes(direct, sizeof direct - 1));
    char *width = direct + sizeof direct - sizeof("1280\0" "800\0input");
    memcpy(width, "9999", 4);
    memcpy(width + 5, "999", 3);
    assert(frame_bytes(direct, sizeof direct) == 9999 * 999 * 4);
    direct[0] = 'X';
    assert(!frame_bytes(direct, sizeof direct));
    char large[] = "display-bridge\0/data/local/tmp/display_daemon.sock\0x\0" "2147483647\0" "2147483647\0x";
    assert(!frame_bytes(large, sizeof large));
    assert(metadata("size:\t4096000\ncount:\t2\nexp_name:\tyudi-dma16\n", 4096000));
    assert(!metadata("size:\t4096000\nexp_name:\tnot-yudi-dma16\n", 4096000));
    assert(!metadata("size:\t128\nexp_name:\tyudi-dma16\n", 4096000));
    assert(!metadata("size:\t4096000\nexp_name:\tyudi-dma16\nsize:\t4096000\n", 4096000));

    assert(!metadata("size:\t4096000\nexp_name:\tsystem\n", 4096000));
#endif

    FILE *f = tmpfile();
    assert(f);
    unsigned char b[65536];
    for (size_t j = 0; j < sizeof b; ++j) b[j] = (unsigned char)j;
    assert(fwrite(b, 1, sizeof b, f) == sizeof b && !fflush(f));
    reject = number(argv[1]);
    assert((snapshot(fileno(f), sizeof b) == 0) == (reject == 0));
    assert(calls == (reject == 1 ? 1 : 2));
    fclose(f);
    return 0;
}
