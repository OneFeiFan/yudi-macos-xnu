// SPDX-License-Identifier: GPL-3.0-or-later
// What macOS plays, from the memory that kexts/XnuShm shares, to standard
// output. Its CoreAudio driver writes a ring of stereo S16 frames at 48 kHz and
// never waits for a reader (xnu-sound.h of AFK-surf/xnulinux).
//
//   yudi-sound [--gain DB] [--quad] [--device PATH]
//
// --quad: four channels of 24 bits in 32, what the tablet's speaker back end
// TDM-LPAIF-RX-TERTIARY-VIRT-0 takes. Its slots are bottom left, bottom right,
// top left and top right, as the amplifiers' ASPRX1 slots in the stock
// mixer_paths_waipio_mtp.xml say. Each feeds a woofer and a tweeter.
//
// Quiet unless told otherwise, never above the source, and every start fades
// in: a wrong route or format must not reach a speaker at full level.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <math.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <unistd.h>

enum { BYTES = 65536, MAGIC = 0x31444e53, WRITTEN = 8, RUNS = 16, RING = 4096, CAPACITY = 8192, BURST = 480, FADE = 9600 };
static const uint8_t *map;
static volatile sig_atomic_t ending;
static void end(int s) { (void)s; ending = 1; }
static uint32_t magic(void) { return __atomic_load_n((const uint32_t *)map, __ATOMIC_ACQUIRE); }
static uint64_t load(unsigned at) { return __atomic_load_n((const uint64_t *)(map + at), __ATOMIC_ACQUIRE); }

static int put(const void *data, size_t n)
{
    for (size_t done = 0; done < n;) {
        ssize_t k = write(1, (const char *)data + done, n - done);
        if (k < 0 && errno == EINTR && !ending) continue;
        if (k <= 0) return -1;
        done += (size_t)k;
    }
    return 0;
}

int main(int argc, char **argv)
{
    const char *path = "/dev/xnu-shm";
    double gain = -40;
    int quad = 0;
    for (int i = 1; i < argc; i++) {
        char *rest = "x";
        if (!strcmp(argv[i], "--quad")) quad = 1;
        else if (!strcmp(argv[i], "--device") && i + 1 < argc) path = argv[++i];
        else if (!strcmp(argv[i], "--gain") && i + 1 < argc && (gain = strtod(argv[++i], &rest), !*rest) && gain <= 0 && gain >= -96) continue;
        else { fprintf(stderr, "usage: yudi-sound [--gain DB, -96 to 0] [--quad] [--device PATH]\n"); return 2; }
    }
    struct sigaction stop = {.sa_handler = end};
    sigaction(SIGTERM, &stop, NULL);
    sigaction(SIGINT, &stop, NULL);
    signal(SIGPIPE, SIG_IGN);

    // The device maps shared only, which Linux keeps for files open for writing.
    // The mapping itself is read-only.
    const int fd = open(path, O_RDWR | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) { perror(path); return 1; }
    if (lseek(fd, 0, SEEK_END) != BYTES) { fprintf(stderr, "yudi-sound: unexpected size\n"); return 1; }
    map = mmap(NULL, BYTES, PROT_READ, MAP_SHARED, fd, 0);
    if (map == MAP_FAILED) { perror("mmap"); return 1; }

    const double level = gain <= -96 ? 0 : pow(10, gain / 20);
    uint64_t taken = 0, runs = 0, played = 0, lost = 0, starts = 0;
    uint32_t fade = 0;
    int live = 0, status = 0;
    struct pollfd p = {fd, 0, 0};
    while (!ending) {
        // Only the end of macOS wakes this. Otherwise look every 2 ms.
        if (poll(&p, 1, 2) > 0 && p.revents & (POLLHUP | POLLERR | POLLNVAL)) break;
        if (magic() != MAGIC) { live = 0; continue; }
        const uint64_t now = load(RUNS), written = load(WRITTEN);
        if (!live || now != runs || written < taken || written - taken > CAPACITY) {
            if (live && now == runs && written > taken) lost += written - taken;   // lapped
            taken = written;
            if (!live || now != runs) { fade = 0; ++starts; }
            runs = now;
            live = 1;
            continue;
        }
        while (taken < written && !ending) {
            int16_t in[BURST][2];
            int32_t out4[BURST][4];
            int16_t out2[BURST][2];
            const uint32_t n = written - taken > BURST ? BURST : (uint32_t)(written - taken);
            for (uint32_t i = 0; i < n; i++) memcpy(in[i], map + RING + (taken + i) % CAPACITY * 4, 4);
            // The writer does not wait. Check that it has not come round.
            __atomic_thread_fence(__ATOMIC_ACQUIRE);
            if (load(RUNS) != runs || load(WRITTEN) - taken > CAPACITY) break;
            for (uint32_t i = 0; i < n; i++) {
                const double g = level * fade / FADE;
                if (fade < FADE) ++fade;
                for (int c = 0; c < 2; c++) {
                    out2[i][c] = (int16_t)lrint(in[i][c] * g);
                    out4[i][c] = out4[i][c + 2] = (int32_t)lrint(in[i][c] * 256.0 * g);
                }
            }
            if (put(quad ? (void *)out4 : (void *)out2, n * (quad ? 16u : 4u))) {
                if (!ending) { perror("yudi-sound: output"); status = 1; }
                goto done;
            }
            taken += n;
            played += n;
        }
    }
done:
    fprintf(stderr, "YUDI_SOUND played=%llu lost=%llu starts=%llu gain=%.0f quad=%d\n", (unsigned long long)played,
            (unsigned long long)lost, (unsigned long long)starts, gain, quad);
    return status;
}
