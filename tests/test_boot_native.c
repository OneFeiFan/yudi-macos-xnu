// SPDX-License-Identifier: GPL-3.0-or-later
// Real upstream Anland producer in a second process. Only GPU, KMS and evdev
// hardware are fixtures. Each buffer is identified by the actual shared fd.
#define _GNU_SOURCE
#include <time.h>
static int fake_clock(clockid_t,struct timespec *);
#define clock_gettime fake_clock
#define main display_program
#include "../tools/boot-native/native.c"
#undef main
#undef clock_gettime
#include <assert.h>
#include <stdarg.h>
#include <stdlib.h>
#include <sys/wait.h>
#include "anland_device.h"

// Three physical presses on Calculator. Button centres were measured from
// the scanout, independently of the event8 coordinates. Allow finger jitter.
static const struct {int x,y,cx,cy;} nvt[]={
    {13183,3087,508,984}, // 7
    {12943,4869,756,984}, // 9
    {9151,3162,508,1228}, // 1
};
static int flip_count, can_flip, bad_sync;
static struct client *active;
static int samples;
static int fake_clock(clockid_t id,struct timespec *ts) {
    // Two startup clears; a shared blit; an idle repeat. Time can be sampled
    // only after successful KMS and before the shared index changes again.
    const int seconds[]={10,11,15,20};
    assert(id==CLOCK_BOOTTIME && samples<4 && flip_count==samples+1);
    assert(active && *active->index==(unsigned)(samples%2));
    *ts=(struct timespec){.tv_sec=seconds[samples++],.tv_nsec=123};
    return 0;
}
int __wrap_ioctl(int fd,unsigned long request,...) {
    (void)fd;
    va_list a;
    va_start(a,request);
    if (request==SYNC_IOC_FILE_INFO) {
        struct sync_file_info *s=va_arg(a,struct sync_file_info *);
        s->status=bad_sync ? -EIO : 1;
        va_end(a);
        return 0;
    }
    assert(request==DRM_IOCTL_MODE_ATOMIC);
    struct drm_mode_atomic *t=va_arg(a,struct drm_mode_atomic *);
    va_end(a);
    assert(!(t->flags&DRM_MODE_ATOMIC_NONBLOCK));
    assert(t->flags&DRM_MODE_ATOMIC_ALLOW_MODESET);
    uint32_t *counts=(void *)(uintptr_t)t->count_props_ptr;
    uint64_t *values=(void *)(uintptr_t)t->prop_values_ptr;
    if (t->flags&DRM_MODE_ATOMIC_TEST_ONLY) {
        assert(t->count_objs==4 && counts[2]==11 && counts[3]==11);
        assert(values[5]==0 && values[16]==((WIDTH/2)<<16));
        assert(values[7]==((WIDTH/2)<<16) && values[18]==((WIDTH/2)<<16));
        return 0;
    }
    if (!can_flip) return -1;
    if (flip_count==0) assert(t->count_objs==4 && values[3]==30 && values[14]==30);
    else if (flip_count<4) {
        assert(t->count_objs==3 && counts[0]==1 && values[0]==2);
        assert(values[1]==30u+(unsigned)(flip_count%2) && values[2]==values[1]);
    } else assert(t->count_objs==4 && !values[0] && !values[3] && !values[5]);
    flip_count++;
    return 0;
}

