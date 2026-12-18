// SPDX-License-Identifier: GPL-2.0-or-later
// A standalone, single-user-client XnuDrm endpoint for the direct probes.
// It replaces the DRM daemon for this experiment. Never start two readers.
#define _GNU_SOURCE
#include "ring.h"
#include "shared_fd.h"
#include <pthread.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/prctl.h>
#include <sys/wait.h>

extern void xr_render(struct xr_ring *, int, char **);
#ifdef XR_MAP_TEST
extern int xr_test_channel(void);
extern int xr_test_current_fd(void);
#endif

struct session {
    struct xr_maps *maps;
    int grants;
    pthread_t worker;
    pid_t pid;
    unsigned bindings;
};
struct frame {
    uint64_t seq;
    struct xnudrm_hdr h;
    struct xnudrm_range ranges[(XNUDRM_MAX_MSG-sizeof(struct xnudrm_hdr))/sizeof(struct xnudrm_range)];
    unsigned char tail[8]; // HC_MAX minus the header is not a whole number of ranges
};
_Static_assert(sizeof(struct frame) == 8 + XNUDRM_MAX_MSG, "FKI framing");
enum { HEADER = offsetof(struct frame, ranges), OWNER = 1 };

static void *hold_mappings(void *opaque) {
    struct session *s = opaque;
    // Only file ownership travels here, once per allocation. In particular,
    // GPU waits cannot hold up MAP/UNMAP, or the guest's only hostcall slot.
    for (;;) {
        uint64_t request[2];
        ssize_t n = recv(s->grants, request, sizeof request, MSG_TRUNC);
        if (n < 0 && errno == EINTR) continue;
        if (n != sizeof request) break;
        int fd = xr_maps_take_fd(s->maps, request[0], request[1]);
        if (fd < 0) {
            if (send(s->grants, "!", 1, MSG_NOSIGNAL) != 1) break;
            continue;
        }
        int rc = xr_send_descriptor(s->grants, fd);
        close(fd);
        if (rc) break;
        ++s->bindings;
    }
    xr_ring_stop(xr_maps_ring(s->maps));
    shutdown(s->grants, SHUT_RDWR);
    return NULL;
}

static int start_renderer(struct session *s, int hc, int heap, char **args) {
    int pair[2];
    if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair)) return -errno;
    // Fork before creating threads or initializing Vulkan. The dispatcher
    // owns the guest's mappings even if a decoder or driver aborts.
    pid_t parent = getpid();
    pid_t pid = fork();
    if (!pid) {
        if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != parent) _exit(2);
        close(pair[0]); close(hc);
        if (heap != hc) close(heap);
        xr_render(xr_maps_ring(s->maps), pair[1], args);
        _exit(2);
    }
    int err = errno;
    close(pair[1]);
    if (pid < 0) { close(pair[0]); return -err; }
    s->grants = pair[0];
    int rc = pthread_create(&s->worker, NULL, hold_mappings, s);
    if (rc) {
        close(s->grants);
        kill(pid, SIGKILL);
        while (waitpid(pid, NULL, 0) < 0 && errno == EINTR) {}
        return -rc;
    }
    s->pid = pid;
    return 0;
}

static int finish(struct session *s) {
    int result = 0;
    if (s->pid) {
        xr_ring_stop(xr_maps_ring(s->maps));
        shutdown(s->grants, SHUT_RDWR);
        pthread_join(s->worker, NULL);
        close(s->grants);
        int status;
        pid_t done;
        // Only after the CLOSE reply. A lost GPU must not strand this probe.
        for (unsigned i = 0;; ++i) {
            if (i == 200) kill(s->pid, SIGKILL);
            done = waitpid(s->pid, &status, i >= 200 ? 0 : WNOHANG);
            if (done < 0 && errno == EINTR) continue;
            if (done) break;
            usleep(10000);
        }
        if (done != s->pid || !WIFEXITED(status) || WEXITSTATUS(status)) result = 1;
    }
    xr_maps_close(s->maps);
    fprintf(stderr, "ring session bindings=%u renderer_error=%d\n", s->bindings, result);
    return result;
}

