// SPDX-License-Identifier: MIT
// Standalone V4L2 probe. Input is one Annex-B IDR from build.sh, never a live disk.
#include <errno.h>
#include <fcntl.h>
#include <linux/dma-buf.h>
#include <linux/dma-heap.h>
#include <linux/videodev2.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

enum { W=640, H=384, MAXBUF=32 };
struct mem { int fd; void *ptr; size_t cap; };
struct queue { unsigned type, count, size, stride; struct mem mem[MAXBUF]; int running; };
static struct queue src = {.type=V4L2_BUF_TYPE_VIDEO_OUTPUT_MPLANE};
static struct queue dst = {.type=V4L2_BUF_TYPE_VIDEO_CAPTURE_MPLANE};
static int dev=-1, heap=-1;
static size_t allocated;

static int call(int fd,unsigned long op,void *p) {
    int rc;
    do rc=ioctl(fd,op,p); while(rc<0 && errno==EINTR);
    return rc;
}
static void cleanup(void) {
    struct queue *qs[]={&src,&dst};
    for (unsigned j=0;j<2;j++)
        if (qs[j]->running && call(dev,VIDIOC_STREAMOFF,&qs[j]->type)<0)
            perror("streamoff");
    if(dev>=0) close(dev);
    for (unsigned j=0;j<2;j++) for(unsigned i=0;i<qs[j]->count;i++) {
        struct mem *m=&qs[j]->mem[i];
        if(m->ptr && m->ptr!=MAP_FAILED) munmap(m->ptr,m->cap);
        if(m->cap && m->fd>=0) close(m->fd);
    }
    if(heap>=0) close(heap);
}
static void fail(const char *what) { perror(what); exit(1); }
static void check(int ok,const char *what) { if(!ok){fprintf(stderr,"%s\n",what);exit(2);} }
static void data_sync(struct mem *m,uint64_t flags) {
    struct dma_buf_sync s={.flags=flags};
    if(call(m->fd,DMA_BUF_IOCTL_SYNC,&s)<0) fail("dma sync");
}
static void describe(unsigned type) {
    struct v4l2_fmtdesc f={.type=type};
    while(f.index<64 && !call(dev,VIDIOC_ENUM_FMT,&f)) {
        printf("fmt type=%u %.4s %.32s\n",type,(char*)&f.pixelformat,f.description);
        f.index++;
    }
}
static void format(struct queue *q,uint32_t pix) {
    struct v4l2_format f={.type=q->type};
    struct v4l2_pix_format_mplane *p=&f.fmt.pix_mp;
    p->pixelformat=pix; p->width=W; p->height=H; p->num_planes=1;
    if(call(dev,VIDIOC_S_FMT,&f)<0) fail(q==&src?"set HEVC":"set NV12");
    q->size=p->plane_fmt[0].sizeimage; q->stride=p->plane_fmt[0].bytesperline;
    printf("format type=%u %.4s %ux%u planes=%u bytes=%u stride=%u\n",
           q->type,(char*)&p->pixelformat,p->width,p->height,p->num_planes,q->size,q->stride);
    check(p->pixelformat==pix && p->num_planes==1 && p->width==W && p->height==H &&
          q->size>0 && q->size<=16*1024*1024,"unsupported format or size");
    if(q==&dst) check(q->stride>=W && q->stride<=q->size/H,"unexpected output stride");
}
static void reserve(struct queue *q,unsigned count) {
    struct v4l2_requestbuffers b={.type=q->type,.memory=V4L2_MEMORY_DMABUF,.count=count};
    if(call(dev,VIDIOC_REQBUFS,&b)<0) fail("reqbufs");
    printf("buffers type=%u count=%u\n",q->type,b.count);
    check(b.count && b.count<=MAXBUF,"unsupported buffer count");
    q->count=b.count;
    for(unsigned i=0;i<q->count;i++) {
        struct mem *m=&q->mem[i];
        size_t len=(q->size+4095u)&~4095u;
        allocated+=len;
        check(allocated<=96*1024*1024,"allocation limit");
        struct dma_heap_allocation_data a={.len=len,.fd_flags=O_CLOEXEC|O_RDWR};
        if(call(heap,DMA_HEAP_IOCTL_ALLOC,&a)<0) fail("dma alloc");
        m->cap=len; m->fd=(int)a.fd;
        m->ptr=mmap(NULL,len,PROT_READ|PROT_WRITE,MAP_SHARED,m->fd,0);
        if(m->ptr==MAP_FAILED) fail("map buffer");
    }
}
static void queue_one(struct queue *q,unsigned i,unsigned used) {
    struct v4l2_plane p={.m.fd=q->mem[i].fd,.length=q->size,.bytesused=used};
    struct v4l2_buffer b={.type=q->type,.index=i,.memory=V4L2_MEMORY_DMABUF,.length=1,.m.planes=&p};
    b.timestamp.tv_usec=(i+1)*33000;
    if(call(dev,VIDIOC_QBUF,&b)<0) fail(q==&src?"queue HEVC":"queue NV12");
}
static void stream(struct queue *q) {
    if(call(dev,VIDIOC_STREAMON,&q->type)<0) fail(q==&src?"start HEVC":"start NV12");
    q->running=1;
}
// Qualcomm closes the old capture sequence with an empty LAST buffer.
// Keep OUTPUT queued. Re-read the coded dimensions and rebuild CAPTURE only.
static void reconfigure(void) {
    if(call(dev,VIDIOC_STREAMOFF,&dst.type)<0) fail("capture off");
    dst.running=0;
    struct v4l2_requestbuffers b={.type=dst.type,.memory=V4L2_MEMORY_DMABUF};
    if(call(dev,VIDIOC_REQBUFS,&b)<0) fail("release capture");
    for(unsigned i=0;i<dst.count;i++) {
        struct mem *m=&dst.mem[i];
        munmap(m->ptr,m->cap);
        close(m->fd);
        allocated-=m->cap;
        *m=(struct mem){0};
    }
    dst.count=0;
    struct v4l2_format f={.type=dst.type};
    if(call(dev,VIDIOC_G_FMT,&f)<0) fail("get capture");
    struct v4l2_pix_format_mplane *p=&f.fmt.pix_mp;
    printf("new sequence %.4s %ux%u planes=%u bytes=%u stride=%u\n",(char*)&p->pixelformat,
            p->width,p->height,p->num_planes,p->plane_fmt[0].sizeimage,p->plane_fmt[0].bytesperline);
    check(p->width==W && p->height==H,"wrong dimensions");
    format(&dst,V4L2_PIX_FMT_NV12);
    reserve(&dst,12);
    stream(&dst);
    for(unsigned i=0;i<dst.count;i++) queue_one(&dst,i,0);
}
static int result(int changed,uint8_t *picture) {
    struct v4l2_plane p={0};
    struct v4l2_buffer b={.type=dst.type,.memory=V4L2_MEMORY_DMABUF,.length=1,.m.planes=&p};
    if(call(dev,VIDIOC_DQBUF,&b)<0) fail("dequeue NV12");
    printf("frame index=%u bytes=%u offset=%u flags=%#x\n",b.index,p.bytesused,p.data_offset,b.flags);
    if(changed && !p.bytesused && (b.flags & V4L2_BUF_FLAG_LAST)) {
        reconfigure();
        return 0;
    }
    check(b.index<dst.count && !(b.flags&V4L2_BUF_FLAG_ERROR) &&
          p.bytesused<=dst.size && p.bytesused>=H*dst.stride &&
          p.data_offset<=p.bytesused-H*dst.stride,"invalid frame");
    struct mem *m=&dst.mem[b.index];
    data_sync(m,DMA_BUF_SYNC_START|DMA_BUF_SYNC_READ);
    const uint8_t *y=(uint8_t *)m->ptr+p.data_offset;
    unsigned good=0,total=0;
    for(unsigned r=16;r<H;r+=32) for(unsigned c=16;c<W;c+=32) {
        int expected=(c<W/2 ? 64 : 176)+(r<H/2 ? 0 : 24);
        if(abs(y[r*dst.stride+c]-expected)<=3) good++;
        total++;
    }
    if(picture) {
        // This fixture has exactly 384 scanlines and no Venus UV padding.
        check(dst.stride==W && p.bytesused-p.data_offset==W*H*3/2,"nonlinear NV12 fixture");
        memcpy(picture,y,W*H*3/2);
    }
    data_sync(m,DMA_BUF_SYNC_END|DMA_BUF_SYNC_READ);
    printf("YUDI_VIDC_LUMA verified=%u total=%u\n",good,total);
    check(good==total && total==240,"luma mismatch");
    return 1;
}

