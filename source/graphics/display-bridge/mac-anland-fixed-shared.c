// SPDX-License-Identifier: GPL-3.0
// Usage: display-bridge <sock> <reserved> <srcw> <srch> <input-in>
// argv[2] is reserved for compatibility with existing launchers.
#include "display_gpu.h"
#include "display_viewport.h"
#include "bridge-input.h"
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
#include "bridge-pen.h"
#include "bridge-keyboard.h"
static struct bridge_keyboard keyboard;
#endif
#include "bridge-idle.h"
#include <linux/dma-heap.h>
#include <sys/ioctl.h>
#include "shared_scanout.h"
#include "yudi_dma16_ioctl.h"
#include <linux/sync_file.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stdint.h>
#include <fcntl.h>
#include <errno.h>
#include <stdbool.h>
#include <unistd.h>
#include <sys/eventfd.h>
#include <time.h>

static int in_fd = -1;
static double wheel_accum;   /* fractional wheel notches from pixel scroll */
static double last_activity_ms;

static double now_ms(void);

static void emit_rec(uint16_t type, uint16_t code, int32_t val) {
    unsigned char rec[8];
    memcpy(rec, &type, 2);
    memcpy(rec + 2, &code, 2);
    memcpy(rec + 4, &val, 4);
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
    (void)bridge_keyboard_append(&keyboard,in_fd,rec,sizeof rec);
#else
    if (in_fd >= 0 && write(in_fd, rec, 8) != 8) { /* ignore */ }
#endif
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
    last_activity_ms = now_ms();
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

static bool wait_for_bridge_work(anland_device *dev, bool has_target,
                                 bool stable, double now, double last_commit)
{
    if (!has_target || stable) {
        const int input = anland_device_data_fd(dev);
        /* The eventfd for a held target stays readable. Exclude it until
         * the next target is needed. The main loop owns both channels. */
        const int target = has_target ? -1 : anland_device_buffer_ready_fd(dev);
        if (input >= 0 && (has_target || target >= 0)) {
            const int timeout = has_target ? bridge_probe_timeout(now, last_activity_ms, last_commit)
                                           : BRIDGE_WAIT_MS;
            const int ready = bridge_poll_work(input, target, timeout);
            if (ready >= 0)
                return ready > 0;
        }
    }
    if (has_target) {
        usleep(BRIDGE_WAIT_MS * 1000);
    } else {
        anland_device_poll_buffer_ready(dev, BRIDGE_WAIT_MS);
    }
    return false;
}

static double now_ms(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC, &ts);
    return ts.tv_sec * 1000.0 + ts.tv_nsec / 1e6;
}
/* Record completion of successful pageflip requests against the device's boot clock. */
static unsigned long long scanout_boottime_ns(void)
{
    struct timespec ts;
    clock_gettime(CLOCK_BOOTTIME, &ts);
    return (unsigned long long)ts.tv_sec * 1000000000ULL + ts.tv_nsec;
}

/* All consumer-session state in one place: the app can disconnect at any time
 * (home / task switch) and comes back with a fresh dmabuf set, so the producer
 * must drop the old fds and redo the pickup instead of drawing into stale
 * buffers. */
typedef struct {
    anland_device *dev;
    anland_device_fb_t fbs[ANLAND_DEVICE_MAX_BUFS];
    struct gpu_display *gpu;
    anland_device_fb_t sources[YUDI_SCANOUT_SLOTS];
    uint32_t drawn_serial[ANLAND_DEVICE_MAX_BUFS];
    bool initialized[ANLAND_DEVICE_MAX_BUFS];
    int n;
    int dstw, dsth;
    int dw, dh, ox, oy;
    int srcw, srch;
} bridge;

static void bridge_detach(bridge *b)
{
    if (!gpu_display_release(b->gpu))
        exit(EXIT_FAILURE);
    for (int i = 0; i < b->n; i++) {
        if (b->fbs[i].fd >= 0)
            close(b->fbs[i].fd);
        b->fbs[i].fd = -1;
    }
    b->n = 0;
}

