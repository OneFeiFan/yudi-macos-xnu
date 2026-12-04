// SPDX-License-Identifier: GPL-3.0
// mac-anland-bridge.c - push the xnulinux guest framebuffer into Anland
// usage: ANLAND_SOCKET=... ./mac-anland-bridge <sock> <fb.raw> <srcw> <srch> <input-in>
#include "anland_device.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <fcntl.h>
#include <unistd.h>
#include <sys/mman.h>
#include <time.h>

static int in_fd = -1;
static double wheel_accum;   /* fractional wheel notches from pixel scroll */

static void emit_rec(uint16_t type, uint16_t code, int32_t val) {
    unsigned char rec[8];
    memcpy(rec, &type, 2);
    memcpy(rec + 2, &code, 2);
    memcpy(rec + 4, &val, 4);
    if (in_fd >= 0 && write(in_fd, rec, 8) != 8) { /* ignore */ }
}
static void syn(void) { emit_rec(0, 0, 0); } /* EV_SYN SYN_REPORT */

/* ASCII -> Linux keycode (xnu-input.py tables) */
static int ascii_key(int c, int *shift) {
    *shift = 0;
    if (c >= 'a' && c <= 'z') {
        static const char rows[] = "qwertyuiopasdfghjklzxcvbnm";
        static const int codes[] = { 16,17,18,19,20,21,22,23,24,25, 30,31,32,33,34,35,36,37,38, 44,45,46,47,48,49 };
        for (int i = 0; rows[i]; i++) if (rows[i] == c) return codes[i];
        return -1;
    }
    if (c >= 'A' && c <= 'Z') { *shift = 1; return ascii_key(c - 'A' + 'a', shift); }
    if (c >= '1' && c <= '9') return c - '1' + 2;
    if (c == '0') return 11;
    const char *plain = "-=[];'`\\,./ ";
    const int  pcodes[] = { 12,13,26,27,39,40,41,43,51,52,53,57 };
    for (int i = 0; plain[i]; i++) if (plain[i] == c) return pcodes[i];
    const char *shifted = "!@#$%^&*()_+{}:\"~|<>?";
    const char *bases   = "1234567890-=[];'`\\,./";
    for (int i = 0; shifted[i]; i++) if (shifted[i] == c) { *shift = 1; return ascii_key(bases[i], shift); }
    return -1;
}

static void type_text(const char *s, int len) {
    for (int i = 0; i < len; i++) {
        int shift = 0;
        int code = ascii_key((unsigned char)s[i], &shift);
        if (code < 0) continue;
        if (shift) emit_rec(1, 42, 1);   /* EV_KEY LEFTSHIFT */
        emit_rec(1, (uint16_t)code, 1);
        emit_rec(1, (uint16_t)code, 0);
        if (shift) emit_rec(1, 42, 0);
        syn();
    }
}

static double now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000.0 + ts.tv_nsec / 1e6;
}

/* All consumer-session state in one place: the app can disconnect at any time
 * (home / task switch) and comes back with a fresh dmabuf set, so the producer
 * must drop the old fds and redo the pickup instead of drawing into stale
 * buffers. */
typedef struct {
    anland_device *dev;
    anland_device_fb_t fbs[ANLAND_DEVICE_MAX_BUFS];
    uint8_t *maps[ANLAND_DEVICE_MAX_BUFS];
    int n;
    int dstw, dsth;
    int dw, dh, ox, oy;
    int srcw, srch;
    uint32_t *xmap;
} bridge;

static void bridge_detach(bridge *b)
{
    for (int i = 0; i < b->n; i++) {
        if (b->maps[i])
            munmap(b->maps[i], (size_t)b->fbs[i].stride * b->fbs[i].height);
        b->maps[i] = NULL;
        if (b->fbs[i].fd >= 0)
            close(b->fbs[i].fd);
        b->fbs[i].fd = -1;
    }
    b->n = 0;
    free(b->xmap);
    b->xmap = NULL;
}

