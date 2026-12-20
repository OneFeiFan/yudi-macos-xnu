// SPDX-License-Identifier: GPL-2.0-or-later
// The only reader of /dev/xnu-hostcall. In multi mode each XnuDrm user
// client gets a fresh renderer, object namespace, grant socket and ring.
#define _GNU_SOURCE
#include "ring.h"
#include "shared_fd.h"
#include <pthread.h>
#include <signal.h>
#include <spawn.h>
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
    struct session *next;
    struct xr_maps *maps;
    uint32_t owner;
    atomic_uint refs; // one until XNU CLOSE, another while serving grants
    int grants;
    pid_t pid;
    unsigned bindings;
    bool failed;
};
struct frame {
    uint64_t seq;
    struct xnudrm_hdr h;
    struct xnudrm_range ranges[(XNUDRM_MAX_MSG-sizeof(struct xnudrm_hdr))/sizeof(struct xnudrm_range)];
    unsigned char tail[8]; // HC_MAX minus the header is not a whole number of ranges
};
_Static_assert(sizeof(struct frame) == 8 + XNUDRM_MAX_MSG, "FKI framing");
enum { HEADER = offsetof(struct frame, ranges), MAX_SESSIONS = 255 };

// Only the hostcall reader changes the list. Retiring workers do not block
// that reader or share a Vulkan instance with another client.
static struct session *active;
static uint32_t last_owner;
static bool multi, trace;
static pthread_mutex_t retire_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t retired = PTHREAD_COND_INITIALIZER;
static unsigned live;
static int errors;

static void put_session(struct session *s) {
    if (atomic_fetch_sub(&s->refs, 1) != 1) return;
    if (s->grants >= 0) close(s->grants);
    xr_maps_close(s->maps);
    fprintf(stderr, "ring session bindings=%u renderer_error=%d client=%u\n",
            s->bindings, s->failed, s->owner);
    pthread_mutex_lock(&retire_lock);
    if (s->failed) errors = 1;
    --live;
    pthread_cond_signal(&retired);
    pthread_mutex_unlock(&retire_lock);
    free(s);
}

static int wait_retired(void) {
    pthread_mutex_lock(&retire_lock);
    while (live) pthread_cond_wait(&retired, &retire_lock);
    int rc = errors;
    pthread_mutex_unlock(&retire_lock);
    return rc;
}

static void stop_session(struct session *s) {
    xr_ring_stop(xr_maps_ring(s->maps));
    if (s->grants >= 0) shutdown(s->grants, SHUT_RDWR);
}

static void close_session(struct session *s) {
    struct session **link = &active;
    while (*link != s) link = &(*link)->next;
    *link = s->next;
    stop_session(s);
    put_session(s);
}

