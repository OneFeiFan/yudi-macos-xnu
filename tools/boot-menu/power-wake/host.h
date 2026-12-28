// SPDX-License-Identifier: MIT
#pragma once
#include "wire.h"
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include "bridge-keyboard.h"

#ifndef YP_REPLAY
#define YP_SUPPLY "/sys/class/power_supply/"
#endif

// Read only fixed numeric/status attributes. Never pull serials or a full uevent.
static int yp_text(const char *path,char text[32])
{
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if (fd<0) return 0;
    ssize_t n=read(fd,text,32);
    close(fd);
    if (n<2 || n>=32 || text[n-1]!='\n' || memchr(text,0,n)) return 0;
    text[n-1]=0;
    return 1;
}

static unsigned yp_uint(const char *path)
{
    char s[32];
    if (!yp_text(path,s) || strlen(s)>9) return UINT32_MAX;
    unsigned n=0;
    for (char *p=s;*p;p++) {
        if (*p<'0' || *p>'9') return UINT32_MAX;
        n=n*10+(*p-'0');
    }
    return n;
}

static unsigned yp_bool(const char *path)
{
    unsigned n=yp_uint(path);
    return n<=1 ? n+1 : (unsigned)YP_NONE;
}

static unsigned yp_status(void)
{
    char s[32];
    if (!yp_text(YP_SUPPLY "battery/status",s)) return 0;
    if (!strcmp(s,"Charging")) return YP_CHARGING;
    if (!strcmp(s,"Discharging")) return YP_DRAINING;
    if (!strcmp(s,"Not charging")) return YP_NOT_CHARGING;
    if (!strcmp(s,"Full")) return YP_FULL;
    return 0;
}

static struct yp_sample yp_measure(void)
{
    struct yp_sample s={.flags=YP_UNKNOWN_PERCENT};
    unsigned status=yp_status();
    unsigned installed=yp_bool(YP_SUPPLY "battery/present");
    unsigned online=yp_bool(YP_SUPPLY "usb/online");
    unsigned percent=yp_uint(YP_SUPPLY "battery/capacity");
    unsigned current=yp_uint(YP_SUPPLY "battery/charge_now");
    unsigned full=yp_uint(YP_SUPPLY "battery/charge_full");
    if (status!=yp_status() || installed!=yp_bool(YP_SUPPLY "battery/present") ||
        online!=yp_bool(YP_SUPPLY "usb/online")) return s;
    if (installed==YP_NO) {
        status=0;
        percent=YP_UNKNOWN_PERCENT;
    }
    s.flags=(percent<=100?percent:(unsigned)YP_UNKNOWN_PERCENT)|(status<<7)|(installed<<10)|(online<<12);
    // Both are documented microamp-hours. CHARGE_COUNTER is not a capacity.
    if (current<=full && full>=1000 && full<65535000 && installed==YP_YES &&
        (!current || current>=1000))
        s.mah=(current/1000u)|((full/1000u)<<16);
    return s;
}

static int yp_stamp(struct yp_sample *s,uint64_t boot_ms,uint64_t mono_ms,
                    uint64_t utc_s,uint64_t read_ms,uint64_t *last_gap)
{
    if (boot_ms<mono_ms || boot_ms<1000 || !utc_s || utc_s>UINT32_MAX ||
        boot_ms/1000>UINT32_MAX) return 0;
    uint64_t gap=boot_ms-mono_ms;
    if (read_ms>1000) { s->mah=0; s->flags=YP_UNKNOWN_PERCENT; }
    if (*last_gap!=UINT64_MAX && gap>*last_gap+2000) s->flags|=YP_WAKE;
    *last_gap=gap;
    s->boot_s=(uint32_t)(boot_ms/1000);
    s->utc_s=(uint32_t)utc_s;
    return yp_coherent(*s);
}

#ifndef YP_REPLAY
// Never expose a blocking fuel-gauge read or a second writer to the compositor.
// The one-slot handoff overwrites an undelivered reading after suspend.
static struct {
    pthread_mutex_t lock;
    struct yp_sample sample;
    unsigned pending;
    uint16_t sequence;
} yp_latest={.lock=PTHREAD_MUTEX_INITIALIZER};

static uint64_t yp_ms(struct timespec t)
{
    return (uint64_t)t.tv_sec*1000+t.tv_nsec/1000000;
}

static void *yp_sample_loop(void *unused)
{
    (void)unused;
    uint64_t last=UINT64_MAX;
    for (;;) {
        struct timespec before,mono,boot,utc;
        if (clock_gettime(CLOCK_BOOTTIME,&before)) break;
        struct yp_sample s=yp_measure();
        if (clock_gettime(CLOCK_MONOTONIC,&mono) || clock_gettime(CLOCK_BOOTTIME,&boot) ||
            clock_gettime(CLOCK_REALTIME,&utc)) break;
        if (yp_stamp(&s,yp_ms(boot),yp_ms(mono),utc.tv_sec,yp_ms(boot)-yp_ms(before),&last)) {
            pthread_mutex_lock(&yp_latest.lock);
            yp_latest.sample=s;
            __atomic_store_n(&yp_latest.pending,1,__ATOMIC_RELEASE);
            pthread_mutex_unlock(&yp_latest.lock);
        }
        boot.tv_sec+=YP_SECONDS;
        int rc;
        do rc=clock_nanosleep(CLOCK_BOOTTIME,TIMER_ABSTIME,&boot,NULL); while (rc==EINTR);
        if (rc) break;
    }
    return NULL;
}

static int yp_start(void)
{
    pthread_t worker;
    pthread_attr_t attr;
    if (pthread_attr_init(&attr)) return -1;
    int rc=pthread_attr_setdetachstate(&attr,PTHREAD_CREATE_DETACHED) ||
        pthread_attr_setstacksize(&attr,128*1024) ||
        pthread_create(&worker,&attr,yp_sample_loop,NULL);
    pthread_attr_destroy(&attr);
    return rc;
}

static void yp_drain(struct bridge_keyboard *k,int fd)
{
    if (fd<0 || k->pending || !__atomic_load_n(&yp_latest.pending,__ATOMIC_ACQUIRE) ||
        pthread_mutex_trylock(&yp_latest.lock)) return;
    struct yp_sample s=yp_latest.sample;
    __atomic_store_n(&yp_latest.pending,0,__ATOMIC_RELEASE);
    pthread_mutex_unlock(&yp_latest.lock);
    struct timespec t;
    if (clock_gettime(CLOCK_BOOTTIME,&t) || t.tv_sec<s.boot_s ||
        t.tv_sec-s.boot_s>=YP_SECONDS) return;
    struct yp_record records[4];
    yp_encode(records,++yp_latest.sequence,s);
    (void)bridge_keyboard_append(k,fd,records,sizeof records);
}
#endif