static int matches(int left,int right) {
    struct stat a,b;
    assert(!fstat(left,&a) && !fstat(right,&b));
    return a.st_dev==b.st_dev && a.st_ino==b.st_ino;
}
static void producer(const char *path, struct panel *p) {
    anland_device *dev=anland_device_open(path);
    assert(dev && !strcmp(anland_device_socket_path(dev),path));
    for (int i=0;i<1000 && anland_device_connect(dev);++i) usleep(1000);
    assert(anland_device_is_connected(dev) && anland_device_fb_count(dev)==SLOTS);
    anland_device_output_t out;
    assert(anland_device_get_outputs(dev,&out,1)==1 && out.connected);
    assert(out.width==WIDTH && out.height==HEIGHT && out.refresh_mhz==60000);
    for (int i=0;i<SLOTS;++i) {
        anland_device_fb_t b;
        assert(!anland_device_get_drm_fb(dev,i,&b));
        assert(matches(p->dma[i],b.fd) && b.stride==PITCH && b.format==DRM_FORMAT_XBGR8888);
        assert(b.width==WIDTH && b.height==HEIGHT && !b.modifier && !b.offset);
        close(b.fd);
    }
    for (int pass=0;pass<5;pass++) {
        eventfd_t token;
        assert(anland_device_poll_buffer_ready(dev,1000)==1);
        assert(!eventfd_read(anland_device_buffer_ready_fd(dev),&token) && token==1);
        assert(anland_device_current_fb_raw(dev)==pass%2);
        assert(!anland_device_commit(dev,pass%2));
        int sync=pass==3 ? -1 : eventfd(1,EFD_CLOEXEC);
        assert(!anland_device_pageflip(dev,sync,NULL,NULL));
        if (!pass) {
            for (int i=0;i<2;++i) {
                anland_device_input_t ev;
                assert(anland_device_poll_input(dev,&ev,2000)==1);
                assert(ev.type==ANLAND_DEVICE_IN_TOUCH && ev.touch.action==i);
                assert(ev.touch.x==WIDTH-1 && ev.touch.y==HEIGHT-1);
            }
            for (unsigned j=0;j<COUNT(nvt);j++) for (int i=0;i<2;i++) {
                anland_device_input_t ev;
                assert(anland_device_poll_input(dev,&ev,2000)==1);
                assert(ev.type==ANLAND_DEVICE_IN_TOUCH && ev.touch.action==i);
                float dx=ev.touch.x-nvt[j].cx,dy=ev.touch.y-nvt[j].cy;
                assert(dx*dx+dy*dy<36*36);
            }
        }
    }
    anland_device_close(dev);
}
static void feed(struct input *in,int fd,int type,int code,int value) {
    struct input_event ev={.type=type,.code=code,.value=value};
    assert(!sample(in,&ev,1,fd));
}

