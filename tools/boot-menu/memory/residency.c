// SPDX-License-Identifier: MIT
// Offline and live residency diagnostic. Never read the disk image's contents.
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <fcntl.h>
#include <inttypes.h>
#include <stdio.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

int main(int argc, char **argv) {
    struct stat before, after;
    struct timespec ts;
    long page = sysconf(_SC_PAGESIZE);
    if (argc != 2 || page < 4096 || page > 65536 || page % 1024) return 2;
    int fd = open(argv[1], O_CLOEXEC | O_NONBLOCK | O_NOFOLLOW | O_NOATIME | O_RDONLY);
    if (fd < 0 || fstat(fd, &before) || !S_ISREG(before.st_mode) ||
        before.st_uid != geteuid() || before.st_nlink != 1 ||
        before.st_size <= 0 || before.st_size > (512LL << 30)) return 3;
    uint64_t present = 0;
    unsigned char vec[16384];
    for (off_t off = 0; off < before.st_size;) {
        size_t bytes = page * sizeof(vec);
        if ((off_t)bytes > before.st_size - off) bytes = before.st_size - off;
        void *addr = mmap(NULL, bytes, PROT_NONE, MAP_PRIVATE, fd, off);
        if (addr == MAP_FAILED || mincore(addr, bytes, vec) || munmap(addr, bytes)) return 4;
        for (size_t i = 0; i < (bytes + page - 1) / page; i++) present += vec[i] & 1;
        off += bytes;
    }
    if (fstat(fd, &after) || before.st_size != after.st_size || after.st_nlink != 1 ||
        close(fd) || clock_gettime(CLOCK_BOOTTIME, &ts)) return 5;
    printf("REC_FILE_CACHE boot_ms=%" PRId64 " page_bytes=%ld size_bytes=%" PRId64
           " resident_kib=%" PRIu64 " changed=%d\n",
           (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000, page, (int64_t)before.st_size,
           present * (page / 1024), before.st_mtim.tv_sec != after.st_mtim.tv_sec ||
           before.st_mtim.tv_nsec != after.st_mtim.tv_nsec);
    return 0;
}
