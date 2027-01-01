// SPDX-License-Identifier: MIT
// yudi-gpu: serves macOS's GPU driver with KGSL while xnu.ko runs.
// usage: yudi-gpu [KGSL [CHANNEL]]
#include <errno.h>
#include <fcntl.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#define __user
#include "../../../source/graphics/host/kgsl/msm_kgsl.h"
#include "gpu-ioctl.h"
#include "serve.h"

struct files { int kgsl, channel; struct yg_host *host; };
// Where KGSL takes the addresses of a 64 bit process for the GPU's own: kgsl_iommu.c's SVM region.
#define WINDOW 0x1000000000ull
#define WINDOW_END 0x4000000000ull
static volatile sig_atomic_t stop;
static void on_signal(int s) { (void)s; stop = 1; }

static int kgsl_ioctl(void *c, unsigned long request, void *arg)
{
    return ioctl(((struct files *)c)->kgsl, request, arg) < 0 ? -errno : 0;
}
static int place(void *c, uint64_t at, const struct yg_span *spans, uint32_t count, uint64_t bytes)
{
    const int channel = ((struct files *)c)->channel;
    struct yg_lend q = {(uintptr_t)spans, count, 0};
    if (ioctl(channel, YG_LEND, &q)) return -errno;
    return mmap((void *)at, bytes, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_FIXED, channel, YG_LENT) == MAP_FAILED ? -errno : 0;
}
// Taken, but empty: nothing else in this process may come to lie there.
static void clear(void *c, uint64_t at, uint64_t bytes)
{
    (void)c;
    if (mmap((void *)at, bytes, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE | MAP_FIXED, -1, 0) == MAP_FAILED) {
        perror("yudi-gpu: clear");
        abort();
    }
}

// macOS hears of the job's end from the interrupt that KGSL gets.
static int submitted(void *c, uint32_t context, uint32_t timestamp)
{
    struct files *f = c;
    struct kgsl_timestamp_event_fence out = {.fence_fd = -1};
    struct kgsl_timestamp_event e = {.type = KGSL_TIMESTAMP_EVENT_FENCE, .timestamp = timestamp, .context_id = context,
                                     .priv = &out, .len = sizeof out};
    int r = 0;
    if (ioctl(f->kgsl, IOCTL_KGSL_TIMESTAMP_EVENT, &e)) return -errno;
    struct yg_host *h=f->host;
    if (h->panel_seq) {
        struct yg_panel_watch w={out.fence_fd,h->panel_seq};
        if (ioctl(f->channel,YG_PANEL_WATCH,&w)) r=-errno;
    } else if (ioctl(f->channel, YG_WATCH, &out.fence_fd)) r = -errno;
    if (h->commands==1 || !(h->commands%2048))
        printf("YUDI_GPU_BATCH submitted=%llu joined=%llu batches=%llu\n",
            (unsigned long long)h->commands,(unsigned long long)h->joined,(unsigned long long)h->batches);
    close(out.fence_fd);
    return r;
}
static void answered(void *c) { ioctl(((struct files *)c)->channel, YG_TELL); }

static uint64_t now_ns(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000000000ull + t.tv_nsec;
}

static int property(int fd, unsigned int type, void *value, size_t bytes)
{
    struct kgsl_device_getproperty p = {.type = type, .value = value, .sizebytes = bytes};
    return ioctl(fd, IOCTL_KGSL_DEVICE_GETPROPERTY, &p) ? -errno : 0;
}

// The misc device exists before xnu.ko calls yudi_gpu_start(). Only
// ENODEV represents that interval. Never retry access, ownership or path errors.
static int open_channel(const char *name)
{
    for (int attempt = 0; !stop; ++attempt) {
        int fd = open(name, O_RDWR | O_CLOEXEC);
        if (fd >= 0 || errno != ENODEV || attempt >= 1200) return fd;
        if (!attempt) puts("yudi-gpu: waiting for guest registration");
        usleep(50000);
    }
    errno = EINTR;
    return -1;
}

