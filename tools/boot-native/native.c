// SPDX-License-Identifier: GPL-3.0-or-later
#define _GNU_SOURCE
#include "kms.h"
#include "protocol.h"
#include "socket_utils.h"
#include <linux/input.h>
#include <linux/sync_file.h>
#include <poll.h>
#include <signal.h>
#include <sys/eventfd.h>
#include <sys/mman.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <time.h>

#ifndef YUDI_REC_KEYBOARD
#define YUDI_REC_KEYBOARD 0
#endif
#if YUDI_REC_KEYBOARD == 1
#include "keyboard-hotplug.h"
enum { ACCESSORY_FDS = YK_POLL_COUNT };
#elif YUDI_REC_KEYBOARD == 0
enum { ACCESSORY_FDS = 0 };
#else
#error YUDI_REC_KEYBOARD must be 0 or 1
#endif

#if YUDI_REC_ACCESSIBILITY
#if !YUDI_REC_KEYBOARD
#error YUDI_REC_ACCESSIBILITY requires YUDI_REC_KEYBOARD
#endif
#include "accessibility.h"
#endif

#ifndef YUDI_REC_PEN
#define YUDI_REC_PEN 0
#endif
#if YUDI_REC_PEN == 1
#include "pen-evdev.h"
enum { PEN_FDS = YP_POLL_COUNT };
#elif YUDI_REC_PEN == 0
enum { PEN_FDS = 0 };
#else
#error YUDI_REC_PEN must be 0 or 1
#endif

#ifndef YUDI_REC_AUDIO
#define YUDI_REC_AUDIO 0
#endif
#if YUDI_REC_AUDIO == 1
#include "audio-output.h"
#elif YUDI_REC_AUDIO != 0
#error YUDI_REC_AUDIO must be 0 or 1
#endif

static volatile sig_atomic_t stopping;
static void stop(int sig) { (void)sig; stopping=1; }

enum { READY, FENCE, DATA, INDEX, AUDIO, CHANNELS, MAX_KEYS=8 };
struct client {
    int fd[CHANNELS], peer[CHANNELS];
    uint32_t *index;
    int slot, valid[SLOTS];
    unsigned long flips;
    unsigned long long last_report_ns;
};
static void close_fd(int *fd) { if (*fd>=0) close(*fd); *fd=-1; }
static void release(struct client *cl) {
    for (int i=0;i<CHANNELS;i++) {
        close_fd(&cl->fd[i]);
        close_fd(&cl->peer[i]);
    }
    if (cl->index!=MAP_FAILED) munmap(cl->index, sizeof(*cl->index));
    cl->index=MAP_FAILED;
}
static int offer(struct client *cl) {
    __atomic_store_n(cl->index, cl->slot, __ATOMIC_RELEASE);
    return eventfd_write(cl->fd[READY],1);
}