static void *hold_mappings(void *opaque) {
    struct session *s = opaque;
    // Only file ownership travels here, once per allocation.
    for (;;) {
        uint64_t request[2];
        ssize_t n = recv(s->grants, request, sizeof request, MSG_TRUNC);
        if (n < 0 && errno == EINTR) continue;
        if (n == sizeof(uint64_t)) {
            xr_maps_retired(s->maps, request[0]);
            continue;
        }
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
    // On driver loss the XNU reference still holds every guest-visible page.
    stop_session(s);
    int status;
    pid_t done;
    for (unsigned i = 0;; ++i) {
        if (i == 200) kill(s->pid, SIGKILL);
        done = waitpid(s->pid, &status, i >= 200 ? 0 : WNOHANG);
        if (done < 0 && errno == EINTR) continue;
        if (done) break;
        usleep(10000);
    }
    s->failed = done != s->pid || !WIFEXITED(status) || WEXITSTATUS(status);
    put_session(s);
    return NULL;
}

// A renderer inherits just the ring and its private grant socket at 3 and
// 4. In particular no other client's DMA-BUF or FKI descriptor can leak in.
static int renderer_main(char **args) {
    if (prctl(PR_SET_PDEATHSIG, SIGKILL) || getppid() != strtol(args[0], NULL, 10)) return 2;
    if (lseek(3, 0, SEEK_END) != XR_RING_BYTES || fcntl(4, F_SETFD, FD_CLOEXEC)) return 2;
    struct xr_ring *r = mmap(NULL, XR_RING_BYTES, PROT_READ | PROT_WRITE, MAP_SHARED, 3, 0);
    close(3);
    if (r == MAP_FAILED || r->magic != XR_RING_MAGIC || !r->token) return 2;
#ifdef XR_FDGL_PROBE
    // Test build only. A fresh owner can select one offscreen GL session.
    // A normal v4 OPEN remains untouched, including its first command.
    extern bool xr_fdgl_try(struct xr_ring *);
    if (xr_fdgl_try(r)) return 0;
#endif
    xr_render(r, 4, args + 1);
    return 0;
}

static int spawn_renderer(struct session *s, int grant, char **argv) {
    // The host can already have grant threads. Do not fork and enter Vulkan
    // in a copy of the dispatcher's address space and libc locks.
    char pid[32];
    snprintf(pid, sizeof pid, "%ld", (long)getpid());
    char *ld = getenv("YUDI_M2V_LD"), *path = getenv("YUDI_M2V_LIB");
    char *child[] = {ld, "--library-path", path, argv[0], "--renderer", pid,
                     argv[1], argv[2], argv[3], NULL};
    posix_spawn_file_actions_t actions;
    int rc = posix_spawn_file_actions_init(&actions);
    if (rc) return -rc;
    int ring = xr_maps_ring_fd(s->maps);
    // grant is the higher socket end. Duplicate it first if fd 3 was free.
    int copy = -1;
    if (grant == 3) {
        copy = fcntl(grant, F_DUPFD_CLOEXEC, 5);
        if (copy < 0) rc = errno;
        grant = copy;
    }
    if (!rc) rc = posix_spawn_file_actions_adddup2(&actions, ring, 3);
    if (!rc) rc = posix_spawn_file_actions_adddup2(&actions, grant, 4);
    if (!rc) rc = posix_spawn_file_actions_addclosefrom_np(&actions, 5);
    if (!rc) rc = posix_spawn(&s->pid, ld ? ld : "/proc/self/exe", &actions, NULL,
                              ld ? child : child + 3, environ);
    if (copy >= 0) close(copy);
    posix_spawn_file_actions_destroy(&actions);
    return -rc;
}

static int start_renderer(struct session *s, char **argv) {
    int pair[2];
    if (socketpair(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0, pair)) return -errno;
    int rc = spawn_renderer(s, pair[1], argv);
    close(pair[1]);
    if (rc) { close(pair[0]); return rc; }
    s->grants = pair[0];
    pthread_t worker;
    atomic_fetch_add(&s->refs, 1);
    rc = pthread_create(&worker, NULL, hold_mappings, s);
    if (rc) {
        kill(s->pid, SIGKILL);
        while (waitpid(s->pid, NULL, 0) < 0 && errno == EINTR) {}
        put_session(s);
        return -rc;
    }
    pthread_detach(worker);
    return 0;
}

static int dispatch(int hc, int system_heap, struct frame *msg, ssize_t size, struct session **which) {
    struct xnudrm_hdr *h = &msg->h;
    if (size != HEADER || h->magic != XNUDRM_MAGIC || h->status || h->pad || h->payload_len)
        return -EINVAL;
    if (h->op == XNUDRM_OPEN) {
        if (!multi && active) return -EBUSY;
        if (h->client || h->arg0 != XNUDRM_VERSION || h->arg1 != XNUDRM_OPEN_ALIAS_16K)
            return -EPROTO;
        // Never recycle an owner ID, including while a previous GPU retires.
        if (last_owner == UINT32_MAX) return -EOVERFLOW;
        pthread_mutex_lock(&retire_lock);
        bool full = live >= MAX_SESSIONS;
        pthread_mutex_unlock(&retire_lock);
        if (full) return -EMFILE;
        struct session *s = calloc(1, sizeof *s);
        if (!s) return -ENOMEM;
        s->grants = -1;
        s->owner = ++last_owner;
        s->maps = xr_maps_open(s->owner, system_heap, hc);
        if (!s->maps) { free(s); return -ENOMEM; }
        atomic_init(&s->refs, 1);
        pthread_mutex_lock(&retire_lock);
        ++live;
        pthread_mutex_unlock(&retire_lock);
        s->next = active;
        *which = active = s;
        h->client = s->owner;
        return 0;
    }
    struct session *s = active;
    while (s && s->owner != h->client) s = s->next;
    if (!s) return -EBADF;
    *which = s;
    if (h->op == XNUDRM_CLOSE) return 0;
    if (h->op != XNUDRM_MAP && h->op != XNUDRM_UNMAP) return -ENOTTY;
    return xr_maps_dispatch(s->maps, h, msg->ranges, sizeof msg->ranges / sizeof msg->ranges[0]);
}

int main(int argc, char **argv) {
    if (argc == 6 && !strcmp(argv[1], "--renderer")) return renderer_main(argv + 2);
    if (argc != 4 || !!getenv("YUDI_M2V_LD") != !!getenv("YUDI_M2V_LIB")) {
        fprintf(stderr, "usage: [YUDI_M2V_MULTI=1] [YUDI_M2V_LD=... YUDI_M2V_LIB=...] %s LOADER ICD_JSON CACHE_DIR\n", argv[0]);
        return 2;
    }
    multi = getenv("YUDI_M2V_MULTI") && !strcmp(getenv("YUDI_M2V_MULTI"), "1");
    trace = getenv("YUDI_M2V_TRACE") != NULL;
    struct frame *msg = calloc(1, sizeof *msg);
    if (!msg) return 2;
#ifdef XR_MAP_TEST
    int hc = xr_test_channel(), system_heap = 0;
    signal(SIGPIPE, SIG_IGN);
#else
    int system_heap = open("/dev/dma_heap/system", O_RDONLY | O_CLOEXEC);
    if (system_heap < 0) { perror("dma_heap/system"); return 2; }
    int hc = open("/dev/xnu-hostcall", O_RDWR | O_CLOEXEC);
#endif
    if (hc < 0) { perror("hostcall"); return 2; }
    fprintf(stderr, "M2V %s-session endpoint ready\n", multi ? "multi" : "single");
    for (;;) {
        ssize_t n = read(hc, msg, sizeof *msg);
        if (n < 0 && (errno == EINTR || errno == EAGAIN)) continue;
        if (n < 8) {
#ifdef XR_MAP_TEST
            if (!n && multi && !active) return wait_retired();
#endif
            fprintf(stderr, "hostcall read size=%zd errno=%d\n", n, n < 0 ? errno : 0);
            break;
        }
        struct xnudrm_hdr *h = &msg->h;
        if (n < HEADER) memset(h, 0, sizeof *h);
        bool control = h->op == XNUDRM_MAP && h->arg0 == XR_RING_MAP;
        struct session *s = NULL;
        int rc = dispatch(hc, system_heap, msg, n, &s);
        h->magic = XNUDRM_MAGIC;
        h->status = rc;
        if (rc) h->payload_len = 0;
        size_t bytes = HEADER + h->payload_len;
        ssize_t sent;
        do sent = write(hc, msg, bytes); while (sent < 0 && errno == EINTR);
        int err = sent < 0 ? errno : 0;
        if (trace || rc || sent != (ssize_t)bytes)
            fprintf(stderr, "hostcall seq=%lu client=%u op=%u arg0=%lu arg1=%lu status=%d reply=%zd/%zu errno=%d\n",
                    (unsigned long)msg->seq, h->client, h->op, (unsigned long)h->arg0,
                    (unsigned long)h->arg1, rc, sent, bytes, err);
        if (trace && !rc && sent == (ssize_t)bytes && h->op == XNUDRM_MAP && !h->arg0)
            fprintf(stderr, "window miss seq=%lu client=%u bytes=%lu\n",
                    (unsigned long)msg->seq, h->client, (unsigned long)h->arg1);
        if (trace && !rc && sent == (ssize_t)bytes && h->op == XNUDRM_MAP && h->arg0) {
            size_t nr = h->payload_len / sizeof msg->ranges[0];
            bool alias = false;
            for (size_t i = 0; i < nr; ++i) {
                if ((msg->ranges[i].pa | msg->ranges[i].len) & (XR_MAP_PAGE - 1)) {
                    alias = true; break;
                }
            }
            fprintf(stderr, "m2v_map client=%u token=%lu bytes=%lu heap=system ranges=%zu alias=%d role=%s\n",
                    h->client, (unsigned long)h->arg0, (unsigned long)h->arg1,
                    nr, alias, control ? "control" : "data");
        }
        if (err == ESTALE) {
            // No XNU slot took ownership of an expired reply.
            if (!rc && h->op == XNUDRM_OPEN) close_session(s);
            if (!rc && h->op == XNUDRM_MAP && h->arg0) {
                struct xnudrm_hdr undo = { .magic=XNUDRM_MAGIC, .op=XNUDRM_UNMAP, .client=s->owner, .arg0=h->arg0 };
                xr_maps_dispatch(s->maps, &undo, NULL, 0);
            }
            if (rc || h->op != XNUDRM_CLOSE) continue;
        } else if (sent != (ssize_t)bytes) break;
        if (rc) continue;
#ifdef XR_MAP_TEST
        if (h->op == XNUDRM_MAP && h->arg0 && xr_send_descriptor(hc, xr_test_current_fd())) break;
#endif
        if (h->op == XNUDRM_CLOSE) {
            close_session(s);
            if (multi) continue;
            close(hc); // do not strand another OPEN waiting on a retiring service
            return wait_retired();
        }
        if (control) {
            rc = start_renderer(s, argv);
            if (rc) {
                fprintf(stderr, "renderer start failed client=%u error=%d\n", s->owner, rc);
                s->failed = true;
                stop_session(s);
            } else if (trace)
                fprintf(stderr, "renderer started client=%u pid=%ld\n", s->owner, (long)s->pid);
        }
    }
    close(hc);
#ifndef XR_MAP_TEST
    // A failed read/write is not a CLOSE. Stop all command traffic, but do
    // not recycle physical pages while XNU may still hold their mappings.
    if (active) {
        for (struct session *s = active; s; s = s->next) stop_session(s);
        fprintf(stderr, "hostcall lost before CLOSE, retaining DMA-BUF mappings until guest teardown\n");
        for (;;) pause();
    }
#else
    while (active) close_session(active);
    wait_retired();
#endif
    return 2;
}
