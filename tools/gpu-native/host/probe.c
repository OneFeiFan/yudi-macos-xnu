// SPDX-License-Identifier: MIT
// yudi-gpu-probe: whether this tablet's KGSL does what the native path needs.
// No macOS and no module of ours: it plays the guest itself, with the service's
// own code and memory of its own. usage: yudi-gpu-probe [--hang] [KGSL]
// --hang also has KGSL kill a context, as a program that hangs the GPU would.
// Not while macOS runs. Prints PASS or FAIL per line, ends with 1 if any failed.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#define __user
#include "../../../source/graphics/host/kgsl/msm_kgsl.h"
#include "serve.h"

#define WINDOW 0x1000000000ull
#define PAGES 4096u
enum { Numbers, Packets, From, To, Many, Used = Many + 2048 };

static int kgsl, memory, failed;
static struct yg_host host;
static struct yg_shared *shared;
static uint64_t head;

static void result(int ok, const char *what)
{
    printf("%s %s\n", ok ? "PASS" : "FAIL", what);
    failed += !ok;
}
static uint64_t now_ns(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000000000ull + t.tv_nsec;
}
static int kgsl_ioctl(void *c, unsigned long request, void *arg) { (void)c; return ioctl(kgsl, request, arg) < 0 ? -errno : 0; }
// A physical address is an offset in the memory file here.
static int place(void *c, uint64_t at, const struct yg_span *s, uint32_t count, uint64_t bytes)
{
    (void)c; (void)bytes;
    for (uint32_t i = 0; i < count; at += s[i].bytes, i++)
        if (mmap((void *)at, s[i].bytes, PROT_READ | PROT_WRITE, MAP_SHARED | MAP_FIXED, memory, s[i].physical) == MAP_FAILED) return -errno;
    return 0;
}
static void clear(void *c, uint64_t at, uint64_t bytes)
{
    (void)c;
    if (mmap((void *)at, bytes, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE | MAP_FIXED, -1, 0) == MAP_FAILED) abort();
}
static int submitted(void *c, uint32_t context, uint32_t timestamp) { (void)c; (void)context; (void)timestamp; return 0; }
static void answered(void *c) { (void)c; }

static void put(const void *from, size_t n)
{
    for (size_t i = 0; i < n; i++) shared->stream[(head + i) % YgStreamBytes] = ((const uint8_t *)from)[i];
}
static int send(struct yg_record r, const void *payload, size_t bytes)
{
    static uint64_t ticket;
    r.bytes = (sizeof r + bytes + 15) & ~15u;
    r.ticket = ++ticket;
    put(&r, sizeof r);
    head += sizeof r;
    put(payload, bytes);
    head += r.bytes - sizeof r;
    __atomic_store_n(&shared->head, head, __ATOMIC_SEQ_CST);
    int e;
    while ((e = yg_step(&host)) > 0) {}
    return e < 0 ? e : r.op == YgSubmit ? 0 : shared->error;
}
static int map(unsigned page, unsigned pages, uint32_t flags, int apart)
{
    static struct yg_span s[YgMaxSpans];
    uint32_t n = 0;
    if (!apart) s[n++] = (struct yg_span){page * PAGES, pages * PAGES};
    else for (; n < pages; n++) s[n] = (struct yg_span){(page + pages - 1 - n) * PAGES, PAGES}; // backwards
    return send((struct yg_record){.op = YgMap, .count = n, .flags = flags, .iova = WINDOW + page * (uint64_t)PAGES, .length = pages * (uint64_t)PAGES}, s, n * sizeof *s);
}
static uint32_t *at(unsigned page) { return (uint32_t *)(WINDOW + page * (uint64_t)PAGES); }

// ---- packets, as guest/KgslRings.cpp has them
static uint32_t odd(uint32_t v) { v ^= v >> 16; v ^= v >> 8; v ^= v >> 4; return ~0x6996u >> (v & 15) & 1; }
static uint32_t packet(uint32_t op, uint32_t n) { return 0x70000000 | n | odd(n) << 15 | op << 16 | odd(op) << 23; }
#ifdef __aarch64__
static void push(const void *p) { __asm__ volatile("dc cvac, %0\n\tdsb sy" :: "r"(p) : "memory"); }
static void pull(const void *p) { __asm__ volatile("dc civac, %0\n\tdsb sy" :: "r"(p) : "memory"); }
#else
static void push(const void *p) { (void)p; __sync_synchronize(); }
static void pull(const void *p) { (void)p; __sync_synchronize(); }
#endif
static uint32_t used, seq[YgRings];

