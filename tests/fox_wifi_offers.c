// SPDX-License-Identifier: MIT
// Link the real one-shot entry to a synthetic, inherited datagram pair only.
// Do not stat real REC paths, bind an endpoint or contact any backend.
#define _GNU_SOURCE
#include <assert.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

uid_t __wrap_geteuid(void) { return 0; }
int __wrap_lstat(const char *path, struct stat *st)
{
    *st=(struct stat){.st_mode=S_IFDIR|0700};
    if (!strcmp(path,"/tmp/yudi-wifi")) {
        if (getenv("TEST_UNSAFE")) st->st_mode|=0077;
    } else if (!strcmp(path,"/tmp/yudi-wifi/ctrl/wlan0")) st->st_mode=S_IFSOCK|0700;
    else assert(!strcmp(path,"/tmp/yudi-wifi/ctrl"));
    return 0;
}

int __wrap_bind(int fd,const struct sockaddr *addr,socklen_t length)
{
    assert(fd>=0 && addr->sa_family==AF_UNIX);
    assert(length==offsetof(struct sockaddr_un,sun_path));
    return 0;
}

int __wrap_connect(int fd,const struct sockaddr *addr,socklen_t length)
{
    const struct sockaddr_un *un=(const struct sockaddr_un *)addr;
    assert(length==sizeof(*un) && un->sun_family==AF_UNIX);
    assert(!strcmp(un->sun_path,"/tmp/yudi-wifi/ctrl/wlan0"));
    const char *fake=getenv("TEST_DGRAM");
    assert(fake && atoi(fake)>2);
    assert(dup2(atoi(fake),fd)==fd);
    return 0;
}
