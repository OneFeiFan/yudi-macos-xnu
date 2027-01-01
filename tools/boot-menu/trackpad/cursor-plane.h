// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include "CursorPlane.h"
#include <linux/dma-buf.h>

// UI1 is 128x128 BGRA in the 1280x800 desktop. Upscale only that small
// canvas. Qualcomm's spare RGB plane then needs no hardware scaler.
enum { YC_PIXELS = YC_SIDE * WIDTH / YC_WIDTH, YC_PITCH = (YC_PIXELS + 63) & ~63,
       YC_BYTES = YC_PITCH * YC_PIXELS * 4 };
_Static_assert(WIDTH * YC_HEIGHT == HEIGHT * YC_WIDTH &&
               YC_PIXELS * YC_WIDTH == YC_SIDE * WIDTH, "fixed desktop scale");
struct yc_buffer { int fd; uint32_t gem, fb; uint32_t *map; };
struct yc_plane {
    int input, front;
    uint32_t id, key[13], seen;
    int64_t next, active;
    bool disabled, visible, checked;
    struct yc_buffer buf[2];
    struct yc_frame frame;
    uint32_t glyph;
    unsigned moves, uploads;
};

static unsigned yc_position(unsigned n)
{
    return (n * WIDTH + YC_WIDTH/2) / YC_WIDTH;
}

static void yc_scale(uint32_t *out, const uint32_t *in)
{
    for (unsigned y=0; y<YC_PIXELS; ++y) {
        unsigned row = (2*y+1)*YC_SIDE/(2*YC_PIXELS);
        for (unsigned x=0; x<YC_PIXELS; ++x)
            out[y*YC_PITCH+x] = in[row*YC_SIDE + (2*x+1)*YC_SIDE/(2*YC_PIXELS)];
    }
}

static bool yc_alloc(struct panel *p, int heap, struct yc_buffer *b)
{
    struct dma_heap_allocation_data a={.len=(YC_BYTES+65535u)&~65535u, .fd_flags=O_RDWR|O_CLOEXEC};
    if (ioctl(heap,DMA_HEAP_IOCTL_ALLOC,&a)) return false;
    b->fd=(int)a.fd;
    struct drm_prime_handle h={.fd=b->fd};
    if (ioctl(p->fd,DRM_IOCTL_PRIME_FD_TO_HANDLE,&h)) return false;
    b->gem=h.handle;
    struct drm_mode_fb_cmd2 fb={.width=YC_PIXELS,.height=YC_PIXELS,
        .pixel_format=DRM_FORMAT_ARGB8888,.handles={b->gem},.pitches={YC_PITCH*4}};
    if (ioctl(p->fd,DRM_IOCTL_MODE_ADDFB2,&fb)) return false;
    b->fb=fb.fb_id;
    b->map=mmap(NULL,YC_BYTES,PROT_READ|PROT_WRITE,MAP_SHARED,b->fd,0);
    return b->map!=MAP_FAILED;
}

static bool yc_write(struct yc_buffer *b,const struct yc_frame *frame)
{
    struct dma_buf_sync sync={.flags=DMA_BUF_SYNC_START|DMA_BUF_SYNC_WRITE};
    if (ioctl(b->fd,DMA_BUF_IOCTL_SYNC,&sync)) return false;
    yc_scale(b->map,frame->bgra);
    sync.flags=DMA_BUF_SYNC_END|DMA_BUF_SYNC_WRITE;
    return !ioctl(b->fd,DMA_BUF_IOCTL_SYNC,&sync);
}

static int yc_submit(const struct yc_plane *c, struct panel *p, int desktop,
                     uint32_t fb, unsigned x, unsigned y, int test)
{
    struct transaction t={0};
    // SDE blend_op=2 is premultiplied. ARGB8888 is BGRA in little endian.
    const uint64_t v[]={fb,fb?p->crtc:0,0,0,YC_PIXELS<<16,YC_PIXELS<<16,
                        x,y,YC_PIXELS,YC_PIXELS,1,255,2};
    for (unsigned i=0; i<(fb ? COUNT(v) : 2); ++i)
        if (put(&t,c->id,c->key[i],v[i])) return -1;
    return commit_planes(p,desktop,test,t);
}