// Words of packets in the page the GPU does not snoop; and the number behind them.
static struct yg_ib words(const uint32_t *w, uint32_t n)
{
    if (used + n > PAGES / 4) used = 0;
    uint32_t *to = at(Packets) + used;
    struct yg_ib ib = {(uintptr_t)to, n, 0};
    memcpy(to, w, n * 4);
    for (uint32_t i = 0; i < n; i += 4) push(to + i);
    push(to + n - 1);
    used += (n + 15) & ~15u;
    return ib;
}
static int submit(unsigned ring, const struct yg_ib *first)
{
    const uint64_t number = (uintptr_t)(at(Numbers) + ring * 16);
    const uint32_t end[] = {packet(0x17, 1), 1u | 1u << 31, packet(0x26, 0), packet(0x46, 4), 0x31 | 1u << 27, (uint32_t)number, number >> 32, seq[ring] + 1};
    struct yg_ib ibs[2];
    uint32_t n = 0;
    if (first) ibs[n++] = *first;
    ibs[n++] = words(end, 8);
    int e = send((struct yg_record){.op = YgSubmit, .count = n, .ring = ring, .seq = seq[ring] + 1}, ibs, n * sizeof *ibs);
    if (e) return e;
    if (shared->failed[ring]) return shared->failed[ring];
    seq[ring]++;
    return 0;
}
static uint32_t done(unsigned ring) { pull(at(Numbers) + ring * 16); return __atomic_load_n(at(Numbers) + ring * 16, __ATOMIC_ACQUIRE); }
static int finish(unsigned ring, unsigned ms)
{
    const uint64_t until = now_ns() + ms * 1000000ull;
    while (done(ring) != seq[ring]) if (now_ns() > until) return 0;
    return 1;
}
static int by_value(const void *a, const void *b) { double x = *(const double *)a, y = *(const double *)b; return (x > y) - (x < y); }

static void property(unsigned type, const char *name, size_t bytes)
{
    uint64_t v = 0;
    struct kgsl_device_getproperty p = {.type = type, .value = &v, .sizebytes = bytes};
    if (ioctl(kgsl, IOCTL_KGSL_DEVICE_GETPROPERTY, &p)) printf("INFO %s: %s\n", name, strerror(errno));
    else printf("INFO %s: %#llx\n", name, (unsigned long long)v);
}

static int snooping(void)
{
    uint32_t w[6 * 16], n = 0, wrong = 0;
    for (uint32_t round = 1; round <= 8; round++) {
        for (uint32_t i = n = 0; i < 16; i++) {
            uint64_t a = (uintptr_t)(at(From) + i * 16), b = (uintptr_t)(at(To) + i * 16);
            const uint32_t one[] = {packet(0x73, 5), 0, (uint32_t)b, b >> 32, (uint32_t)a, a >> 32};
            memcpy(w + n, one, sizeof one);
            n += 6;
        }
        struct yg_ib ib = words(w, n);
        volatile uint32_t *from = at(From), *to = at(To);
        for (uint32_t i = 0; i < 16; i++) { from[i * 16] = round * 0x01010101u + i; (void)to[i * 16]; }
        if (submit(1, &ib) || !finish(1, 2000)) return -1;
        for (uint32_t i = 0; i < 16; i++) wrong += to[i * 16] != round * 0x01010101u + i;
    }
    return wrong;
}