static int bridge_attach(bridge *b)
{
    b->n = 0;
    b->xmap = NULL;

    anland_device_output_t out;
    memset(&out, 0, sizeof(out));
    if (anland_device_get_outputs(b->dev, &out, 1) <= 0)
        return -1;
    b->dstw = (int)out.width;
    b->dsth = (int)out.height;

    int n = anland_device_fb_count(b->dev);
    if (n <= 0)
        return -1;
    if (n > ANLAND_DEVICE_MAX_BUFS)
        n = ANLAND_DEVICE_MAX_BUFS;
    for (int i = 0; i < n; i++) {
        memset(&b->fbs[i], 0, sizeof(b->fbs[i]));
        b->fbs[i].fd = -1;
        if (anland_device_get_fb(b->dev, i, &b->fbs[i]) < 0) {
            bridge_detach(b);
            return -1;
        }
        b->n = i + 1;
        size_t sz = (size_t)b->fbs[i].stride * b->fbs[i].height;
        b->maps[i] = mmap(NULL, sz, PROT_READ | PROT_WRITE, MAP_SHARED,
                          b->fbs[i].fd, 0);
        printf("fb[%d]: %ux%u stride=%u fmt=%u map=%p\n", i, b->fbs[i].width,
               b->fbs[i].height, b->fbs[i].stride, b->fbs[i].format,
               (void *)b->maps[i]);
        if (b->maps[i] == MAP_FAILED) {
            b->maps[i] = NULL;
            bridge_detach(b);
            return -1;
        }
        memset(b->maps[i], 0, sz);
    }

    /* Fit the output: fractional scale, so a 1280x800 guest on a 2880x1800
       panel fills the screen (2.25x) instead of the old integer 2x + bars.
       If the aspects differ, letterbox at that fractional scale. */
    double sx = (double)b->dstw / b->srcw, sy = (double)b->dsth / b->srch;
    double scale = sx < sy ? sx : sy;
    b->dw = (int)(b->srcw * scale + 0.5);
    b->dh = (int)(b->srch * scale + 0.5);
    if (b->dw > b->dstw) b->dw = b->dstw;
    if (b->dh > b->dsth) b->dh = b->dsth;
    b->ox = (b->dstw - b->dw) / 2;
    b->oy = (b->dsth - b->dh) / 2;
    b->xmap = malloc(sizeof(uint32_t) * (size_t)b->dw);
    if (!b->xmap) {
        bridge_detach(b);
        return -1;
    }
    for (int x = 0; x < b->dw; x++)
        b->xmap[x] = (uint32_t)((uint64_t)x * b->srcw / b->dw) * 4;
    printf("scale=%.3f dst=%dx%d off=%d,%d src=%dx%d fbs=%d\n",
           scale, b->dstw, b->dsth, b->ox, b->oy, b->srcw, b->srch, b->n);
    return 0;
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    const char *sock = argc > 1 ? argv[1] : "/data/local/tmp/display_daemon.sock";
    const char *fbfile = argc > 2 ? argv[2] : "/mac/fb.raw";
    int srcw = argc > 3 ? atoi(argv[3]) : 1280;
    int srch = argc > 4 ? atoi(argv[4]) : 800;
    const char *infile = argc > 5 ? argv[5] : "/mac/input-in";
    int swap_rb = getenv("SWAP_RB") ? atoi(getenv("SWAP_RB")) : 0;

    in_fd = open(infile, O_WRONLY | O_APPEND | O_CLOEXEC);
    if (in_fd < 0) printf("warning: cannot open %s\n", infile);

    anland_device *dev = anland_device_open(sock);
    if (!dev) { printf("FAIL anland_device_open(%s)\n", sock); return 1; }

    anland_device_output_t out;
    memset(&out, 0, sizeof(out));
    for (int i = 0; i < 300; i++) {
        if (anland_device_connect(dev) == 0) {
            int nf = anland_device_fb_count(dev);
            if (nf > 0 && anland_device_get_outputs(dev, &out, 1) > 0 && out.connected) break;
        }
        usleep(100000);
    }
    printf("connected: outputs=%d fb=%d %ux%u fmt=%u\n", out.connected,
           anland_device_fb_count(dev), out.width, out.height, out.format);
    if (anland_device_fb_count(dev) <= 0) { printf("FAIL no consumer framebuffers\n"); return 1; }

    int sfd = open(fbfile, O_RDONLY | O_CLOEXEC);
    if (sfd < 0) { printf("FAIL open %s\n", fbfile); return 1; }
    size_t ssz = (size_t)srcw * srch * 4;
    const uint8_t *src = mmap(NULL, ssz, PROT_READ, MAP_SHARED, sfd, 0);
    if (src == MAP_FAILED) { printf("FAIL mmap %s\n", fbfile); return 1; }

    bridge b;
    memset(&b, 0, sizeof(b));
    b.dev = dev;
    b.srcw = srcw;
    b.srch = srch;
    if (bridge_attach(&b) != 0) { printf("FAIL attach framebuffers\n"); return 1; }

    double t_render = now_ms();
    unsigned long frames = 0;
    double last_try = 0;
    for (;;) {
        /* The consumer (app) may stop at any time; the daemon then drops the
         * producer session to fallback, where trigger_refresh() still reports
         * success. Poll for the hangup and redo the pickup when the app is
         * back, otherwise frames keep going into the old (dead) dmabufs and
         * the SurfaceView stays black after a task switch. */
        if (!anland_device_is_connected(dev) ||
            anland_device_poll_buffer_ready(dev, 0) < 0) {
            double nowt = now_ms();
            if (nowt - last_try >= 200.0) {
                last_try = nowt;
                anland_device_connect_result_t cr = anland_device_connect_result(dev);
                if (cr == ANLAND_DEVICE_CONNECT_READY) {
                    bridge_detach(&b);
                    if (bridge_attach(&b) != 0) {
                        printf("FAIL reattach framebuffers\n");
                    }
                } else if (cr == ANLAND_DEVICE_CONNECT_DAEMON_LOST) {
                    printf("daemon lost; reopening connection\n");
                    anland_device_reopen(dev, sock);
                }
            }
            usleep(8000);
            continue;
        }
        int idx = anland_device_current_fb(dev);
        if (idx < 0 || idx >= b.n) idx = 0;
        uint8_t *dst = b.maps[idx];
        if (!dst) { usleep(5000); continue; }
        int stride = (int)b.fbs[idx].stride;
        for (int y = 0; y < b.dh; y++) {
            const uint8_t *srow = src + (size_t)((uint64_t)y * b.srch / b.dh) * b.srcw * 4;
            uint8_t *drow = dst + (size_t)(b.oy + y) * stride + (size_t)b.ox * 4;
            for (int x = 0; x < b.dw; x++) {
                const uint8_t *p = srow + b.xmap[x];
                if (swap_rb) { drow[x * 4 + 0] = p[2]; drow[x * 4 + 1] = p[1]; drow[x * 4 + 2] = p[0]; drow[x * 4 + 3] = p[3]; }
                else { drow[x * 4 + 0] = p[0]; drow[x * 4 + 1] = p[1]; drow[x * 4 + 2] = p[2]; drow[x * 4 + 3] = p[3]; }
            }
        }
        anland_device_commit(dev, idx);
        anland_device_pageflip(dev, -1, NULL, NULL);
        frames++;

        anland_device_input_t ev;
        while (anland_device_poll_input(dev, &ev, 0) == 1) {
            switch (ev.type) {
            case ANLAND_DEVICE_IN_PTR_MOTION: {
                /* XnuInput emulates an absolute tablet: REL_X/REL_Y is
                   ignored, but the consumer already reports the absolute
                   cursor position (MainActivity.movePointerBy), so drive
                   ABS_X/ABS_Y and let the guest place the pointer. */
                float mx = ev.pointer_motion.x, my = ev.pointer_motion.y;
                int ax = b.dstw > 1 ? (int)(mx * 32767.0f / (b.dstw - 1) + 0.5f) : 0;
                int ay = b.dsth > 1 ? (int)(my * 32767.0f / (b.dsth - 1) + 0.5f) : 0;
                if (ax < 0) ax = 0; else if (ax > 32767) ax = 32767;
                if (ay < 0) ay = 0; else if (ay > 32767) ay = 32767;
                emit_rec(3, 0, ax); /* EV_ABS ABS_X */
                emit_rec(3, 1, ay); /* EV_ABS ABS_Y */
                syn();
                break;
            }
            case ANLAND_DEVICE_IN_PTR_AXIS: {
                /* Only the vertical wheel exists on the tablet (REL_WHEEL).
                   The mouse path sends 10 units per notch; touchpad gesture
                   values are pixels, so accumulate fractions instead of
                   dropping small events. */
                if (ev.pointer_axis.axis == 0) {
                    wheel_accum += ev.pointer_axis.value / 10.0;
                    int wheel = (int)wheel_accum;
                    if (wheel) {
                        wheel_accum -= wheel;
                        emit_rec(2, 8, wheel); /* EV_REL REL_WHEEL */
                        syn();
                    }
                }
                break;
            }
            case ANLAND_DEVICE_IN_PTR_BUTTON: {
                uint16_t code = (uint16_t)ev.pointer_button.button;
                if (code == 1) code = 0x110; else if (code == 2) code = 0x112; else if (code == 3) code = 0x111;
                emit_rec(1, code, ev.pointer_button.pressed ? 1 : 0);
                syn();
                break;
            }
            case ANLAND_DEVICE_IN_TOUCH: {
                int ax = b.dstw > 1 ? (int)(ev.touch.x * 32767.0f / (b.dstw - 1)) : 0;
                int ay = b.dsth > 1 ? (int)(ev.touch.y * 32767.0f / (b.dsth - 1)) : 0;
                emit_rec(3, 0, ax); /* EV_ABS ABS_X */
                emit_rec(3, 1, ay); /* EV_ABS ABS_Y */
                if (ev.touch.action == ANLAND_DEVICE_ACTION_DOWN) {
                    emit_rec(1, 0x14a, 1); /* BTN_TOUCH */
                    emit_rec(1, 0x110, 1); /* BTN_LEFT: XnuInput's tablet has no touchscreen and ignores BTN_TOUCH */
                } else if (ev.touch.action == ANLAND_DEVICE_ACTION_UP) {
                    emit_rec(1, 0x14a, 0);
                    emit_rec(1, 0x110, 0);
                }
                syn();
                break;
            }
            case ANLAND_DEVICE_IN_KEY:
                emit_rec(1, (uint16_t)ev.key.keycode, ev.key.action == ANLAND_DEVICE_ACTION_DOWN ? 1 : 0);
                syn();
                break;
            case ANLAND_DEVICE_IN_TEXT_INPUT: {
                static char tbuf[1024];
                uint32_t sz = ev.text_input.size;
                if (sz > sizeof(tbuf) - 1) sz = sizeof(tbuf) - 1;
                if (sz > 0 && anland_device_read_input(dev, tbuf, sz, 200) == 1) {
                    tbuf[sz] = 0;
                    type_text(tbuf, (int)sz);
                }
                break;
            }
            case ANLAND_DEVICE_IN_CLIPBOARD: {
                static char cbuf[65536];
                uint32_t sz = ev.clipboard.size;
                if (sz > sizeof(cbuf)) sz = sizeof(cbuf);
                if (sz > 0) anland_device_read_input(dev, cbuf, sz, 200); /* drain */
                break;
            }
            default:
                break;
            }
        }

        if ((frames & 0x7f) == 0) {
            double dt = now_ms() - t_render;
            printf("frames=%lu fps=%.1f\n", frames, frames * 1000.0 / dt);
        }
        usleep(8000);
    }
}