static int accept_producer(struct client *cl, struct panel *p, int control) {
    struct ucred peer;
    socklen_t size=sizeof(peer);
    struct timeval timeout={.tv_sec=3};
    if (getsockopt(control,SOL_SOCKET,SO_PEERCRED,&peer,&size) || peer.uid!=geteuid() ||
        setsockopt(control,SOL_SOCKET,SO_RCVTIMEO,&timeout,sizeof(timeout)) ||
        setsockopt(control,SOL_SOCKET,SO_SNDTIMEO,&timeout,sizeof(timeout))) return -1;
    struct ctrl_msg header;
    if (recv_all(control,&header,sizeof(header)) || header.type!=CTRL_MSG_PRODUCER_HELLO || header.size) return -1;
    // Keep the original producer cadence independent of the physical timing.
    struct screen_info info={WIDTH,HEIGHT,SLOTS,(p->hz>60 ? 60 : p->hz)*1000};
    header=(struct ctrl_msg){CTRL_MSG_SCREEN_INFO,sizeof(info)};
    if (send_all(control,&header,sizeof(header)) || send_all(control,&info,sizeof(info)) ||
        recv_all(control,&header,sizeof(header)) || header.type!=CTRL_MSG_PICKUP_FDS || header.size) return -1;
    for (int ch=0;ch<CHANNELS;ch++) {
        if (ch==READY || ch==INDEX) continue;
        int pair[2];
        if (socketpair(AF_UNIX,(ch==AUDIO ? SOCK_SEQPACKET : SOCK_STREAM)|SOCK_CLOEXEC,0,pair)) return -1;
        cl->fd[ch]=pair[0]; cl->peer[ch]=pair[1];
    }
    cl->fd[READY]=eventfd(0,EFD_CLOEXEC);
    cl->fd[INDEX]=memfd_create("anland-selected",MFD_CLOEXEC|MFD_ALLOW_SEALING);
    if (cl->fd[READY]<0 || cl->fd[INDEX]<0 || ftruncate(cl->fd[INDEX],4) ||
        fcntl(cl->fd[INDEX],F_ADD_SEALS,F_SEAL_SHRINK|F_SEAL_GROW)) return -1;
    cl->index=mmap(NULL,4,PROT_READ|PROT_WRITE,MAP_SHARED,cl->fd[INDEX],0);
    if (cl->index==MAP_FAILED) return -1;
    int fds[]={cl->fd[READY],cl->peer[FENCE],cl->peer[DATA],cl->fd[INDEX],cl->peer[AUDIO]};
    header=(struct ctrl_msg){CTRL_MSG_FDS_READY,0};
    if (send_fds(control,&header,sizeof(header),fds,CHANNELS)) return -1;
    for (int i=0;i<CHANNELS;i++) close_fd(&cl->peer[i]);
    struct buf_info buffers[SLOTS];
    for (unsigned i=0; i<SLOTS; ++i) buffers[i]=(struct buf_info){PITCH,WIDTH,HEIGHT,2,0,0};
    struct data_msg ready={DATA_MSG_BUFS_READY,sizeof(buffers)};
    if (send_fds(cl->fd[DATA],&ready,sizeof(ready),p->dma,SLOTS) ||
        send_all(cl->fd[DATA],buffers,sizeof(buffers))) return -1;
    return offer(cl);
}

// One render completion byte, with exactly one sync_file for newly drawn pixels.
// Bare completions only recycle already initialized buffers (idle heartbeat).
static int completion(struct client *cl, int *fence) {
    char byte;
    struct iovec v={&byte,1};
    union {struct cmsghdr align; char buf[CMSG_SPACE(2*sizeof(int))];} u;
    struct msghdr m={.msg_iov=&v,.msg_iovlen=1,.msg_control=u.buf,.msg_controllen=sizeof(u)};
    if (recvmsg(cl->fd[FENCE],&m,MSG_CMSG_CLOEXEC)!=1) return -1;
    int bad=m.msg_flags & (MSG_TRUNC|MSG_CTRUNC);
    for (struct cmsghdr *c=CMSG_FIRSTHDR(&m); c; c=CMSG_NXTHDR(&m,c)) {
        if (c->cmsg_level!=SOL_SOCKET || c->cmsg_type!=SCM_RIGHTS) {bad=1; continue;}
        int *fds=(int *)CMSG_DATA(c);
        for (unsigned i=0;i<(c->cmsg_len-CMSG_LEN(0))/sizeof(int);i++) {
            if (*fence>=0) {close(fds[i]); bad=1;} else *fence=fds[i];
        }
    }
    if (bad || (*fence<0 && !cl->valid[cl->slot])) {
        close_fd(fence);
        errno=EPROTO;
        return -1;
    }
    return 0;
}
static int present(struct client *cl, struct panel *p, int *fence) {
    int fenced=*fence>=0;
    if (fenced) {
        struct sync_file_info info={0};
        int ok=!ioctl(*fence,SYNC_IOC_FILE_INFO,&info) && info.status>0;
        close_fd(fence);
        if (!ok) {errno=EIO;return -1;}
    }
    if (stopping) return 0;
    if (commit(p,cl->slot,0)) return -1;
    if (stopping) return 0;

    // Same clock as the bridge's post-send frames.csv. Sample *before* granting
    // the next token. A later send can never precede this commit's timestamp,
    // even when the producer resumes immediately after eventfd_write().
    struct timespec ts;
    if (clock_gettime(CLOCK_BOOTTIME,&ts)) return -1;
    unsigned long long done=(unsigned long long)ts.tv_sec*1000000000ULL+ts.tv_nsec;
    cl->valid[cl->slot]=1;
    if (++cl->flips==1 || done-cl->last_report_ns>=5000000000ULL) {
        if (printf("YUDI_NATIVE_FLIP serial=%lu slot=%d done_ns=%llu fenced=%d\n",
                   cl->flips,cl->slot,done,fenced)<0) return -1;
        cl->last_report_ns=done;
    }
    if (stopping) return 0;
    cl->slot^=1;
    return offer(cl);
}

