// SPDX-License-Identifier: GPL-3.0-or-later
// Run the real xnufb reader, scaler and KMS transaction builder. Only DRM
// and DMA sync are fixtures. The two desktop buffers never have CPU maps.
#define _GNU_SOURCE
#include <assert.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#include <linux/dma-buf.h>
static int fake_ioctl(int fd, unsigned long op, void *data);
#define ioctl fake_ioctl
#include "../tools/boot-native/kms.h"
static int64_t now;
static int64_t yt_now(void) {return now;}
#include "../source/xnulinux/shared_scanout.h"
#include "../tools/boot-menu/trackpad/cursor-plane.h"

static int commits, tests, fallback, front, fail, disabled;
static unsigned left, top, main_fb;

static int fake_ioctl(int fd,unsigned long op,void *data)
{
    (void)fd;
    if (op==DMA_BUF_IOCTL_SYNC || op==DRM_IOCTL_MODE_RMFB || op==DRM_IOCTL_GEM_CLOSE) return 0;
    assert(op==DRM_IOCTL_MODE_ATOMIC);
    struct drm_mode_atomic *a=data;
    uint32_t *ids=(void *)(uintptr_t)a->objs_ptr,*n=(void *)(uintptr_t)a->count_props_ptr;
    uint64_t *v=(void *)(uintptr_t)a->prop_values_ptr;
    bool overlay=ids[0]==110;
    assert(a->count_objs==3u+overlay);
    assert(ids[overlay+1]==78 && ids[overlay+2]==107);
    unsigned off=overlay ? n[0] : 0;
    assert(v[off]==156 && v[off+1]==v[off+2]);
    main_fb=v[off+1];
    if (!overlay) {fallback++;return 0;}
    if (!v[0]) {assert(n[0]==2 && !v[1]);disabled++;return 0;}
    assert(n[0]==13 && v[1]==156 && v[4]==(288<<16) && v[5]==(288<<16));
    assert(v[6]+288<=WIDTH && v[7]+288<=HEIGHT && v[8]==288 && v[9]==288);
    assert(v[10]==1 && v[11]==255 && v[12]==2);
    if (a->flags&DRM_MODE_ATOMIC_TEST_ONLY) {tests++;return 0;}
    if (fail) {errno=EINVAL;return -1;}
    commits++;
    left=v[6];top=v[7];front=v[0];
    return 0;
}

static struct yc_frame packet;
static void send_frame(struct yc_plane *c, int x,int y, int show)
{
    packet.header=(struct yc_header){YC_MAGIC,packet.header.serial+1,show,35,x,y};
    assert(pwrite(c->input,&packet,sizeof(packet),0)==sizeof(packet));
    now+=9000;
}

int main(void)
{
    assert(yc_layout_ok(128,128,512,32,65568));
    assert(!yc_layout_ok(128,128,512,32,65567));
    assert(!yc_layout_ok(128,128,UINT64_MAX,1,100));
    assert(!yc_layout_ok(128,128,512,UINT64_MAX,0));
    assert(!yc_layout_ok(128,128,511,0,65536));
    struct panel p={.fd=42,.count=2,.planes={{.id=78},{.id=107}},
                    .scanning=1,.conn=18,.crtc=156,.route=1,.fb={21,22}};
    p.planes[0].prop[0]=p.planes[1].prop[0]=22;
    static struct yc_plane c;
    c.input=memfd_create("cursor",MFD_CLOEXEC);
    c.id=110;
    for (unsigned j=0;j<COUNT(c.key);++j) c.key[j]=j+1;
    for (unsigned i=0;i<2;++i) {
        c.buf[i].fb=41+i;c.buf[i].fd=-1;
        c.buf[i].map=mmap(NULL,YC_BYTES,PROT_READ|PROT_WRITE,MAP_ANONYMOUS|MAP_PRIVATE,-1,0);
        assert(c.buf[i].map!=MAP_FAILED);
    }
    assert(!yc_submit(&c,&p,0,41,0,0,1));
    assert(!yc_submit(&c,&p,0,42,(WIDTH-YC_PIXELS)/2,100,1));
    assert(!yc_submit(&c,&p,0,41,WIDTH-YC_PIXELS,HEIGHT-YC_PIXELS,1));
    assert(tests==3 && commits==0);
    c.checked=true;
    packet.bgra[0]=0x80204040;
    packet.bgra[YC_SIDE*YC_SIDE-1]=0xfff08010;
    send_frame(&c,0,0,1);
    assert(!yc_flip(&c,&p,0,false) && front==42 && main_fb==21 && !left && !top);
    assert(c.buf[1].map[0]==0x80204040 && c.buf[1].map[287*YC_PITCH+287]==0xfff08010);
    assert(yc_wait(&c,250)==8 && yc_wait(&c,4)==4);
    now+=9000;
    assert(!yc_flip(&c,&p,0,false) && commits==1);
    packet.bgra[0]=0;
    send_frame(&c,576,100,1);
    assert(!yc_flip(&c,&p,0,false) && front==41 && left==1296 && top==225 && main_fb==21);
    assert(!c.buf[0].map[0] && c.buf[1].map[0]==0x80204040);
    send_frame(&c,1152,672,1);
    assert(!yc_flip(&c,&p,1,true) && left==2592 && top==1512 && main_fb==22 && commits==3);
    send_frame(&c,1153,672,1);
    assert(!yc_flip(&c,&p,1,false) && commits==3);
    send_frame(&c,1,1,1);
    assert(!ftruncate(c.input,sizeof(packet.header)));
    assert(!yc_flip(&c,&p,1,false) && commits==3);
    send_frame(&c,0,0,0);
    assert(!yc_flip(&c,&p,1,false) && disabled==1 && !c.visible);
    send_frame(&c,679,672,1);
    assert(!yc_flip(&c,&p,1,false) && commits==4 && left==1528 && c.visible);
    // The same version can move with only a new header. No new upload.
    p.direct=1;
    unsigned uploads=c.uploads;
    int previous=front;
    send_frame(&c,320,200,1);
    assert(!ftruncate(c.input,sizeof(packet.header)));
    assert(!yc_flip(&c,&p,0,false) && front==previous && left==720 && top==450);
    assert(c.uploads==uploads && c.moves==1);
    send_frame(&c,420,200,1);
    packet.header.surface++;
    assert(pwrite(c.input,&packet,sizeof(packet),0)==sizeof(packet));
    assert(!yc_flip(&c,&p,0,false) && front!=previous && c.uploads==uploads+1);
    p.direct=0;
    fail=1;
    send_frame(&c,840,512,1);
    assert(!yc_flip(&c,&p,0,true) && disabled==2 && c.disabled && fallback==1 && main_fb==21);
    assert(!yc_flip(&c,&p,1,true) && fallback==2 && main_fb==22);
    yc_close(&c,&p,1);
    puts("cursor: layout alpha corners seam hide retry fallback OK");
}