static int bridge_attach(bridge *b)
{
    b->n = 0;
    memset(b->drawn_serial, 0, sizeof(b->drawn_serial));
    memset(b->initialized, 0, sizeof(b->initialized));

    anland_device_output_t out;
    memset(&out, 0, sizeof(out));
    if (anland_device_get_outputs(b->dev, &out, 1) <= 0)
        return -1;
    if (!out.width || !out.height)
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
        if (anland_device_get_drm_fb(b->dev, i, &b->fbs[i]) < 0) {
            bridge_detach(b);
            return -1;
        }
        b->n = i + 1;
        if (!gpu_display_import(b->gpu, i, &b->fbs[i])) {
            fprintf(stderr, "GPU bridge: unable to import display buffer %d\n", i);
            bridge_detach(b);
            return -1;
        }
    }

    const struct display_viewport viewport = display_viewport(b->srcw, b->srch, b->dstw, b->dsth);
    b->dw = viewport.width;
    b->dh = viewport.height;
    b->ox = viewport.x;
    b->oy = viewport.y;
    printf("GPU bridge output %dx%d viewport %dx%d at %d,%d\n",
           b->dstw, b->dsth, b->dw, b->dh, b->ox, b->oy);
    return 0;
}

static bool install_shared_pool(bridge *b, int display_fd, int width, int height)
{
    struct yudi_scanout_install request;
    unsigned slots = 0;
    bool installed = false;
    int heap = open("/dev/yudi-dma16", O_RDONLY | O_CLOEXEC);
    if (heap < 0) {
        perror("scanout DMA heap");
        return false;
    }
    const uint64_t bytes = ((uint64_t)width * height * 4 + YUDI_SCANOUT_GROUP_BYTES - 1) &
                           ~(uint64_t)(YUDI_SCANOUT_GROUP_BYTES - 1);
    while (slots < YUDI_SCANOUT_SLOTS) {
        struct dma_heap_allocation_data allocation = {.len = bytes, .fd_flags = O_RDWR | O_CLOEXEC};
        if (ioctl(heap, YUDI_DMA16_IOCTL_SCANOUT_ALLOC, &allocation) < 0) {
            perror("allocate shared scanout");
            goto out;
        }
        const anland_device_fb_t buffer = {
            .fd = (int)allocation.fd, .width = width, .height = height, .stride = width * 4,
            .format = 0x34325241, /* DRM_FORMAT_ARGB8888: BGRA bytes (little endian). */
        };
        request.fds[slots] = buffer.fd;
        b->sources[slots] = buffer;
        if (!gpu_display_import_source(b->gpu, slots++, &buffer)) {
            fprintf(stderr, "Unable to import shared scanout source\n");
            goto out;
        }
    }
    installed = ioctl(display_fd, YUDI_SCANOUT_INSTALL, &request) == 0;
    if (installed)
        puts("GPU bridge: XnuDisplay DMA-BUF pool installed");
    else
        perror("install shared scanout pool");
out:
    /* Keep the three original descriptors for the life of this owner. They
     * add no pixel allocation. Reinstalling a pool after closing xnufb fails. */
    if (!installed)
        for (unsigned i = 0; i < slots; i++)
            close(request.fds[i]);
    close(heap);
    return installed;
}

/* Called only with a terminal fence and the same live xnufb owner. Import the
 * existing memory, not new slots. Only a successful new flip can repopulate
 * the destination cache. The regular reconnect path handles consumer changes. */
static void bridge_rebuild(bridge *b)
{
    gpu_display_destroy(b->gpu);
    memset(b->drawn_serial, 0, sizeof(b->drawn_serial));
    memset(b->initialized, 0, sizeof(b->initialized));
    for (;;) {
        b->gpu = gpu_display_create(b->srcw, b->srch);
        if (b->gpu) {
            unsigned i;
            for (i = 0; i < YUDI_SCANOUT_SLOTS; ++i)
                if (!gpu_display_import_source(b->gpu, i, &b->sources[i]))
                    break;
            if (i == YUDI_SCANOUT_SLOTS) {
                int j;
                for (j = 0; j < b->n; ++j)
                    if (!gpu_display_import(b->gpu, j, &b->fbs[j]))
                        break;
                if (j == b->n)
                    return;
            }
            gpu_display_destroy(b->gpu);
        }
        fprintf(stderr, "GPU bridge: reimport failed, retaining original pool\n");
        usleep(BRIDGE_HEARTBEAT_MS * 1000);
    }
}

