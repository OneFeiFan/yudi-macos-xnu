// SPDX-License-Identifier: MIT
// Query only the already-selected descriptor, after the authenticated GET.
// No host or guest file paths, disk sizes or credentials on the wire.
#pragma once
#include <sys/statvfs.h>
#include "threshold.h"

static int same_volume(uint64_t device);
static bool ask_space;
static unsigned reading;

static bool sample_space(int file) {
    struct stat st;
    struct statvfs fs;
    int64_t start=now();
    if (start==INT64_MAX || !wait_io(-1,0)) return false;
    if (fstat(file,&st) || !S_ISREG(st.st_mode) || !st.st_dev) return true;
    int match=same_volume(st.st_dev);
    if (match<0) return false;
    if (match==1 && !fstatvfs(file,&fs)) {
        int64_t stop=now();
        if (stop>=start && stop-start<=1000) reading=ys_level(&fs);
    }
    return wait_io(-1,0);
}
