// SPDX-License-Identifier: GPL-2.0-or-later
// Snapshot one tightly packed yudi scanout. Never write to the shared buffer.
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/dma-buf.h>
#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/syscall.h>
#include <unistd.h>

#define MAX_FRAME (64u * 1024u * 1024u)

static int number(const char *s) {
    if (!s || !*s || strspn(s, "0123456789") != strlen(s)) return -1;
    errno = 0;
    unsigned long v = strtoul(s, NULL, 10);
    return errno || v > INT_MAX ? -1 : (int)v;
}

// Separate recovery-only build. Never accept generic system allocations from
// an Android bridge. The two scanout buffers use the geometry in boot-native/kms.h.
#ifdef YUDI_RECOVERY_SCANOUT
#define EXPORTER "system"
static size_t frame_bytes(char *cmd, size_t len) {
    static const char start[] = "/data/adb/yudi-native/releases/kit-";
    static const char end[] = "/rec/yudi-native-display\0/tmp/yudi-recovery-live/display.sock";
    const size_t head = sizeof start - 1;
    if (len != head + 16 + sizeof end || memcmp(cmd, start, head) ||
        memcmp(cmd + head + 16, end, sizeof end) ||
        strspn(cmd + head, "0123456789abcdef") != 16) return 0;
    return (2880u * 4 * ((1800u + 63) & ~63u) + 65535) & ~65535u;
}
#else
#define EXPORTER "yudi-dma16"
// Accept the kit's bridge both directly and through the bundled glibc loader.
static size_t frame_bytes(char *cmd, size_t len) {
    if (!len || cmd[len - 1]) return 0;
    const char *a[9];
    size_t n = 0;
    for (size_t i = 0; i < len; i += strlen(cmd + i) + 1) {
        if (n == sizeof a / sizeof a[0]) return 0;
        a[n++] = cmd + i;
    }
    int k = (n == 9 && !strcmp(a[1], "--library-path")) ? 3 : 0;
    if (n != (size_t)k + 6) return 0;
    const char *name = strrchr(a[k], '/');
    if (strcmp(name ? name + 1 : a[k], "display-bridge") ||
        strcmp(a[k + 1], "/tmp/yudi-recovery-live/display.sock")) return 0;
    int w = number(a[k + 3]), h = number(a[k + 4]);
    if (w <= 0 || h <= 0 || (uint64_t)w * h > MAX_FRAME / 4) return 0;
    return (size_t)w * h * 4;
}

#endif

static int matches(FILE *f, size_t bytes) {
    char line[512];
    int size = 0, exporter = 0;
    while (fgets(line, sizeof line, f)) {
        char *end = strchr(line, '\n');
        if (!end) return 0;
        *end = 0;
        if (!strncmp(line, "size:", 5)) {
            if (number(line + 5 + strspn(line + 5, " \t")) != (int)bytes) return 0;
            size++;
        } else if (!strncmp(line, "exp_name:", 9)) {
            if (strcmp(line + 9 + strspn(line + 9, " \t"), EXPORTER)) return 0;
            exporter++;
        }
    }
    return !ferror(f) && size == 1 && exporter == 1;
}

static int sync_read(int fd, uint64_t phase) {
    struct dma_buf_sync request = { .flags = DMA_BUF_SYNC_READ | phase };
    int rc;
    do rc = ioctl(fd, DMA_BUF_IOCTL_SYNC, &request);
    while (rc < 0 && (errno == EINTR || errno == EAGAIN));
    return rc;
}

static int snapshot(int fd, size_t bytes) {
    // Wait for any implicit writer. DMA_BUF_IOCTL_SYNC handles CPU cache
    // visibility only. The collector records serials on both sides of the read.
    struct pollfd pfd = { .fd = fd, .events = POLLIN };
    int ready = poll(&pfd, 1, 1200);
    if (!ready) errno = ETIMEDOUT;
    if (ready < 1) return -1;
    if (!(pfd.revents & POLLIN) || (pfd.revents & (POLLERR|POLLHUP|POLLNVAL))) {
        errno = EIO;
        return -1;
    }
    void *map = mmap(NULL, bytes, PROT_READ, MAP_SHARED, fd, 0);
    if (map == MAP_FAILED) return -1;
    unsigned char *buf = malloc(bytes);
    int rc = -1;
    if (buf && !sync_read(fd, DMA_BUF_SYNC_START)) {
        memcpy(buf, map, bytes);
        rc = sync_read(fd, DMA_BUF_SYNC_END);
    }
    int saved = errno;
    munmap(map, bytes);
    if (rc == 0) {
        for (size_t pos = 0; pos < bytes;) {
            ssize_t n = write(STDOUT_FILENO, buf + pos, bytes - pos);
            if (n == -1 && errno == EINTR) continue;
            if (n <= 0) { saved = n ? errno : EIO; rc = -1; break; }
            pos += (size_t)n;
        }
    }
    free(buf);
    errno = saved;
    return rc;
}

static int sample(int pid, int slot) {
    char path[96], cmd[8192];
    int owner = (int)syscall(SYS_pidfd_open, pid, 0);
    if (owner < 0) return -1;
    snprintf(path, sizeof path, "/proc/%d/cmdline", pid);
    FILE *f = fopen(path, "re");
    if (!f) return -1;
    size_t n = fread(cmd, 1, sizeof cmd, f);
    size_t bytes = !ferror(f) && n < sizeof cmd ? frame_bytes(cmd, n) : 0;
    fclose(f);
    if (!bytes) { errno = EINVAL; return -1; }
    snprintf(path, sizeof path, "/proc/%d/fdinfo/%d", pid, slot);
    f = fopen(path, "re");
    if (!f) return -1;
    int ok = matches(f, bytes);
    fclose(f);
    if (!ok) { errno = EINVAL; return -1; }
    int fd = (int)syscall(SYS_pidfd_getfd, owner, slot, 0);
    if (fd < 0) return -1;
    close(owner);
    // Recheck the duplicate itself in case the bridge reused its slot.
    snprintf(path, sizeof path, "/proc/self/fdinfo/%d", fd);
    f = fopen(path, "re");
    if (!f) return -1;
    ok = matches(f, bytes);
    fclose(f);
    struct stat st;
    if (!ok || fstat(fd, &st) || st.st_size != (off_t)bytes) { errno = EINVAL; return -1; }
    return snapshot(fd, bytes);
}

int main(int argc, char **argv) {
    if (argc != 3 || number(argv[1]) < 2 || number(argv[2]) < 0) {
        fprintf(stderr, "usage: read-display-dmabuf DISPLAY_PID FD > frame.bgra\n");
        return 2;
    }
    signal(SIGPIPE, SIG_IGN);
    if (sample(number(argv[1]), number(argv[2])) == 0) return 0;
    perror("yudi display sample");
    return 1;
}