static int dispatch(struct session *s, int hc, int heap, struct frame *msg, ssize_t size) {
    struct xnudrm_hdr *h = &msg->h;
    if (size != HEADER || h->magic != XNUDRM_MAGIC || h->status || h->pad || h->payload_len)
        return -EINVAL;
    if (h->op == XNUDRM_OPEN) {
        if (s->maps) return -EBUSY;
        if (h->client || h->arg0 != XNUDRM_VERSION || h->arg1 != XNUDRM_OPEN_ALIAS_16K)
            return -EPROTO;
        s->maps = xr_maps_open(OWNER, heap, hc);
        if (!s->maps) return -ENOMEM;
        h->client = OWNER;
        return 0;
    }
    if (!s->maps || h->client != OWNER) return -EBADF;
    if (h->op == XNUDRM_CLOSE) return 0;
    if (h->op != XNUDRM_MAP && h->op != XNUDRM_UNMAP) return -ENOTTY;
    return xr_maps_dispatch(s->maps, h, msg->ranges, sizeof msg->ranges / sizeof msg->ranges[0]);
}

int main(int argc, char **argv) {
    if (argc != 4) {
        fprintf(stderr, "usage: %s LOADER ICD_JSON CACHE_DIR\n", argv[0]);
        return 2;
    }
    struct frame *msg = calloc(1, sizeof *msg);
    if (!msg) return 2;
    struct session s = {0};
#ifdef XR_MAP_TEST
    int hc = xr_test_channel(), heap = hc;
#else
    int heap = open("/dev/yudi-dma16", O_RDONLY | O_CLOEXEC);
    if (heap < 0) { perror("yudi-dma16"); return 2; }
    int hc = open("/dev/xnu-hostcall", O_RDWR | O_CLOEXEC);
#endif
    if (hc < 0) { perror("hostcall"); return 2; }
    fprintf(stderr, "M2V single-session endpoint ready\n");
    for (;;) {
        ssize_t n = read(hc, msg, sizeof *msg);
        if (n < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (n < 8) break;
        struct xnudrm_hdr *h = &msg->h;
        if (n < HEADER) memset(h, 0, sizeof *h);
        bool control = h->op == XNUDRM_MAP && h->arg0 == XR_RING_MAP;
        int rc = dispatch(&s, hc, heap, msg, n);
        h->magic = XNUDRM_MAGIC;
        h->status = rc;
        if (rc) h->payload_len = 0;
        size_t bytes = HEADER + h->payload_len;
        ssize_t sent;
        do sent = write(hc, msg, bytes); while (sent < 0 && errno == EINTR);
        if (sent < 0 && errno == ESTALE) {
            // No XNU slot took ownership of an expired reply.
            if (!rc && h->op == XNUDRM_OPEN) { xr_maps_close(s.maps); s.maps = NULL; }
            if (!rc && h->op == XNUDRM_MAP) {
                struct xnudrm_hdr undo = { .magic=XNUDRM_MAGIC, .op=XNUDRM_UNMAP, .client=OWNER, .arg0=h->arg0 };
                xr_maps_dispatch(s.maps, &undo, NULL, 0);
            }
            if (!rc && h->op == XNUDRM_CLOSE) return finish(&s);
            continue;
        }
        if (sent != (ssize_t)bytes) break;
        if (rc) continue;
#ifdef XR_MAP_TEST
        if (h->op == XNUDRM_MAP && xr_send_descriptor(hc, xr_test_current_fd())) break;
#endif
        if (h->op == XNUDRM_CLOSE) return finish(&s);
        if (control && start_renderer(&s, hc, heap, argv + 1))
            xr_ring_stop(xr_maps_ring(s.maps));
    }
    xr_ring_stop(xr_maps_ring(s.maps));
#ifndef XR_MAP_TEST
    // Physical ranges can still be live after losing the service device.
    // Keep their references until the operator has stopped the test guest.
    if (s.maps) {
        fprintf(stderr, "hostcall lost before CLOSE, retaining DMA16 mappings until guest teardown\n");
        for (;;) pause();
    }
#else
    finish(&s);
#endif
    return 2;
}
