// SPDX-License-Identifier: GPL-3.0-or-later
#define _GNU_SOURCE
#include <linux/input.h>
#include <signal.h>
#include <stdbool.h>
#include <stddef.h>
#include <time.h>
#include <sys/un.h>
#include <sys/socket.h>
#include <sys/mman.h>
#include "panel-kms.h"
#include "protocol.h"
#include "local-input.h"
#include "keyboard-hotplug.h"
#include "accessibility.h"
#include "pen-evdev.h"
#include "trackpad.h"
#include "shared_scanout.h"
#include "cursor-plane.h"
#include "leases.h"

enum { MAX_KEYS=8, ACCESSORY_FDS=YK_POLL_COUNT, PEN_FDS=YP_POLL_COUNT };
static void close_fd(int *fd) { if (*fd>=0) close(*fd); *fd=-1; }
#include "evdev-source.h"

// Recovery, input hotplug and Wi-Fi all use this private socket to check
// desktop ownership. Aside from explicit diagnostics, it only carries a boot-time attach.
// No frame, fd, input event or completion passes through it.
#define LIVE "/tmp/yudi-recovery-live"
static const struct sockaddr_un owner={.sun_family=AF_UNIX,.sun_path=LIVE "/display.sock"};
#include "snapshot.h"
static int control_socket(const char *sender)
{
    struct stat st;
    if (lstat(LIVE,&st) || !S_ISDIR(st.st_mode) || st.st_uid!=geteuid() ||
        (st.st_mode&0777)!=0700) return -1;
    int fd=socket(AF_UNIX,SOCK_DGRAM|SOCK_NONBLOCK|SOCK_CLOEXEC,0);
    if (fd<0) return -1;
    const struct sockaddr *addr=(const struct sockaddr *)&owner;
    if (sender) {
        int ok=sendto(fd,sender,strlen(sender),MSG_NOSIGNAL,addr,sizeof(owner))==(ssize_t)strlen(sender);
        close(fd);
        return ok ? 0 : -1;
    }
    if (bind(fd,addr,sizeof(owner))) { close(fd); return -1; }
    return fd;
}

static volatile sig_atomic_t stopping;
static void handle(int sig) { (void)sig; stopping=1; }