int main(int argc, char **argv)
{
    static struct yg_host host;
    struct files f={.host=&host};
    struct kgsl_devinfo info = {0};
    struct yg_wait bell = {0, 1000};
    int r;
    setvbuf(stdout, NULL, _IOLBF, 0);
    struct sigaction a = {.sa_handler = on_signal};
    sigaction(SIGTERM, &a, NULL);
    sigaction(SIGINT, &a, NULL);
    f.kgsl = open(argc > 1 ? argv[1] : "/dev/kgsl-3d0", O_RDWR | O_CLOEXEC);
    if (f.kgsl < 0) { perror("yudi-gpu: KGSL open"); return 1; }
    if ((r = property(f.kgsl, KGSL_PROP_DEVICE_INFO, &info, sizeof info))) {
        fprintf(stderr, "yudi-gpu: device info: %s\n", strerror(-r));
        return 1;
    }
    const char *channel = argc > 2 ? argv[2] : "/dev/yudi-gpu";
    f.channel = open_channel(channel);
    if (stop) return 0;
    if (f.channel < 0) { perror("yudi-gpu: channel open"); return 1; }
    puts("yudi-gpu: guest registered");
    while (!stop && ioctl(f.channel, YG_ATTACHED)) {
        if (errno != EAGAIN) { perror("yudi-gpu: attachment"); return 1; }
        const int rc = ioctl(f.channel, YG_WAIT, &bell);
        if (rc < 0 && errno != ETIME && errno != EINTR) { perror("yudi-gpu: wait"); return 1; }
        // End also rings the bell. An early halt cannot own a channel forever.
        if (rc >= 0 && bell.seen && ioctl(f.channel, YG_ATTACHED)) {
            fputs("yudi-gpu: guest ended before attachment\n", stderr);
            return 1;
        }
    }
    if (stop) return 0;
    const size_t bytes = (sizeof(struct yg_shared) + 4095) & ~4095ul;
    struct yg_shared *s = mmap(NULL, bytes, PROT_READ | PROT_WRITE, MAP_SHARED, f.channel, 0);
    if (s == MAP_FAILED) { perror("yudi-gpu: map"); return 1; }
    memset(s, 0, offsetof(struct yg_shared, stream));
    s->chip_id = info.chip_id;
    s->gmem_bytes = info.gmem_sizebytes;
    s->uche_trap_base = 0x1fffffffff000; // what it is where the kernel cannot tell
    property(f.kgsl, KGSL_PROP_UCHE_TRAP_BASE, &s->uche_trap_base, sizeof s->uche_trap_base);
    if ((r = property(f.kgsl, KGSL_PROP_UCHE_GMEM_VADDR, &s->gmem_base, sizeof s->gmem_base)) ||
        (r = property(f.kgsl, KGSL_PROP_HIGHEST_BANK_BIT, &s->highest_bank_bit, sizeof s->highest_bank_bit)) ||
        (r = property(f.kgsl, KGSL_PROP_UBWC_MODE, &s->ubwc_version, sizeof s->ubwc_version))) {
        fprintf(stderr, "yudi-gpu: properties: %s\n", strerror(-r));
        return 1;
    }
    const struct yg_ops ops = {&f, kgsl_ioctl, place, clear, submitted, answered};
    void *window = mmap((void *)WINDOW, WINDOW_END - WINDOW, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE | MAP_FIXED_NOREPLACE, -1, 0);
    if (window != (void *)WINDOW) { fprintf(stderr, "yudi-gpu: the addresses for the GPU are taken\n"); return 1; }
    if ((r = yg_open(&host, &ops, s, WINDOW, WINDOW_END - WINDOW))) { fprintf(stderr, "yudi-gpu: KGSL: %s\n", strerror(-r)); return 1; }
    printf("yudi-gpu: chip %08x, %llu GiB at %#llx, tile memory %u KiB at %#llx, bank bit %u, UBWC %u\n", info.chip_id,
           (unsigned long long)(s->size >> 30), (unsigned long long)s->base, s->gmem_bytes >> 10, (unsigned long long)s->gmem_base,
           s->highest_bank_bit, s->ubwc_version);
    // yg_open published magic with release semantics. The guest's tick
    // polls it, even before the boot CPU accepts IPIs. No RPC is waiting
    // here. Notify only on actual replies, faults and completions below.
    // A job often follows another at once. Looking for it a moment longer is
    // cheaper than sleeping and being woken.
    const char *spin = getenv("YUDI_GPU_SPIN_US");
    const uint64_t spin_ns = (spin ? strtoul(spin, NULL, 10) : 30) * 1000ull;
    while (!stop) {
        uint64_t until = 0;
        while ((r = yg_step(&host)) > 0) until = 0;
        if (r < 0) break;
        until = now_ns() + spin_ns;
        while (!yg_ready(&host) && now_ns() < until) {}
        if (yg_ready(&host)) continue;
        bell.timeout_ms = yg_look(&host) ? 100 : 1000;
        if (!yg_idle(&host)) continue;
        ioctl(f.channel, YG_WAIT, &bell);
        yg_awake(&host);
    }
    fprintf(stderr, "yudi-gpu: %s\n", stop ? "stopped" : strerror(-r));
    yg_shut(&host);
    return !stop;
}