static void vidc_start(const char *node,int heic,int decode) {
    atexit(cleanup);
    dev=open(node,O_RDWR|O_NONBLOCK|O_CLOEXEC);
    if(dev<0) fail("open device");
    struct v4l2_capability c={0};
    if(call(dev,VIDIOC_QUERYCAP,&c)<0) fail("querycap");
    printf("device=%.16s card=%.32s capabilities=%#x\n",c.driver,c.card,c.capabilities);
    describe(src.type); describe(dst.type);
    if(!decode) return;
    check(!strncmp((char *)c.driver,"msm_vidc_driver",sizeof c.driver) &&
          !strncmp((char *)c.card,"msm_vidc_decoder",sizeof c.card),"unexpected fixture or codec node");
    heap=open("/dev/dma_heap/system",O_RDWR|O_CLOEXEC);
    if(heap<0) fail("open system heap");
    struct v4l2_event_subscription sub={.type=V4L2_EVENT_SOURCE_CHANGE};
    if(call(dev,VIDIOC_SUBSCRIBE_EVENT,&sub)<0) perror("source events");
    format(&src,heic ? v4l2_fourcc('H','E','I','C') : V4L2_PIX_FMT_HEVC); format(&dst,V4L2_PIX_FMT_NV12);
    reserve(&src,6); reserve(&dst,12);
    stream(&src); stream(&dst);
    for(unsigned i=0;i<dst.count;i++) queue_one(&dst,i,0);
}

