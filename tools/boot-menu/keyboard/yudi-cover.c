// SPDX-License-Identifier: MIT
#define _GNU_SOURCE
#include "cover.h"
#include "../../boot-native/kms.h"
#include <linux/input.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdlib.h>
#include <sys/socket.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#define LIVE "/tmp/yudi-recovery-live/display.sock"
#define DEV "/dev/nanodev0"
#define LOCK "/tmp/yudi-cover.lock"
static volatile sig_atomic_t stop;
static void finish(int sig) { (void)sig; stop=1; }
static uint64_t millis(void)
{
    struct timespec t;
    if (clock_gettime(CLOCK_BOOTTIME,&t)) abort();
    return 1000*(uint64_t)t.tv_sec + t.tv_nsec/1000000;
}

// nanodev reads block even with O_NONBLOCK and its poll op returns -ENOSYS.
// A reader owns read(), the timer thread only polls a local datagram socket.
// Returning from main also interrupts the reader on session teardown.
struct reader { int dev, tx; };
static void *reader_loop(void *arg)
{
    struct reader r=*(struct reader *)arg;
    uint8_t b[128];
    for (;;) {
        ssize_t n=read(r.dev,b,sizeof b);
        if (n<0 && errno==EINTR) continue;
        if (n<=0) break;
        if (send(r.tx,b,n,MSG_NOSIGNAL)!=n) break;
    }
    send(r.tx,"",0,MSG_NOSIGNAL);
    return NULL;
}

static int number(const char *p)
{
    int n=-1;
    FILE *f=fopen(p,"re");
    if (f) {
        if (fscanf(f,"%d",&n)!=1) n=-1;
        fclose(f);
    }
    return n;
}

// Do not grab or even read from any regular input device. The dedicated
// WakeUp endpoint reports KEY_WAKEUP from the 803's interrupt handler.
static int wake_fd(void)
{
    DIR *dir=opendir("/dev/input");
    if (!dir) return -1;
    int fd=-1;
    struct dirent *de;
    while ((de=readdir(dir))) {
        if (strncmp(de->d_name,"event",5)) continue;
        int n=openat(dirfd(dir),de->d_name,O_RDONLY|O_NONBLOCK|O_NOFOLLOW|O_CLOEXEC);
        if (n<0) continue;
        char name[96]={0};
        if (ioctl(n,EVIOCGNAME(sizeof(name)-1),name)>0 &&
            !strcmp(name,"xiaomi keyboard WakeUp")) {
            fd=n;
            break;
        }
        close(n);
    }
    closedir(dir);
    return fd;
}

static int panel_on(void)
{
    char line[24];
    FILE *f=fopen("/sys/class/drm/card0-DSI-1/dpms","re");
    if (!f) return -1;
    int on=fgets(line,sizeof line,f) ? !strcmp(line,"On\n") : -1;
    fclose(f);
    return on;
}

static bool lit(void)
{
    if (panel_on()==0) return false;
    const char *bl="/sys/class/backlight/panel0-backlight/";
    char path[128];
    snprintf(path,sizeof path,"%sbl_power",bl);
    if (number(path)>0) return false;
    snprintf(path,sizeof path,"%sbrightness",bl);
    return number(path)!=0; // a live REC session can lack a backlight class
}

static void local_address(uint8_t addr[6])
{
    // FKI exposes no address sysfs node. Read the local hci0 address only,
    // in display order as in the Android packet. No controller commands.
    struct { uint16_t id; char name[8]; uint8_t address[6]; uint8_t rest[128]; } info={0};
    int fd=socket(AF_BLUETOOTH,SOCK_RAW|SOCK_CLOEXEC,1); // BTPROTO_HCI
    if (fd<0) return;
    if (ioctl(fd,_IOR('H',211,int),&info)==0) // HCIGETDEVINFO
        for (int i=0;i<6;i++) addr[i]=info.address[5-i];
    close(fd); // zeroes when the local adapter isn't available
}

