// SPDX-License-Identifier: MIT
// Release cached file pages of the exact idle REC work image. No file writes.
#define _GNU_SOURCE
#define _FILE_OFFSET_BITS 64
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/statfs.h>
#include <linux/magic.h>
#include <unistd.h>

static int release_pages(int fd, uint64_t inode, uint64_t bytes) {
    struct stat st, end;
    struct statfs fs;
    if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != geteuid() ||
        st.st_nlink != 1 || st.st_ino != inode || st.st_size <= 0 ||
        (uint64_t)st.st_size != bytes || (st.st_mode & 0077) ||
        fstatfs(fd, &fs) || (fs.f_type != EXT4_SUPER_MAGIC && fs.f_type != F2FS_SUPER_MAGIC))
        return 3;
    if (flock(fd, LOCK_EX | LOCK_NB)) return 4;
    int rc = posix_fadvise(fd, 0, st.st_size, POSIX_FADV_DONTNEED);
    if (fstat(fd, &end) || st.st_size != end.st_size || st.st_mtim.tv_sec != end.st_mtim.tv_sec ||
        st.st_mtim.tv_nsec != end.st_mtim.tv_nsec || end.st_nlink != 1) return 5;
    printf("REC_IDLE_CACHE advice_rc=%d bytes=%" PRIu64 " metadata_stable=1\n", rc, bytes);
    return rc ? 6 : 0;
}

static bool absent(const char *path) {
    struct stat st;
    return lstat(path, &st) != 0 && errno == ENOENT;
}

static bool safe_name(const char *path) {
#ifdef YUDI_REC_INCIDENT
    /* Separate operator binary for the verified, inactive fault copy only.
     * Never broaden the regular work-image path accepted by release-idle. */
    const char base[] = "/data/local/tmp/.fki-extents-";
    if (strncmp(path, base, sizeof(base)-1)) return false;
    const char *tag = path + sizeof(base)-1;
    if (strspn(tag, "0123456789abcdef") != 8 || tag[8] != '-' ||
        strspn(tag+9, "0123456789") != 4 || strncmp(tag+13, "/incident-", 10)) return false;
    const char *owner = tag+23;
    size_t n = strspn(owner, "0123456789");
    return n > 0 && n <= 10 && owner[0] != '0' && !strcmp(owner+n, "/work.img");
#else
    const char prefix[] = "/data/local/tmp/yudi-kit-";
    if (strncmp(path, prefix, sizeof(prefix)-1)) return false;
    const char *key = path + sizeof(prefix)-1;
    return strspn(key, "0123456789abcdef") == 20 && !strcmp(key+20, "/work.img");
#endif
}

int main(int argc, char **argv) {
    char resolved[PATH_MAX];
    if (argc != 4 || geteuid() || !safe_name(argv[1]) ||
        !realpath(argv[1], resolved) || strcmp(resolved, argv[1])) return 2;
    for (int i=2; i<=3; ++i)
        if (argv[i][0] == '0' || !*argv[i] || strlen(argv[i]) > 19 ||
            strspn(argv[i], "0123456789") != strlen(argv[i])) return 2;
    int lock = open("/data/adb/yudi-macos/.select.lock", O_CLOEXEC | O_NOFOLLOW | O_RDONLY);
    if (lock < 0 || flock(lock, LOCK_EX | LOCK_NB) || !absent("/sys/module/xnu") ||
        !absent("/sys/module/yudi_scanout") || !absent("/sys/module/yudi_dma16") ||
        !absent("/tmp/yudi-recovery-live") || !absent("/data/adb/yudi-macos/.upgrade-pending") ||
        !absent("/data/adb/yudi-macos/.fox-next")) return 7;
    int fd = open(resolved, O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK | O_NOATIME | O_RDONLY);
    if (fd < 0) return 3;
    int rc = release_pages(fd, strtoull(argv[2], NULL, 10), strtoull(argv[3], NULL, 10));
    close(fd);
    close(lock);
    return rc;
}