struct input {
    struct input_absinfo x,y;
    int slot, down, sent, changed, drop, upkey, downkey, request;
#if YUDI_REC_KEYBOARD
    int volume[MAX_KEYS];
    bool volume_drop[MAX_KEYS];
#if YUDI_REC_ACCESSIBILITY
    struct ya11y shortcut;
#endif
#endif
};
static float normalize(struct input_absinfo a) {
    double f=((double)a.value-a.minimum)/((double)a.maximum-a.minimum);
    return f<0 ? 0 : f>1 ? 1 : (float)f;
}
static int emit(struct input *in, int fd) {
    if (fd<0 || (!in->sent && !in->down) || !in->changed) return 0;
    struct InputEvent ev={.type=INPUT_TYPE_TOUCH};
    ev.touch.action=!in->down ? INPUT_ACTION_UP : in->sent ? INPUT_ACTION_MOVE : INPUT_ACTION_DOWN;
    // yudi NVT coordinates are portrait even with 28799/17999 axis maxima.
    // Across the physical panel X grows with raw Y and Y falls with raw X.
    // Transform once over the whole display, never within the two DSI halves.
    ev.touch.x=normalize(in->y)*(WIDTH-1);
    ev.touch.y=(1-normalize(in->x))*(HEIGHT-1);
    struct data_msg msg={DATA_MSG_INPUT_EVENT,sizeof(ev)};
    uint8_t packet[sizeof(msg)+sizeof(ev)];
    memcpy(packet,&msg,sizeof(msg)); memcpy(packet+sizeof(msg),&ev,sizeof(ev));
    if (send(fd,packet,sizeof(packet),MSG_DONTWAIT|MSG_NOSIGNAL)!=(ssize_t)sizeof(packet)) return -1;
    in->sent=in->down; in->changed=0;
    return 0;
}
static inline void volume_sample(struct input *in, int code, int value) {
    if (code==KEY_VOLUMEUP || code==KEY_VOLUMEDOWN) {
        if (code==KEY_VOLUMEUP) in->upkey=value!=0; else in->downkey=value!=0;
        if (in->upkey && in->downkey && !in->request) {
            in->request=1;
            puts("YUDI_NATIVE_STOP_REQUEST");
        }
    }
}
static int sample(struct input *in, const struct input_event *ev, int touch, int fd) {
    int code=ev->code, value=ev->value;
#if !YUDI_REC_KEYBOARD
    if (ev->type==EV_KEY) volume_sample(in,code,value);
#endif
    if (!touch) return 0;
    if (ev->type==EV_SYN && code==SYN_DROPPED) {in->drop=1;in->down=0;in->changed=1;}
    if (ev->type==EV_SYN && code==SYN_REPORT) {in->drop=0;return emit(in,fd);}
    if (ev->type!=EV_ABS || in->drop) return 0;
    if (code==ABS_MT_SLOT) in->slot=value;
    if (in->slot) return 0;
    if (code==ABS_MT_TRACKING_ID) in->down=value>=0;
    else if (code==ABS_MT_POSITION_X) in->x.value=value;
    else if (code==ABS_MT_POSITION_Y) in->y.value=value;
    else return 0;
    in->changed=1;
    return 0;
}
// Index zero is the touch panel. In keyboard builds each other built-in
// descriptor is authorized for exactly one key, never for accessory input.
static inline int builtin_event(struct input *in, const struct input_event *ev, int index, int fd) {
#if YUDI_REC_KEYBOARD
    if (!index) return sample(in,ev,1,fd);
    if (index<1 || index>MAX_KEYS || !in->volume[index-1]) return 0;
    bool *drop=&in->volume_drop[index-1];
#if YUDI_REC_ACCESSIBILITY
    ya11y_note(&in->shortcut,ev,in->volume[index-1],
               fd<0 || *drop || in->request || in->downkey || in->down);
#endif
    if (ev->type==EV_SYN && ev->code==SYN_DROPPED) {
        *drop=true;
        in->upkey=in->downkey=0;
    } else if (ev->type==EV_SYN && ev->code==SYN_REPORT) {
        *drop=false;
    } else if (!*drop && ev->type==EV_KEY && ev->code==in->volume[index-1] &&
               (ev->value==0 || ev->value==1)) {
        volume_sample(in,ev->code,ev->value);
    }
    return 0;
#else
    return sample(in,ev,index==0,fd);
#endif
}
static int bit(const uint8_t *v,int n) {return (v[n/8]>>(n%8))&1;}
static int open_input(struct input *in, struct pollfd *pf, const char *path) {
    int n=1, up=0, down=0;
    for (int i=0;i<64 && n<=MAX_KEYS;i++) {
        char name[64];
        snprintf(name,sizeof(name),"/dev/input/event%d",i);
        int fd=open(name,O_RDONLY|O_NONBLOCK|O_CLOEXEC);
        if (fd<0) continue;
#if YUDI_REC_PEN
        if (yp_model(fd)>=0) {close(fd);continue;}
#endif
#if YUDI_REC_KEYBOARD
        struct yk_caps c;
        if (yk_probe(fd,&c) || c.bus==BUS_VIRTUAL) {close(fd);continue;}
        const uint8_t *prop=c.prop;
        char label[64]={0};
        int volume=ioctl(fd,EVIOCGNAME(sizeof label-1),label)>0 ? yk_volume_code(&c,label) : 0;
#else
        uint8_t keys[KEY_MAX/8+1]={0}, prop[INPUT_PROP_MAX/8+1]={0};
        ioctl(fd,EVIOCGBIT(EV_KEY,sizeof(keys)),keys);
        ioctl(fd,EVIOCGPROP(sizeof(prop)),prop);
#endif
        struct input_absinfo x,y,id;
        if (pf[0].fd<0 && (path ? !strcmp(name,path) : bit(prop,INPUT_PROP_DIRECT)) &&
            !ioctl(fd,EVIOCGABS(ABS_MT_POSITION_X),&x) && x.maximum>x.minimum &&
            !ioctl(fd,EVIOCGABS(ABS_MT_POSITION_Y),&y) && y.maximum>y.minimum &&
            !ioctl(fd,EVIOCGABS(ABS_MT_TRACKING_ID),&id)) {
            in->x=x; in->y=y;
            pf[0]=(struct pollfd){fd,POLLIN,0};
#if YUDI_REC_KEYBOARD
        } else if ((!up && volume==KEY_VOLUMEUP) || (!down && volume==KEY_VOLUMEDOWN)) {
            in->volume[n-1]=volume;
#if YUDI_REC_ACCESSIBILITY
            if (volume==KEY_VOLUMEUP) ya11y_open(&in->shortcut,fd);
#endif
            up|=volume==KEY_VOLUMEUP;
            down|=volume==KEY_VOLUMEDOWN;
            pf[n++]=(struct pollfd){fd,POLLIN,0};
        } else close(fd);
#else
        } else if (bit(keys,KEY_VOLUMEUP)||bit(keys,KEY_VOLUMEDOWN)) {
            pf[n++]=(struct pollfd){fd,POLLIN,0};
        } else {close(fd); continue;}
        up|=bit(keys,KEY_VOLUMEUP); down|=bit(keys,KEY_VOLUMEDOWN);
#endif
    }
    if (pf[0].fd<0 || !up || !down) {errno=ENODEV;return -1;}
    return n;
}