// Only the explicit, foreground REC diagnostic runs between OrangeFox
// releasing its display and taking it back. Leave rendering and normal
// session ownership alone. Vendor DRM chooses the notification tag from
// the routed encoder: clearing CRTC_ID/MODE_ID loses two primary events.
static int power_edge(struct panel *p, bool on)
{
    struct transaction t={0};
    if (put(&t,p->conn,p->route,p->crtc) || put(&t,p->crtc,p->active,on)) return -1;
    struct drm_mode_atomic req={
        .flags=DRM_MODE_ATOMIC_ALLOW_MODESET|DRM_MODE_ATOMIC_TEST_ONLY,
        .count_objs=t.n, .objs_ptr=PTR(t.ids), .count_props_ptr=PTR(t.counts),
        .props_ptr=PTR(t.keys), .prop_values_ptr=PTR(t.values)
    };
    if (ioctl(p->fd,DRM_IOCTL_MODE_ATOMIC,&req)) return -1;
    req.flags=DRM_MODE_ATOMIC_ALLOW_MODESET;
    if (ioctl(p->fd,DRM_IOCTL_MODE_ATOMIC,&req)) return -1;
    printf("PANEL ms=%" PRIu64 " active=%d dpms=%d\n",millis(),on,panel_on());
    return 0;
}