int vidc_decode(const char *node,int heic,const uint8_t *data,unsigned used,uint8_t *picture) {
    vidc_start(node,heic,data!=NULL);
    if(!data) return 0;
    check(used>16 && used<65536 && used<=src.size,"input too large");
    for(unsigned i=0;i<src.count;i++) {
        struct mem *m=&src.mem[i];
        data_sync(m,DMA_BUF_SYNC_START|DMA_BUF_SYNC_WRITE);
        memcpy(m->ptr,data,used);
        data_sync(m,DMA_BUF_SYNC_END|DMA_BUF_SYNC_WRITE);
        queue_one(&src,i,used);
    }
    int changed=0;
    for(unsigned j=0;j<5;j++) {
        struct pollfd f={.fd=dev,.events=POLLIN|POLLPRI};
        int n=poll(&f,1,2500);
        if(n<0) fail("poll");
        check(n>0,"decode timeout");
        if(f.revents&POLLPRI) {
            struct v4l2_event e={0};
            if(call(dev,VIDIOC_DQEVENT,&e)<0) fail("event");
            if(e.type==V4L2_EVENT_SOURCE_CHANGE) changed=1;
            printf("event type=%u changes=%u\n",e.type,e.u.src_change.changes);
        }
        if(f.revents&POLLIN) {if(result(changed,picture)) return 0;changed=0;continue;}
        check(!(f.revents&(POLLERR|POLLHUP|POLLNVAL)),"device error");
    }
    check(0,"missing frame");
    return 2;
}

#ifndef VIDC_WORKER
int main(int argc,char **argv) {
    setvbuf(stdout,NULL,_IOLBF,0);
    int heic=argc==4 && !strcmp(argv[3],"heic");
    check(argc==2||argc==3||heic,"usage: vidc-test /dev/videoN [test.hevc | image.annexb heic]");
    if(argc==2) return vidc_decode(argv[1],0,NULL,0,NULL);
    uint8_t data[65536];
    FILE *input=fopen(argv[2],"rb");
    if(!input) fail("open image");
    unsigned used=fread(data,1,sizeof(data),input);
    check(!ferror(input)&&feof(input)&&used>16&&used<sizeof(data),"invalid test frame");
    fclose(input);
    return vidc_decode(argv[1],heic,data,used,NULL);
}
#endif