static int listen_private(const char *path) {
    struct sockaddr_un addr={.sun_family=AF_UNIX};
    if (!path || strlen(path)>=sizeof(addr.sun_path) || strncmp(path,"/tmp/",5)) return -1;
    char dir[sizeof(addr.sun_path)];
    strcpy(dir,path);
    char *slash=strrchr(dir,'/');
    *slash=0;
    struct stat st;
    if (lstat(dir,&st) || !S_ISDIR(st.st_mode) || st.st_uid!=geteuid() ||
        (st.st_mode&0777)!=0700) return -1;
    strcpy(addr.sun_path,path);
    int fd=socket(AF_UNIX,SOCK_STREAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
    if (fd<0) return -1;
    if (bind(fd,(struct sockaddr *)&addr,sizeof(addr))) {close(fd);return -1;}
    if (listen(fd,1)) {unlink(path);close(fd);return -1;}
    return fd;
}

static int run(struct panel *p,const char *path,const char *touch) {
    struct client cl={.index=MAP_FAILED};
    for (int i=0;i<CHANNELS;++i) cl.fd[i]=cl.peer[i]=-1;
    struct input input={0};
#if YUDI_REC_AUDIO
    struct ya_output audio={.stop=-1};
#endif
#if YUDI_REC_KEYBOARD
    struct yk_hotplug hub={0};
#endif
#if YUDI_REC_PEN
    struct yp_reader pens={0};
#endif
    struct pollfd pf[3+1+MAX_KEYS+ACCESSORY_FDS+PEN_FDS];
    for (unsigned i=0;i<COUNT(pf);++i) pf[i]=(struct pollfd){-1,POLLIN,0};
    int lfd=-1, control=-1, fence=-1;
    int n=open_input(&input,pf+3,touch);
    if (n<0) {perror("input");goto out;}
    lfd=listen_private(path);
    if (lfd<0) {perror("listen");goto out;}
    printf("YUDI_NATIVE_READY width=%d height=%d hz=%u planes=%u slots=%d left=%u right=%u\n",
           WIDTH,HEIGHT,p->hz,p->count,SLOTS,p->planes[0].id,p->planes[1].id);
    while (!stopping) {
        pf[0].fd=control<0 ? lfd : control;
        pf[1].fd=fence<0 ? cl.fd[FENCE] : fence;
        pf[2].fd=cl.fd[DATA];
        // Keep evdev live during guest boot, idle, and render-fence waits.
        int ready=poll(pf,3+n+ACCESSORY_FDS+PEN_FDS,250);
        if (stopping) break;
        if (ready<0 && errno==EINTR) continue;
        if (ready<0) goto out;
#if YUDI_REC_KEYBOARD
        if (hub.dir && yk_resume(&hub,cl.fd[DATA])) {
            close_fd(&cl.fd[DATA]);
            goto out;
        }
#endif
        if (!ready) continue;
        if (pf[0].revents) {
            if (control>=0) {puts("YUDI_NATIVE_BRIDGE_CLOSED");goto out;}
            control=accept4(lfd,NULL,NULL,SOCK_CLOEXEC);
            if (control<0 || accept_producer(&cl,p,control)) {perror("handshake");goto out;}
            close_fd(&lfd);
#if YUDI_REC_AUDIO
            (void)ya_launch(&audio,&cl.fd[AUDIO],getenv("YUDI_REC_PLAYBACK"));
#endif
#if YUDI_REC_KEYBOARD
            if (yk_start(&hub,pf+3+n,cl.fd[DATA],"/dev/input")) goto out;
#endif
#if YUDI_REC_PEN
            bool shared_watch=false;
#if YUDI_REC_KEYBOARD
            shared_watch=pf[3+n+YK_WATCH].fd>=0;
#endif
            if (yp_start(&pens,pf+3+n+ACCESSORY_FDS,cl.fd[DATA],"/dev/input",shared_watch)) {
                close_fd(&cl.fd[DATA]);
                goto out;
            }
#endif
        }
        if (pf[1].revents) {
            if (!(pf[1].revents&POLLIN)) {puts("YUDI_NATIVE_FENCE_CLOSED");goto out;}
            if (fence<0 && completion(&cl,&fence)) {perror("completion");goto out;}
            if (fence<0 || fence==pf[1].fd) {
                if (present(&cl,p,&fence)) {perror("present");goto out;}
#if YUDI_REC_ACCESSIBILITY
                if (cl.flips==1) input.shortcut.earliest=(int64_t)(cl.last_report_ns/1000)+1;
#endif
            }
        }
        if (pf[2].revents) {
            char discard[512];
            if (recv(pf[2].fd,discard,sizeof(discard),MSG_DONTWAIT)<=0) goto out;
        }
        for (int i=3; i<3+n; ++i) if (pf[i].revents) {
            struct input_event batch[32];
            ssize_t bytes=read(pf[i].fd,batch,sizeof(batch));
            if (bytes<0 && (errno==EINTR || errno==EAGAIN)) continue;
            if (bytes<=0 || bytes%(ssize_t)sizeof(batch[0])) goto out;
            for (int j=0;j<bytes/(ssize_t)sizeof(batch[0]);++j)
                if (builtin_event(&input,&batch[j],i-3,cl.fd[DATA])) {
#if YUDI_REC_KEYBOARD || YUDI_REC_PEN
                    // A short touch packet invalidates the shared stream.
                    close_fd(&cl.fd[DATA]);
#endif
                    goto out;
                }
        }
#if YUDI_REC_PEN
        bool changed=false;
#if YUDI_REC_KEYBOARD
        // Observe the notification before the keyboard reader consumes it.
        changed=(pf[3+n+YK_WATCH].revents&POLLIN)!=0;
#endif
        if (pens.dir && yp_dispatch(&pens,pf+3+n+ACCESSORY_FDS,cl.fd[DATA],changed)) {
            close_fd(&cl.fd[DATA]);
            goto out;
        }
#endif
#if YUDI_REC_KEYBOARD
        if (hub.dir && yk_dispatch(&hub,pf+3+n,cl.fd[DATA])) {
            close_fd(&cl.fd[DATA]);
            goto out;
        }
#if YUDI_REC_ACCESSIBILITY
        bool busy=input.request || input.down || input.downkey || input.drop ||
                  pf[3].revents || pf[3+n+YK_DEVICE].revents || pf[3+n+YK_WATCH].revents;
#if YUDI_REC_PEN
        busy=busy || pens.active;
#endif
        if (ya11y_flush(&input.shortcut,&hub.keys,cl.fd[DATA],busy)) {
            close_fd(&cl.fd[DATA]);
            goto out;
        }
#endif
#endif
    }
out:
#if YUDI_REC_PEN
    if (pens.dir && yp_stop(&pens,pf+3+n+ACCESSORY_FDS,cl.fd[DATA])) close_fd(&cl.fd[DATA]);
#endif
#if YUDI_REC_KEYBOARD
    if (hub.dir && !hub.keys.broken && cl.fd[DATA]>=0) yk_release(&hub.keys,cl.fd[DATA]);
#endif
    if (lfd>=0 || control>=0) unlink(path);
    close_fd(&fence);close_fd(&control);close_fd(&lfd);
#if YUDI_REC_AUDIO
    ya_stop(&audio);
#endif
    release(&cl);
    for (unsigned i=3;i<COUNT(pf);i++) close_fd(&pf[i].fd);
    return stopping ? 0 : 1;
}

int main(int argc,char **argv) {
    if (argc<2 || argc>4) return 2;
    umask(0077);
    setvbuf(stdout,NULL,_IOLBF,0);
    struct sigaction action={.sa_handler=stop};
    sigemptyset(&action.sa_mask);
    sigaction(SIGTERM,&action,NULL);sigaction(SIGINT,&action,NULL);
    struct panel p;
    for (int i=0;i<8;++i) {
        char card[48];
        snprintf(card,sizeof(card),"/dev/dri/card%d",i);
        if (!setup(&p,argc>2 ? argv[2] : card)) {
            int rc=run(&p,argv[1],argc>3 ? argv[3] : NULL);
            if (panel_close(&p)) rc=1;
            printf("YUDI_NATIVE_EXIT status=%d\n",rc);
            return rc;
        }
        if (p.fd>=0) perror("KMS setup");
        panel_close(&p);
        if (argc>2 || stopping) break;
    }
    fputs("no available yudi DSI pipeline\n",stderr);
    return 1;
}