static int run(int seconds, bool cycle)
{
    struct stat socket_id;
    if (!seconds && (stat(LIVE,&socket_id) || !S_ISSOCK(socket_id.st_mode))) {
        fprintf(stderr,"no live recovery display\n");
        return 1;
    }
    int lock=open(LOCK,O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
    struct flock writer={.l_type=F_WRLCK,.l_whence=SEEK_SET};
    if (lock<0 || fcntl(lock,F_SETLK,&writer)<0 || ftruncate(lock,0)) {
        perror("cover lock"); return 1;
    }
    if (cycle && (!access(LIVE,F_OK) || !access("/sys/module/xnu",F_OK) ||
                  !access("/tmp/yudi-recovery-live",F_OK))) return 1;
    int dev=open(DEV,O_RDWR|O_CLOEXEC|O_NOFOLLOW);
    if (dev<0) { perror(DEV); return 1; }
    int p[2];
    if (socketpair(AF_UNIX,SOCK_DGRAM|SOCK_CLOEXEC,0,p)) { perror("socketpair"); return 1; }
    int wake=wake_fd();
    printf("WAKE_ENDPOINT open=%d\n",wake>=0);
    if (cycle && wake<0) return 1;
    struct reader reader={dev,p[1]};
    pthread_t thread;
    if (pthread_create(&thread,NULL,reader_loop,&reader)) return 1;
    struct panel display={.fd=-1};
    if (cycle) {
        // setup takes DRM master normally. If recovery still owns it, stop.
        // Use the stock mode and two blank DMA-BUF planes, no guest buffers.
        if (setup(&display,"/dev/dri/card0") || commit(&display,0,0)) {
            perror("cover display handoff");
            panel_close(&display);
            return 1;
        }
        printf("PANEL_START ms=%" PRIu64 " dpms=%d\n",millis(),panel_on());
    }
    uint64_t start=millis(), sample=start;
    struct cover c={0};
    int rc=0, published=-1;
    unsigned snapshots=0;
    enum { BEFORE, ASLEEP, AFTER } phase=BEFORE;
    uint64_t edge=0, wake_at=0;
    unsigned wake_base=0;
    uint64_t snapshot_due=0;
    printf("COVER_START ms=%" PRIu64 " probe=%d\n",start,seconds);
    while (!stop) {
        uint64_t now=millis();
        if (seconds && now-start>=seconds*1000u) break;
        struct pollfd wait[]={{p[0],POLLIN,0},{wake,POLLIN,0}};
        int timeout=now>=sample ? 0 : (int)(sample-now);
        if (c.hall_due || (!c.inhibited && (c.mcu_due || c.wake_due || c.ver_due || c.status_due))) {
            if (c.send_after<=now) timeout=0;
            else if (c.send_after-now<(uint64_t)timeout) timeout=(int)(c.send_after-now);
        }
        int ready=poll(wait,2,timeout);
        if (ready<0 && errno==EINTR) continue;
        if (ready<0) { perror("poll"); rc=1; break; }
        now=millis();
        if (wait[1].revents&POLLIN) {
            struct input_event ev[8];
            ssize_t n=read(wake,ev,sizeof ev);
            for (int i=0;i<(int)(n/(ssize_t)sizeof(*ev));++i) {
                if (ev[i].type==EV_KEY && ev[i].code==KEY_WAKEUP && ev[i].value==1) {
                    ++c.wake_events;
                    printf("WAKE_IRQ ms=%" PRIu64 " lit=%d\n",now,c.lit);
                    sample=now;
                }
            }
        }
        if (wait[1].revents&(POLLERR|POLLHUP|POLLNVAL)) {
            close(wake); wake=-1;
            if (cycle) { rc=1; break; }
        }
        if (now>=sample) {
            struct stat current;
            if (!seconds && (stat(LIVE,&current) || current.st_ino!=socket_id.st_ino ||
                              current.st_dev!=socket_id.st_dev)) break;
            bool on=cycle ? phase!=ASLEEP : lit();
            if (on!=c.lit || sample==start)
                printf("DISPLAY ms=%" PRIu64 " dpms=%d lit=%d\n",now,panel_on(),on);
            screen(&c,on,now);
            sample=now+(cycle || c.resume_until ? 50 : 250);
        }
        if (wait[0].revents&POLLIN) {
            uint8_t report[128];
            ssize_t n=recv(p[0],report,sizeof report,0);
            if (n<=0) { puts("COVER_READ_STOP"); rc=1; break; }
            receive(&c,report,n,now);
        }
        // Keep the reader live throughout the real panel power edges.
        // A timeout restores the display but never counts as a keyboard wake.
        if (cycle && phase==BEFORE && now-start>=12000 && !c.inhibited) {
            if (c.connected) { puts("CYCLE_SKIP connected"); break; }
            wake_base=c.wake_events;
            screen(&c,false,now);
            if (power_edge(&display,false)) { perror("panel off"); rc=1; break; }
            phase=ASLEEP;
            edge=millis();
            sample=edge;
            continue;
        }
        if (cycle && phase==ASLEEP && !wake_at && (c.wake_events!=wake_base || c.connected))
            wake_at=now;
        if (cycle && phase==ASLEEP && (now-edge>=7000 ||
            (wake_at && now-wake_at>=150 && !c.ver_due && !c.status_due))) {
            printf("RESUME ms=%" PRIu64 " irq=%d connected=%d\n",
                   now,c.wake_events!=wake_base,c.connected);
            if (power_edge(&display,true)) { perror("panel on"); rc=1; break; }
            phase=AFTER;
            edge=millis();
            sample=edge;
            continue;
        }
        if (cycle && phase==AFTER && now-edge>=13500) break;
        if (cycle && c.inhibited) { puts("CYCLE_ABORT ocp"); rc=1; break; }
        // A byte is valid only while this session owns the POSIX write lock.
        // No obsolete 'connected' state survives a crash or a process exit.
        bool usable=c.connected && c.lit;
        if (published!=(int)usable) {
            if (pwrite(lock,usable?"1":"0",1,0)!=1) { perror("cover state"); rc=1; break; }
            published=usable;
        }
        if (stop || (seconds && now-start>=seconds*1000u)) continue;
        // Only the finite probe asks for two extra snapshots. Production
        // relies on unsolicited A2 events after the initial query.
        if (!c.lit || c.inhibited || c.connected) snapshot_due=0;
        if (snapshot_due && now>=snapshot_due) {
            snapshot_due=0;
            c.hall_due=true;
        }
        enum command cmd=due(&c,now);
        if (seconds && cmd==WAKE && !c.connected && snapshots<2) {
            ++snapshots;
            snapshot_due=now+1000;
        }
        if (cmd!=NONE) {
            uint8_t addr[6]={0}, b[REPORT];
            if (cmd==STATUS) local_address(addr);
            encode(b,cmd,addr);
            ssize_t n=write(dev,b,sizeof b);
            int err=n<0?errno:0;
            printf("TX ms=%" PRIu64 " target=%02x cmd=%02x result=%zd errno=%d\n",
                   now,b[5],b[6],n,err);
            // No write-all loop: the driver returns one I2C transaction result.
            if (n<0) { rc=1; break; }
        }
    }
    if (cycle) {
        if (phase==ASLEEP && power_edge(&display,true)) rc=1;
        if (panel_close(&display)) rc=1;
    }
    printf("FEEDBACK irq=%u ack25=%u reply25=%u ack2d=%u reply2d=%u\n",
           c.wake_events,c.screen_acks,c.screen_reports,c.charge_acks,c.charge_reports);
    printf("COVER_END ms=%" PRIu64 " samples=%u connections=%u connected=%d version=%d status=%d\n",
           millis(),c.samples,c.connections,c.connected,c.version,c.status);
    return rc;
}

int main(int argc,char **argv)
{
    setvbuf(stdout,NULL,_IOLBF,0);
    struct sigaction sa={.sa_handler=finish};
    sigemptyset(&sa.sa_mask);
    sigaction(SIGINT,&sa,NULL); sigaction(SIGTERM,&sa,NULL); sigaction(SIGHUP,&sa,NULL);
    if (argc==2 && !strcmp(argv[1],"session")) return run(0,false);
    if (argc==2 && !strcmp(argv[1],"probe")) return run(125,false);
    if (argc==2 && !strcmp(argv[1],"cycle")) return run(36,true);
    return 2;
}