static bool yc_setup(struct yc_plane *c, struct panel *p, int desktop)
{
    uint32_t planes[64], crtcs[32];
    struct drm_mode_get_plane_res pr={.plane_id_ptr=PTR(planes),.count_planes=COUNT(planes)};
    struct drm_mode_card_res cr={.crtc_id_ptr=PTR(crtcs),.count_crtcs=COUNT(crtcs)};
    if (ioctl(p->fd,DRM_IOCTL_MODE_GETPLANERESOURCES,&pr) || pr.count_planes>COUNT(planes) ||
        ioctl(p->fd,DRM_IOCTL_MODE_GETRESOURCES,&cr) || cr.count_crtcs>COUNT(crtcs)) return false;
    unsigned bit=0;
    while (bit<cr.count_crtcs && crtcs[bit]!=p->crtc) ++bit;
    if (bit==cr.count_crtcs) return false;
    int heap=open("/dev/dma_heap/system",O_RDONLY|O_CLOEXEC);
    if (heap<0) return false;
    bool ok=yc_alloc(p,heap,&c->buf[0]) && yc_alloc(p,heap,&c->buf[1]);
    close(heap);
    if (!ok) return false;
    const char *names[]={"FB_ID","CRTC_ID","SRC_X","SRC_Y","SRC_W","SRC_H",
                         "CRTC_X","CRTC_Y","CRTC_W","CRTC_H","zpos","alpha","blend_op"};
    for (unsigned i=0; i<pr.count_planes; ++i) {
        if (planes[i]==p->planes[0].id || planes[i]==p->planes[1].id) continue;
        uint32_t formats[256];
        struct drm_mode_get_plane pl={.plane_id=planes[i],.format_type_ptr=PTR(formats),
                                      .count_format_types=COUNT(formats)};
        if (ioctl(p->fd,DRM_IOCTL_MODE_GETPLANE,&pl) || pl.crtc_id || pl.fb_id ||
            !(pl.possible_crtcs & (1u<<bit)) || pl.count_format_types>COUNT(formats)) continue;
        unsigned j=0;
        while (j<pl.count_format_types && formats[j]!=DRM_FORMAT_ARGB8888) ++j;
        if (j==pl.count_format_types) continue;
        memset(c->key,0,sizeof(c->key));
        if (discover_props(p->fd,planes[i],DRM_MODE_OBJECT_PLANE,names,c->key,COUNT(names)) ||
            !c->key[10]) continue;
        c->id=planes[i];
        if (yc_submit(c,p,desktop,c->buf[0].fb,0,0,1) ||
            yc_submit(c,p,desktop,c->buf[1].fb,(WIDTH-YC_PIXELS)/2,100,1) ||
            yc_submit(c,p,desktop,c->buf[0].fb,WIDTH-YC_PIXELS,HEIGHT-YC_PIXELS,1)) continue;
        printf("YUDI_CURSOR_TEST_OK plane=%u size=%d\n",c->id,YC_PIXELS);
        return true;
    }
    return false;
}

// xnufb_read rejects an odd or changed sequence. If the header advanced
// between the two reads, use only the newer complete, validated packet.
static bool yc_read(struct yc_plane *c, bool versions)
{
    struct yc_header h;
    if (pread(c->input,&h,sizeof(h),0)!=sizeof(h) || !yc_valid(&h) || h.serial==c->seen)
        return false;
    // Panel ABI 2 uses surface as an image version. A move only reads
    // this sequence-protected header. Legacy clients always read the image.
    if (!h.visible || (versions && c->glyph && h.surface==c->glyph)) c->frame.header=h;
    else if (pread(c->input,&c->frame,sizeof(c->frame),0)!=sizeof(c->frame) ||
             !yc_valid(&c->frame.header) || c->frame.header.serial==c->seen)
        return false;
    return true;
}