static int run(struct panel *p,const char *path,const char *log)
{
    struct display_session s={.device=-1,.front.fd=-1,.pending.fd=-1};
    struct yc_plane cursor={.input=-1,.buf={{.fd=-1},{.fd=-1}}};
    struct yk_hotplug hub={0};
    struct yp_reader pens={0};
    struct yt_reader mice={0};
    struct input input={0};
    struct pollfd pf[1+MAX_KEYS+ACCESSORY_FDS+PEN_FDS+YT_POLL_COUNT+3];
    for (unsigned i=0;i<COUNT(pf);++i) pf[i]=(struct pollfd){-1,POLLIN,0};
    int sink=-1,rc=1,control=-1;
    int n=open_input(&input,pf,NULL);
    if (n<0) { perror("input"); goto out; }
    struct pollfd *kbd=pf+n, *stylus=kbd+ACCESSORY_FDS, *mouse=stylus+PEN_FDS;
    s.frames=fopen(log,"wxe");
    if (!s.frames) { perror("frame log"); goto out; }
    // Flush on sample, timeout or explicit capture. No line-at-a-time I/O.
    (void)setvbuf(s.frames,NULL,_IOFBF,16384);
    fputs("boottime_ns,serial,source,blit,upload_total,slot,surface_id,seed,fingerprint,fb,fd,acquired_ns,retired\n",s.frames);
    control=control_socket(NULL);
    if (control<0) { perror("owner"); goto out; }
    struct pollfd *monitor=mouse+YT_POLL_COUNT;
    monitor->fd=control;
    printf("YUDI_NATIVE_READY width=%d height=%d hz=%u planes=%u left=%u right=%u path=panel\n",
           WIDTH,HEIGHT,p->hz,p->count,p->planes[0].id,p->planes[1].id);
    // The launcher signals once after the input file and xnufb exist.
    // Neither a missing device nor a reused pid can silently select a bridge.
    struct pollfd *bell=monitor+1,*vblank=monitor+2;
    unsigned long long rescue=0;
    printf("YUDI_PANEL_SYNC left=%u right=%u\n",p->in_fence[0],p->in_fence[1]);
    unsigned want=YUDI_PANEL_DESKTOP|YUDI_PANEL_CURSOR;
    bool snapshot_due=false;
    while (!stopping) {
        if (s.device<0) {
            char msg[3];
            ssize_t got=recv(control,msg,sizeof msg,MSG_DONTWAIT);
            if (got<0 && (errno==EINTR || errno==EAGAIN)) {
                struct pollfd wake={control,POLLIN,0};
                if (poll(&wake,1,200)<0 && errno!=EINTR) goto out;
                continue;
            }
            if (got!=2 || memcmp(msg,"P1",2)) goto out;
            s.device=open("/dev/xnufb",O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
            sink=open(path,O_WRONLY|O_APPEND|O_CLOEXEC|O_NOFOLLOW);
            if (s.device<0 || sink<0 || ioctl(s.device,YUDI_PANEL_START)) {
                perror("YUDI_PANEL_START"); goto out;
            }
            bridge_keyboard_start(&keys,sink);
            if (yk_start(&hub,kbd,sink,"/dev/input") ||
                yt_start(&mice,mouse,"/dev/input",WIDTH,HEIGHT) ||
                yp_start(&pens,stylus,sink,"/dev/input",kbd[YK_WATCH].fd>=0)) goto out;
            puts("YUDI_PANEL_STARTED");
        }
        unsigned long long now=boot_ns();
        bool watchdog=now>=rescue;
        if (watchdog) {
            // Lost-doorbell safety only. Normal work arrives on the fd.
            rescue=now+500000000ULL;
            want|=YUDI_PANEL_DESKTOP|YUDI_PANEL_CURSOR;
        }
        if (s.pending.fd<0) {
            if (snapshot_due) {
                snapshot(control,&s,p);
                snapshot_due=false;
            }
            if (p->scanning && (want&YUDI_PANEL_CURSOR)) {
                want&=~YUDI_PANEL_CURSOR;
                cursor.next=0;
                (void)yc_flip(&cursor,p,0,false);
            }
            if (want&YUDI_PANEL_DESKTOP) {
                want&=~YUDI_PANEL_DESKTOP;
                int queued=next_frame(&s,p,&cursor);
                if (queued<0) goto out;
                if (queued && watchdog && s.flips) ++s.watchdog;
            }
        }
        input_tick(sink);
        if (yt_tick(&mice.pad,sink,yt_now())) goto out;
        int wait=(keys.pending || pen.active) ? 8 : 200;
        int inertia=yt_wait(&mice);
        if (inertia<wait) wait=inertia;
        now=boot_ns();
        if (s.pending.fd>=0 && now>s.acquired_ns+1000000000ULL) {
            fprintf(stderr,"YUDI_PANEL_KMS_ERROR stage=flip-timeout serial=%u\n",s.pending.frame.serial);
            goto out;
        }
        monitor->events=snapshot_due ? 0 : POLLIN;
        // While a flip is pending no new cursor or desktop commit can
        // issue. Keep coalescing the producer bits until its completion.
        bell->fd=s.pending.fd<0 ? s.device : -1;
        vblank->fd=s.pending.fd>=0 ? p->fd : -1;
        int ready=poll(pf,n+ACCESSORY_FDS+PEN_FDS+YT_POLL_COUNT+3,wait);
        if (stopping) break;
        if (ready<0 && errno==EINTR) continue;
        if (ready<0 || yr_resume(&input,&hub,&pens,pf,n,sink,ready)) goto out;
        if (!ready) continue;
        if ((bell->revents|vblank->revents)&(POLLERR|POLLHUP|POLLNVAL)) goto out;
        if (monitor->revents&POLLIN) snapshot_due=true;
        if (bell->revents&POLLIN) {
            int bits=ioctl(s.device,YUDI_PANEL_EVENTS);
            if (bits<0) { perror("YUDI_PANEL_EVENTS"); goto out; }
            ++s.events;
            want|=(unsigned)bits;
            rescue=boot_ns()+500000000ULL;
        }
        if (vblank->revents&POLLIN) {
            // The first modeset also restores a stationary cursor whose
            // image and position did not change during sleep.
            if (!p->fb[0]) want|=YUDI_PANEL_CURSOR;
            if (complete_frame(&s,p)<0) goto out;
            if (s.flips==1) input.shortcut.earliest=(int64_t)(s.last_ns/1000)+1;
            // Multiple READY records can share one coalesced doorbell.
            want|=YUDI_PANEL_DESKTOP;
        }
        for (int i=0;i<n;++i) if (pf[i].revents) {
            struct input_event batch[32];
            ssize_t bytes=read(pf[i].fd,batch,sizeof(batch));
            if (bytes<0 && (errno==EINTR || errno==EAGAIN)) continue;
            if (bytes<=0 || bytes%(ssize_t)sizeof(batch[0])) goto out;
            for (int j=0;j<bytes/(ssize_t)sizeof(batch[0]);++j)
                if (builtin_event(&input,&batch[j],i,sink)) goto out;
            if (!i && (input.discard&1) && yr_discard(&input,pf,1,sink)) goto out;
        }
        if (sink<0) continue;
        if (input.down) {
            mice.at.x=normalize(input.y)*(WIDTH-1);
            mice.at.y=(1-normalize(input.x))*(HEIGHT-1);
        }
        bool arrived=(kbd[YK_WATCH].revents&(POLLIN|POLLHUP))!=0;
        bool typed=(kbd[YK_DEVICE].revents&POLLIN)!=0;
        if (yp_dispatch(&pens,stylus,sink,arrived) || yk_dispatch(&hub,kbd,sink)) goto out;
        if (typed && hub.keys.regular) yt_typing(&mice);
        if (yt_dispatch(&mice,mouse,sink,arrived)) goto out;
        if (mice.pad.swipe) {
            unsigned key=(unsigned)mice.pad.swipe;
            mice.pad.swipe=0;
            if (!hub.keys.held && !hub.keys.count &&
                (yk_emit(&hub.keys,sink,KEY_LEFTCTRL,true) || yk_emit(&hub.keys,sink,key,true) ||
                 yk_emit(&hub.keys,sink,key,false) || yk_emit(&hub.keys,sink,KEY_LEFTCTRL,false))) goto out;
        }
        bool busy=input.request || input.down || input.downkey || input.drop || pf[0].revents ||
                  kbd[YK_DEVICE].revents || kbd[YK_WATCH].revents || pens.active;
        if (ya11y_flush(&input.shortcut,&hub.keys,sink,busy)) goto out;
    }
    rc=0;
out:
    if (n>=0) {
        for (int i=0; mice.dir && i<YT_POLL_COUNT; ++i)
            (void)yt_close(&mice,mouse,i,sink);
        if (pens.dir) (void)yp_stop(&pens,stylus,sink);
        if (hub.dir && !hub.keys.broken && sink>=0) yk_release(&hub.keys,sink);
    }
    if (n>=0) {
        mouse[YT_POLL_COUNT].fd=-1;
        mouse[YT_POLL_COUNT+1].fd=-1;
        mouse[YT_POLL_COUNT+2].fd=-1;
    }
    if (control>=0) { close(control); unlink(owner.sun_path); }
    bridge_keyboard_disconnect(&keys,sink);
    close_fd(&sink);
    for (unsigned i=0;i<COUNT(pf);++i) close_fd(&pf[i].fd);
    yc_close(&cursor,p,0);
    if (finish_panel(&s,p)) rc=1;
    return rc;
}

int main(int argc,char **argv)
{
    if (argc==2 && !strcmp(argv[1],"--attach")) return control_socket("P1") ? 1 : 0;
    if (argc==3 && !strcmp(argv[1],"--sample") && strlen(argv[2])==6) {
        char request[9];
        snprintf(request,sizeof request,"RD%.6s",argv[2]);
        return control_socket(request) ? 1 : 0;
    }
    if (argc!=4 || strcmp(argv[1],owner.sun_path)) return 2;
    umask(0077);
    setvbuf(stdout,NULL,_IOLBF,0);
    struct sigaction action={.sa_handler=handle};
    sigemptyset(&action.sa_mask);
    if (sigaction(SIGTERM,&action,NULL) || sigaction(SIGINT,&action,NULL)) return 1;
    struct panel p;
    for (int i=0;i<8 && !stopping;++i) {
        char path[48];
        snprintf(path,sizeof(path),"/dev/dri/card%d",i);
        if (!panel_kms_setup(&p,path)) {
            int rc=run(&p,argv[2],argv[3]);
            if (panel_close(&p)) rc=1;
            printf("YUDI_NATIVE_EXIT status=%d\n",rc);
            return rc;
        }
        if (p.fd>=0) perror("KMS setup");
        panel_close(&p);
    }
    return 1;
}