int main(void) {
    alarm(10);
    struct drm_mode_modeinfo modes[]={
        {.hdisplay=WIDTH,.vdisplay=HEIGHT,.vrefresh=60,.vtotal=3892},
        {.hdisplay=WIDTH,.vdisplay=HEIGHT,.vrefresh=120,.vtotal=1946,.type=DRM_MODE_TYPE_PREFERRED}
    };
    assert(panel_mode(modes,2)==&modes[1]);
    assert(panel_mode(&modes[1],1)->vtotal==1946);
    modes[1].type=0;
    assert(panel_mode(modes,2)==&modes[0] && !panel_mode(modes,0));
    modes[0].hdisplay=WIDTH/2;
    assert(!panel_mode(modes,2));
    struct panel p={.fd=1000,.dma={-1,-1},.fb={30,31},.conn=1,.crtc=2,.route=3,
        .mode=4,.active=5,.blob=6,.hz=120,.count=2};
    for (int i=0;i<2;i++) {
        p.planes[i].id=10+i;
        for (int j=0;j<11;j++) p.planes[i].prop[j]=j+1;
        p.dma[i]=memfd_create("target",MFD_CLOEXEC);
        assert(p.dma[i]>=0);
    }
    char dir[]="/tmp/yudi-scanout-XXXXXX", path[96];
    assert(mkdtemp(dir));
    snprintf(path,sizeof(path),"%s/display.sock",dir);
    assert(listen_private("/tmp/not-private.sock")==-1);
    int listener=listen_private(path);
    assert(listener>=0);
    pid_t child=fork();
    assert(child>=0);
    if (!child) {
        close(listener);
        producer(path,&p);
        _exit(0);
    }
    struct pollfd accept_poll={listener,POLLIN,0};
    assert(poll(&accept_poll,1,2000)>0);
    int sock=accept(listener,NULL,NULL);
    assert(sock>=0);
    close(listener);unlink(path);rmdir(dir);
    struct client cl={.index=MAP_FAILED};
    for (int i=0;i<CHANNELS;++i) cl.fd[i]=cl.peer[i]=-1;
    assert(!accept_producer(&cl,&p,sock));
    p.count=1;
    assert(commit(&p,0,1)<0 && !p.scanning);
    p.count=2;
    assert(!commit(&p,0,1) && !p.scanning);
    active=&cl;
    for (int i=0;i<5;++i) {
        int sync=-1;
        assert(!completion(&cl,&sync));
        assert((sync<0)==(i==3));
        if (!i) {
            struct input in={.x={.maximum=900},.y={.maximum=1420}};
            feed(&in,cl.fd[DATA],EV_ABS,ABS_MT_TRACKING_ID,1);
            feed(&in,cl.fd[DATA],EV_ABS,ABS_MT_POSITION_X,0);
            feed(&in,cl.fd[DATA],EV_ABS,ABS_MT_POSITION_Y,1420);
            feed(&in,cl.fd[DATA],EV_SYN,SYN_REPORT,0);
            feed(&in,cl.fd[DATA],EV_ABS,ABS_MT_TRACKING_ID,-1);
            feed(&in,cl.fd[DATA],EV_SYN,SYN_REPORT,0);
            in=(struct input){.x={.maximum=28799},.y={.maximum=17999}};
            for (unsigned j=0;j<COUNT(nvt);j++) {
                feed(&in,cl.fd[DATA],EV_ABS,ABS_MT_TRACKING_ID,2+j);
                feed(&in,cl.fd[DATA],EV_ABS,ABS_MT_POSITION_X,nvt[j].x);
                feed(&in,cl.fd[DATA],EV_ABS,ABS_MT_POSITION_Y,nvt[j].y);
                feed(&in,cl.fd[DATA],EV_SYN,SYN_REPORT,0);
                feed(&in,cl.fd[DATA],EV_ABS,ABS_MT_TRACKING_ID,-1);
                feed(&in,cl.fd[DATA],EV_SYN,SYN_REPORT,0);
            }
            feed(&in,cl.fd[DATA],EV_KEY,KEY_VOLUMEUP,1);
            assert(!in.request);
            feed(&in,cl.fd[DATA],EV_KEY,KEY_VOLUMEDOWN,1);
            assert(in.request && !stopping);
        }
        can_flip=1;
        if (i==4) bad_sync=1;
        int rc=present(&cl,&p,&sync);
        assert(sync<0 && (i==4 ? rc<0 && errno==EIO : !rc));
        if (i==1) assert(cl.last_report_ns==10000000123ULL);
        if (i==2) assert(cl.last_report_ns==15000000123ULL);
    }
    // A failed flip, an error fence or TERM must not acknowledge another
    // buffer or publish evidence that would satisfy the launcher.
    int sync=-1;
    struct pollfd token={cl.fd[READY],POLLIN,0};
    can_flip=0;
    assert(present(&cl,&p,&sync)<0);
    can_flip=1;
    stop(SIGTERM);
    assert(!present(&cl,&p,&sync));
    assert(samples==4 && cl.last_report_ns==20000000123ULL && cl.flips==4);
    assert(cl.slot==0 && *cl.index==0 && flip_count==4 && poll(&token,1,0)==0);
    assert(!commit(&p,-1,0) && !p.scanning && flip_count==5);
    release(&cl); close(sock);
    for (int i=0;i<2;i++) close(p.dma[i]);
    int status;
    assert(waitpid(child,&status,0)==child && WIFEXITED(status) && WEXITSTATUS(status)==0);
    puts("Anland ABI OK: 2 shared inodes, slots 0/1/0/1, timed flip receipts, idle reuse, sync/KMS/stop held, split KMS disable, NVT 7/9/1 + volume request");
    return 0;
}