static void yc_close(struct yc_plane *c, struct panel *p, int desktop)
{
    if (c->visible && yc_submit(c,p,desktop,0,0,0,0))
        perror("YUDI_CURSOR_DISABLE");
    for (unsigned i=0; i<COUNT(c->buf); ++i) {
        struct yc_buffer *b=&c->buf[i];
        if (b->map && b->map!=MAP_FAILED) munmap(b->map,YC_BYTES);
        if (b->fb) ioctl(p->fd,DRM_IOCTL_MODE_RMFB,&b->fb);
        if (b->gem) {
            struct drm_gem_close h={.handle=b->gem};
            ioctl(p->fd,DRM_IOCTL_GEM_CLOSE,&h);
        }
        if (b->fd>=0) close(b->fd);
        *b=(struct yc_buffer){.fd=-1};
    }
    if (c->input>=0) close(c->input);
    c->input=-1;
    c->visible=false;
    c->disabled=true;
}

// Only the main thread calls this. A cursor-only commit must not consume
// an Anland token or signal completion for an outstanding GPU fence.
static int yc_flip(struct yc_plane *c, struct panel *p, int desktop, bool new_desktop)
{
    if (!p->scanning || c->disabled) goto unchanged;
    int64_t now=yt_now();
    if (now<c->next && !new_desktop) goto unchanged;
    if (c->input<0) {
        c->input=open("/dev/xnufb",O_RDONLY|O_CLOEXEC);
        if (c->input<0) {c->next=now+250000; goto unchanged;}
    }
    c->next=now+(now<c->active ? 8000 : 32000);
#ifdef YUDI_PANEL_EVENTS
    const bool versions=p->direct;
#else
    const bool versions=false;
#endif
    if (!yc_read(c,versions)) goto unchanged;
    c->active=now+500000;
    c->next=now+8000;
    const struct yc_header *h=&c->frame.header;
    if (!h->visible && !c->visible) {c->seen=h->serial;goto unchanged;}
    if (!c->checked) {
        if (!yc_setup(c,p,desktop)) goto failed;
        c->checked=true;
    }
    bool upload=h->visible && (!versions || h->surface!=c->glyph);
    int back=c->front^upload;
    if (upload && !yc_write(&c->buf[back],&c->frame)) goto failed;
    if (yc_submit(c,p,desktop,h->visible ? c->buf[back].fb : 0,
                  h->visible ? yc_position(h->x) : 0,h->visible ? yc_position(h->y) : 0,0))
        goto failed;
    if (h->visible) {
        c->front=back;
        c->glyph=h->surface;
        if (upload) ++c->uploads;
        else ++c->moves;
        if (versions && (c->uploads+c->moves<=4 || (c->uploads+c->moves)%128==0))
            printf("YUDI_CURSOR_CACHE uploads=%u moves=%u\n",c->uploads,c->moves);
    }
    if (c->visible!=!!h->visible)
        printf("YUDI_CURSOR_FLIP plane=%u serial=%u visible=%u desktop=%d\n",
               c->id,h->serial,h->visible,desktop);
    c->seen=h->serial;
    c->visible=h->visible;
    return 0;
failed:
    fprintf(stderr,"YUDI_CURSOR_FALLBACK plane=%u serial=%u errno=%d\n",c->id,h->serial,errno);
    yc_close(c,p,desktop);
unchanged:
    return new_desktop ? commit(p,desktop,0) : 0;
}

static inline int yc_wait(const struct yc_plane *c, int limit)
{
    if (c->disabled) return limit;
    int64_t left=c->next-yt_now();
    if (left<=0) return 0;
    int ms=(int)((left+999)/1000);
    return ms<limit ? ms : limit;
}