int main(int argc, char **argv) {
    setvbuf(stdout, NULL, _IOLBF, 0);
    const char *frame_log = getenv("YUDI_GPU_FRAME_LOG");
    FILE *frame_trace = NULL;
    if (frame_log && *frame_log) {
        frame_trace = fopen(frame_log, "w");
        if (!frame_trace) {
            perror(frame_log);
            return 1;
        }
        static char frame_log_buffer[64 * 1024];
        setvbuf(frame_trace, frame_log_buffer, _IOFBF, sizeof(frame_log_buffer));
        fputs("boottime_ns,serial,source,blit,upload_total\n", frame_trace);
    }

    const char *sock = argc > 1 ? argv[1] : "/data/local/tmp/display_daemon.sock";
    int srcw = argc > 3 ? atoi(argv[3]) : 1280;
    int srch = argc > 4 ? atoi(argv[4]) : 800;
    const char *infile = argc > 5 ? argv[5] : "/mac/input-in";
    const char *display_device = getenv("XNUFB_DEVICE");
    if (!display_device || !*display_device)
        display_device = "/dev/xnufb";

    if (srcw <= 0 || srch <= 0 ||
        (uint64_t)srcw * srch > (uint64_t)YUDI_SCANOUT_MAX_GROUPS * YUDI_SCANOUT_GROUP_BYTES / 4) {
        fprintf(stderr, "GPU bridge: unsupported scanout size %dx%d\n", srcw, srch);
        return 1;
    }
    in_fd = open(infile, O_WRONLY | O_APPEND | O_CLOEXEC);
    if (in_fd < 0) printf("warning: cannot open %s\n", infile);
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
    bridge_keyboard_start(&keyboard,in_fd);
#endif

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

    int display_fd = open(display_device, O_RDONLY | O_CLOEXEC);
    if (display_fd < 0) {
        perror(display_device);
        return 1;
    }
    uint32_t presented = 0;

    bridge b = {.dev = dev, .srcw = srcw, .srch = srch};
    b.gpu = gpu_display_create(srcw, srch);
    if (!b.gpu)
        return 1;
    if (bridge_attach(&b) != 0) {
        fprintf(stderr, "FAIL attach framebuffers\n");
        return 1;
    }
    if (!install_shared_pool(&b, display_fd, srcw, srch))
        return 1;

    /* A nonzero serial owns a kernel lease until RELEASE or the next ACQUIRE. */
    struct yudi_scanout_frame frame = {0};
    double shared_retry_at = 0;
    unsigned long valid_fences = 0, rendered = 0, shared_flips = 0;
    unsigned long idle_repeats = 0;
    bool recovering = false;
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
    struct bridge_pen pen = {0};
    int pen_fd = in_fd;  /* Borrow only. A pen write failure disables pen, not ordinary input. */
#endif
    struct bridge_input_payload pending_input = {0};
    double last_commit = 0, last_try = 0, t_render = now_ms();
    last_activity_ms = t_render;
    unsigned long frames = 0, source_updates = 0;
    for (;;) {
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
        bridge_keyboard_flush(&keyboard,in_fd);
#endif
        const int ready = anland_device_is_connected(dev)
                        ? anland_device_poll_buffer_ready(dev, 0) : -1;
        if (ready < 0) {
            bridge_input_reset(&pending_input);
            double nowt = now_ms();
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
            bridge_keyboard_disconnect(&keyboard,in_fd);
            if (!keyboard.pending && pen_fd >= 0 && (pen.staged || pen.active) &&
                bridge_pen_reset(&pen, pen_fd, nowt) < 0) {
                perror("input_in pen disconnect");
                bridge_keyboard_fault(&keyboard,pen.failed_write);
                pen_fd = -1;
            }
#endif
            if (nowt - last_try >= 200.0) {
                last_try = nowt;
                anland_device_connect_result_t cr = anland_device_connect_result(dev);
                if (cr == ANLAND_DEVICE_CONNECT_READY) {
                    bridge_detach(&b);
                    if (bridge_attach(&b) != 0) {
                        printf("FAIL reattach framebuffers\n");
                    } else {
                        last_commit = 0;
                    }
                } else if (cr == ANLAND_DEVICE_CONNECT_DAEMON_LOST) {
                    printf("daemon lost; reopening connection\n");
                    anland_device_reopen(dev, sock);
                }
            }
            usleep(BRIDGE_WAIT_MS * 1000);
            continue;
        }
        bool has_target = ready > 0;
        if (!has_target)
            goto poll_input;
        const int idx = anland_device_current_fb_raw(dev);
        if (idx < 0 || idx >= b.n) {
            fprintf(stderr, "GPU bridge: consumer selected invalid slot %d\n", idx);
            anland_device_force_fallback(dev);
            continue;
        }

        if (shared_retry_at && now_ms() >= shared_retry_at) {
            if (ioctl(display_fd, YUDI_SCANOUT_REARM) == 0) {
                shared_retry_at = 0;
            } else if (errno != EINTR) {
                perror("rearm shared scanout");
                return 1;
            }
        }
        if (!shared_retry_at) {
            struct yudi_scanout_frame next;
            /* The kernel can recycle our previous lease on successful acquisition.
             * Even after an error, we can only release it after the last blit. */
            if (ioctl(display_fd, YUDI_SCANOUT_ACQUIRE, &next) == 0) {
                if (!next.serial || next.index >= YUDI_SCANOUT_SLOTS) {
                    fprintf(stderr, "GPU bridge: invalid shared slot=%u serial=%u\n",
                            next.index, next.serial);
                    return 1;
                }
                if (!frame.serial)
                    printf("GPU bridge: shared desktop latched at serial=%u, host_uploads=0\n",
                           next.serial);
                frame = next;
            } else if (errno == ENODATA) {
                if (frame.serial && ioctl(display_fd, YUDI_SCANOUT_RELEASE, &frame) < 0) {
                    perror("release shared scanout for rearm");
                    return 1;
                }
                frame = (struct yudi_scanout_frame){0};
                shared_retry_at = now_ms() + BRIDGE_HEARTBEAT_MS;
                printf("GPU bridge: shared scanout paused, holding displayed serial=%u\n", presented);
            } else if (errno != EAGAIN && errno != EINTR) {
                perror("acquire shared scanout");
                return 1;
            }
        }

        const bool changed = yudi_scanout_after(frame.serial, presented);
        /* A stale lease can still need RELEASE. Keep it, but only service
         * heartbeats until the guest publishes a current frame again. */
        const uint32_t serial = changed || frame.serial == presented ? frame.serial : 0;
        if (!changed && last_commit && now_ms() - last_commit < BRIDGE_HEARTBEAT_MS)
            goto poll_input;

        /* The event hands us a dequeued Android buffer after its acquire fence.
         * Consume the token only when submitting this frame. */
        eventfd_t token;
        const int ready_fd = anland_device_buffer_ready_fd(dev);
        if (ready_fd < 0 || eventfd_read(ready_fd, &token) < 0)
            continue;
        has_target = false;
        if (anland_device_commit(dev, idx) != 0)
            return 1;
        /* Every dequeued buffer gets one completion. During startup or rearm
         * initialize new targets once, without reading unvalidated guest pixels.
         * With a lease, only redraw a target that lacks this exact serial. */
        int fence = -1;
        if (!serial && !b.initialized[idx]) {
            fence = gpu_display_clear_target(b.gpu, idx);
            if (fence < 0)
                return 1;
        } else if (serial && b.drawn_serial[idx] != serial) {
            fence = gpu_display_present_shared(b.gpu, idx, frame.index);
            if (fence < 0)
                return 1;
        }
        /* The consumer owns fence once pageflip runs. Preserve an independent
         * reference so a lost VkDevice cannot make an unfinished lease reusable.
         * Handoff stays asynchronous. Never submit another transfer before
         * retiring this one, even if the consumer disconnected on pageflip. */
        int proof = fence >= 0 ? fcntl(fence, F_DUPFD_CLOEXEC, 0) : -1;
        if (fence >= 0 && proof < 0) {
            perror("GPU bridge: cannot retain sync_file");
            /* No handoff took place. Drain the original fence before exiting. */
            gpu_display_finish_flip(b.gpu, fence, true);
            close(fence);
            return 1;
        }
        const int flip = anland_device_pageflip(dev, fence, NULL, NULL);
        const uint64_t sent = changed ? scanout_boottime_ns() : 0;
        if (proof >= 0) {
            const bool ok = gpu_display_finish_flip(b.gpu, proof, !rendered || recovering);
            close(proof);
            if (!ok) {
                fprintf(stderr, "GPU bridge: discarded serial=%u slot=%u target=%d; rebuilding Vulkan\n",
                        serial, frame.index, idx);
                if (frame_trace)
                    fflush(frame_trace);
                bridge_rebuild(&b);
                last_commit = 0;
                recovering = true;
                continue;
            }
            if (serial && rendered++ == 0)
                printf("GPU bridge: valid sync_file status=1 (retired)\n");
        }
        if (flip != 0) {
            b.drawn_serial[idx] = 0;
            b.initialized[idx] = false;
            last_commit = 0;
            continue;
        }
        b.initialized[idx] = true;
        last_commit = now_ms();
        if (!serial)
            goto poll_input;

        b.drawn_serial[idx] = serial;
        if (fence >= 0)
            ++valid_fences;
        ++shared_flips;
        if (!changed)
            ++idle_repeats;
        if (changed) {
            presented = serial;
            last_activity_ms = last_commit;
            ++source_updates;
            /* Keep the installer CSV schema. No CPU-upload path is linked. */
            if (frame_trace)
                fprintf(frame_trace, "%llu,%u,shared,%u,0\n", (unsigned long long)sent,
                        presented, fence >= 0);
            if (recovering) {
                printf("GPU bridge: recovered shared serial=%u slot=%u target=%d\n",
                       presented, frame.index, idx);
                if (frame_trace)
                    fflush(frame_trace);
                recovering = false;
            }
        }
        ++frames;

poll_input:
        ;
        anland_device_input_t ev;
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
        int input_status;
        while ((input_status=bridge_input_poll(dev, &pending_input, &ev, type_text)) == 1) {
#else
        while (bridge_input_poll(dev, &pending_input, &ev, type_text) == 1) {
#endif
            last_activity_ms = now_ms();
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
            if (keyboard.pending) continue;
            if (pen_fd >= 0) {
                const struct display_viewport viewport = { b.ox, b.oy, b.dw, b.dh };
                if (bridge_pen_feed(&pen, pen_fd, &ev, viewport, last_activity_ms) < 0) {
                    perror("input_in pen");
                    bridge_keyboard_fault(&keyboard,pen.failed_write);
                    pen_fd = -1;
                }
            }
            if (anland_tablet_is_event(ev.type))
                continue;
#endif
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
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
                if (ev.key.action == ANLAND_DEVICE_ACTION_DOWN || ev.key.action == ANLAND_DEVICE_ACTION_UP)
                    bridge_keyboard_key(&keyboard,in_fd,(unsigned)ev.key.keycode,
                                        ev.key.action == ANLAND_DEVICE_ACTION_DOWN);
#else
                emit_rec(1, (uint16_t)ev.key.keycode, ev.key.action == ANLAND_DEVICE_ACTION_DOWN ? 1 : 0);
                syn();
#endif
                break;
            default:
                break;
            }
        }

        double now = now_ms();
#if defined(YUDI_REC_PEN) && YUDI_REC_PEN == 1
        if (input_status<0) {
            bridge_input_reset(&pending_input);
            bridge_keyboard_disconnect(&keyboard,in_fd);
        }
        if (!keyboard.pending && pen_fd >= 0 && bridge_pen_tick(&pen, pen_fd, now) < 0) {
            perror("input_in pen refresh");
            bridge_keyboard_fault(&keyboard,pen.failed_write);
            pen_fd = -1;
        }
#endif
        if (now - t_render >= 5000.0) {
            double seconds = (now - t_render) / 1000.0;
            printf("source=%s snapshot=0 updates/s=%.1f flips/s=%.1f gpu_blits=%lu sync_fd_sent=%lu host_uploads=0 shared_flips=%lu presented=%u idle_repeats=%lu\n",
                   presented && frame.serial == presented ? "shared" : "waiting", source_updates / seconds,
                   frames / seconds, rendered, valid_fences, shared_flips, presented, idle_repeats);
            if (frame_trace && fflush(frame_trace) != 0) {
                perror("flush frame log");
                return 1;
            }
            t_render = now;
            frames = source_updates = 0;
        }
        const bool stable = frame.serial && last_commit && frame.serial == presented;
        if (wait_for_bridge_work(dev, has_target, stable, now, last_commit))
            last_activity_ms = now_ms();
    }
}