int main(int argc, char **argv)
{
    int hang = 0;
    const char *path = "/dev/kgsl-3d0";
    setvbuf(stdout, NULL, _IOLBF, 0);
    for (int i = 1; i < argc; i++) if (!strcmp(argv[i], "--hang")) hang = 1; else path = argv[i];
    if (!access("/sys/module/xnu", F_OK)) { fprintf(stderr, "macOS runs\n"); return 2; }
    kgsl = open(path, O_RDWR | O_CLOEXEC);
    memory = memfd_create("probe", MFD_CLOEXEC);
    if (kgsl < 0 || memory < 0 || ftruncate(memory, (uint64_t)Used * PAGES)) { perror(path); return 2; }
    struct kgsl_devinfo info = {0};
    struct kgsl_device_getproperty p = {.type = KGSL_PROP_DEVICE_INFO, .value = &info, .sizebytes = sizeof info};
    if (ioctl(kgsl, IOCTL_KGSL_DEVICE_GETPROPERTY, &p)) { perror("device info"); return 2; }
    printf("INFO chip %08x, tile memory %zu\n", info.chip_id, (size_t)info.gmem_sizebytes);
    result(info.chip_id == 0x07030002, "the chip a730.patch is for");
    property(KGSL_PROP_UCHE_GMEM_VADDR, "tile memory at", 8);
    property(KGSL_PROP_UCHE_TRAP_BASE, "trap base", 8);
    property(KGSL_PROP_HIGHEST_BANK_BIT, "highest bank bit", 4);
    property(KGSL_PROP_UBWC_MODE, "UBWC", 4);

    void *window = mmap((void *)WINDOW, 0x3000000000ull, PROT_NONE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_NORESERVE | MAP_FIXED_NOREPLACE, -1, 0);
    result(window == (void *)WINDOW, "192 GiB of addresses are free in a process");
    if (window != (void *)WINDOW) return 1;
    shared = mmap(NULL, sizeof *shared, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0);
    const struct yg_ops ops = {NULL, kgsl_ioctl, place, clear, submitted, answered};
    int e = yg_open(&host, &ops, shared, WINDOW, 0x3000000000ull);
    result(!e, "four contexts, the desktop's first");
    if (e) { printf("INFO %s\n", strerror(-e)); return 1; }

    e = map(Numbers, 1, 0, 0);
    if (!e) e = map(Packets, 1, 0, 0);
    result(!e, "memory at an address we choose");
    if (e) { printf("INFO %s\n", strerror(-e)); return 1; }
    e = map(From, 1, YgCached, 0);
    if (!e) e = map(To, 1, YgCached, 0);
    result(!e, "KGSL keeps the flag for snooping"); // -EOPNOTSUPP: it dropped it
    if (e) { printf("INFO %s\n", strerror(-e)); return 1; }
    result(!map(Many, 1024, YgCached, 1), "1024 pages in no order");

    e = submit(0, NULL);
    result(!e && finish(0, 3000), "a job writes its number");
    if (failed) { printf("INFO submit %s, number %u of %u\n", strerror(-e), done(0), seq[0]); return 1; }
    e = 1;
    for (unsigned r = 0; r < YgRings; r++) e &= !submit(r, NULL) && finish(r, 2000);
    result(e, "all four rings");
    e = snooping();
    result(e == 0, "the GPU and the CPU see each other's writes");
    if (e) printf("INFO %d of 128 words were old\n", e);

    // The last page of the many, through its address.
    uint32_t *far = at(Many) + 1023 * 1024 + 7;
    const uint32_t w[] = {packet(0x73, 5), 0, (uint32_t)(uintptr_t)far, (uintptr_t)far >> 32, (uint32_t)(uintptr_t)at(From), (uintptr_t)at(From) >> 32};
    at(From)[0] = 0x600df00d;
    struct yg_ib ib = words(w, 6);
    result(!submit(1, &ib) && finish(1, 2000) && *far == 0x600df00d, "pages that lie apart are one range");

    uint32_t clock[7] = {packet(0x17, 1), 1u | 1u << 31, packet(0x26, 0), packet(0x46, 3), 0x31 | 1u << 27 | 3u << 20, (uint32_t)(uintptr_t)(at(Numbers) + 256),
                         (uintptr_t)(at(Numbers) + 256) >> 32};
    // The counter the packets read is in the part of the GPU that KGSL switches
    // off when there is nothing to do. KGSL itself reads another one, in the GMU.
    // Three times without a pause, then after the GPU slept: whether it goes on.
    enum { Reads = 5 };
    uint64_t count[Reads] = {0}, when[Reads] = {0};
    int reads = 0;
    for (; reads < Reads; reads++) {
        if (reads >= 3) usleep(400000);
        else for (uint64_t until = now_ns() + 20000000; reads && now_ns() < until;)
            if (submit(1, NULL) || !finish(1, 2000)) break; // busy: it stays on
        ib = words(clock, 7);
        if (submit(0, &ib) || !finish(0, 2000)) break;
        when[reads] = now_ns();
        pull(at(Numbers) + 256);
        memcpy(&count[reads], at(Numbers) + 256, 8);
    }
    int steady = reads == Reads, slept = 1;
    for (int i = 1; i < reads; i++) {
        const double mhz = (double)(int64_t)(count[i] - count[i - 1]) * 1000.0 / (when[i] - when[i - 1]);
        printf("INFO counter %s: %llu to %llu in %.3f ms, %.2f MHz\n", i < 3 ? "in use" : "after a sleep", (unsigned long long)count[i - 1],
               (unsigned long long)count[i], (when[i] - when[i - 1]) / 1e6, mhz);
        if (i < 3) steady &= mhz > 18.5 && mhz < 20;
        else slept &= mhz > 18.5 && mhz < 20;
    }
    result(steady, "the counter is the 19.2 MHz one");
    result(slept, "the counter goes on while the GPU sleeps"); // without, GPU times need a new zero after each sleep

    enum { Rounds = 500 };
    static double spin[Rounds], woken[Rounds];
    int good = 1;
    for (int i = 0; i < Rounds && good; i++) {
        uint64_t t = now_ns();
        good &= !submit(0, NULL) && finish(0, 2000);
        spin[i] = (now_ns() - t) / 1000.0;
    }
    for (int i = 0; i < Rounds && good; i++) {
        struct kgsl_timestamp_event_fence out = {.fence_fd = -1};
        uint64_t t = now_ns();
        good &= !submit(0, NULL);
        struct kgsl_timestamp_event ev = {.type = KGSL_TIMESTAMP_EVENT_FENCE, .timestamp = seq[0], .context_id = host.contexts[0], .priv = &out, .len = sizeof out};
        good &= !ioctl(kgsl, IOCTL_KGSL_TIMESTAMP_EVENT, &ev);
        struct pollfd f = {out.fence_fd, POLLIN, 0};
        good &= poll(&f, 1, 2000) == 1;
        woken[i] = (now_ns() - t) / 1000.0;
        close(out.fence_fd);
        good &= done(0) == seq[0]; // the number is there when KGSL says so
    }
    result(good, "a fence signals behind the job's number");
    qsort(spin, Rounds, sizeof *spin, by_value);
    qsort(woken, Rounds, sizeof *woken, by_value);
    printf("INFO an empty job: %.0f us looked for, %.0f us woken for (medians), %.0f us for the slowest hundredth\n", spin[Rounds / 2], woken[Rounds / 2], woken[Rounds * 99 / 100]);

    if (hang && !failed) {
        // A poll for a value that never comes: CP_WAIT_REG_MEM on memory.
        const uint64_t never = (uintptr_t)(at(Numbers) + 512);
        const uint32_t w2[] = {packet(0x3c, 6), 0x13, (uint32_t)never, never >> 32, 1, 0xffffffff, 16};
        ib = words(w2, 7);
        const uint32_t before = done(2);
        e = submit(2, &ib);
        int other = !submit(3, NULL);
        uint64_t until = now_ns() + 20000000000ull;
        while (now_ns() < until && shared->retired[2] != seq[2]) { usleep(50000); yg_look(&host); }
        printf("INFO KGSL says %u, the number is %u, %s\n", shared->retired[2], done(2), strerror(-e));
        result(shared->retired[2] == seq[2] && done(2) == before, "a killed job is told from a finished one");
        result(other && finish(3, 5000), "the other rings go on");
        e = send((struct yg_record){.op = YgReset}, NULL, 0);
        for (unsigned r = 0; r < YgRings; r++) { seq[r] = 0; at(Numbers)[r * 16] = 0; push(at(Numbers) + r * 16); }
        result(!e && !submit(2, NULL) && finish(2, 3000), "new contexts work after it");
    }
    e = send((struct yg_record){.op = YgUnmap, .iova = WINDOW + Many * (uint64_t)PAGES, .length = 1024 * PAGES}, NULL, 0);
    result(!e && host.count == 4, "memory comes back");
    yg_shut(&host);
    printf("%s, %d failed\n", failed ? "NOT USABLE" : "USABLE", failed);
    return failed != 0;
}
