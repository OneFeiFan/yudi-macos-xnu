// SPDX-License-Identifier: MIT
// Observe firmware access on the first REC launch. No payloads, addresses,
// access mode changes, driver instrumentation or persistent device state.
#define _GNU_SOURCE
#include <sys/inotify.h>
#include <sys/stat.h>
#include <poll.h>
#include <stdio.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>
#include <time.h>
#include <errno.h>
#include <fcntl.h>

#define TARGET "/lib/firmware/wlan/qca_cld/qca6490"
#define FILE_NAME "wlan_mac.bin"
#define MODULE "/sys/module/qca6490"
static int64_t ms(void)
{
    struct timespec t;
    if (clock_gettime(CLOCK_BOOTTIME,&t)) return -1;
    return (int64_t)t.tv_sec*1000 + t.tv_nsec/1000000;
}
int main(void)
{
    if (!access(MODULE,F_OK) || !access(TARGET,F_OK)) return 2;
    int fd=inotify_init1(IN_CLOEXEC|IN_NONBLOCK);
    if (fd<0) return 3;
    setbuf(stdout,NULL);
    puts("YUDI_BOARD_OBSERVER_READY");
    int64_t start=ms(), end=start+120000;
    while (access(TARGET,F_OK)) {
        if (ms()>=end || errno!=ENOENT) return 4;
        usleep(2000);
    }
    unsigned flags=IN_ACCESS|IN_CLOSE_NOWRITE|IN_CLOSE_WRITE|IN_CREATE|IN_OPEN|IN_MOVED_TO;
    int wd=inotify_add_watch(fd,TARGET,flags|IN_ONLYDIR|IN_DONT_FOLLOW);
    if (wd<0) return 5;
    printf("watch_ms=%lld\n",(long long)ms());
    end=ms()+30000;
    int mod=0, ready=0;
    while (ms()<end) {
        if (!mod && !access(MODULE,F_OK)) {
            printf("module_ms=%lld\n",(long long)ms());
            mod=1;
        }
        if (!ready && !access("/sys/class/net/wlan0",F_OK)) {
            printf("interface_ms=%lld\n",(long long)ms());
            ready=1;
            end=ms()+2000;
        }
        struct pollfd p={.fd=fd,.events=POLLIN};
        int r=poll(&p,1,10);
        if (r<0 && errno==EINTR) continue;
        if (r<0 || (p.revents & ~POLLIN)) return 6;
        if (!r) continue;
        char buf[4096] __attribute__((aligned(__alignof__(struct inotify_event))));
        ssize_t n=read(fd,buf,sizeof buf);
        if (n<=0) return 7;
        for (ssize_t k=0;k<n;) {
            const struct inotify_event *e=(void *)(buf+k);
            if (e->mask & (IN_Q_OVERFLOW|IN_IGNORED)) return 8;
            if (e->len && (!strcmp(e->name,FILE_NAME) || !strcmp(e->name,"WCNSS_qcom_cfg.ini")))
                printf("t_ms=%lld file=%s mask=0x%x module=%d\n",(long long)ms(),
                       !strcmp(e->name,FILE_NAME)?"board":"ini",e->mask,!access(MODULE,F_OK));
            k+=sizeof(*e)+e->len;
        }
    }
    close(fd);
    puts("YUDI_BOARD_OBSERVER_DONE");
    return ready?0:9;
}
