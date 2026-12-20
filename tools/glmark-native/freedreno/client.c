// SPDX-License-Identifier: GPL-2.0-or-later
// The same command and bounds on macOS and in the existing Linux MAP model.
// This diagnostic does not implement, emulate or claim a CGL context.
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>
#include "request.h"
#ifdef XR_MAP_TEST
#include <sys/socket.h>
#include <sys/wait.h>
#include <signal.h>
#endif

static int exercise(bool mesh) {
    const uint64_t feature = mesh ? FDGL_MESH_FEATURE : FDGL_FEATURE;
    struct xr_view view={0};
    if (!xr_guest_open(&view)) return 30;
    struct xr_ring *r=view.base;
    int rc=31;
    if (!xr_ring_valid(r,view.token)) goto out;
    for (unsigned i=0;i<1200 && !xr_ring_supports(r,feature);i++) {
        if (!xr_ring_valid(r,view.token)) goto out;
        usleep(1000);
    }
    rc=32;
    if (!xr_ring_supports(r,feature)) {
        fprintf(stderr,"fdgl capability absent, sent=0\n");
        goto out;
    }
    struct fdgl_batch batch = {
        .q={.header={FDGL_DRAW2,XR_VERSION,sizeof(struct fdgl_ink),(uint64_t)getpid()},
            .ink={{{243,49,109,255},{19,212,65,255}}}}
    };
    struct fdgl_request *q=&batch.q;
    q->ink.rgba[0][0]=(unsigned char)q->header.req;
    q->ink.rgba[1][1]^=(unsigned char)(q->header.req>>8);
    size_t tx=sizeof *q;
    int side=(int)(q->header.req&1);
    if (mesh) {
        q->header.op=FDGL_DRAW_MESH;
        q->header.len+=sizeof batch.mesh;
        tx=sizeof batch;
        // Both the spatial and channel challenge originate in the guest.
        batch.mesh=(struct fdgl_mesh){
            .vertex="#version 150\nin vec2 pos;void main(){gl_Position=vec4(pos,0.,1.);}",
            .fragment="#version 150\nuniform vec4 ink;out vec4 color;void main(){color=ink.gbra;}",
        };
        for (int i=0;i<2;i++) {
            float center=(side^i) ? .5f : -.5f;
            float tri[3][2]={{center-.40f,-.8f},{center+.40f,-.8f},{center,.8f}};
            memcpy(&batch.mesh.xy[3*i],tri,sizeof tri);
        }
    }
    struct fdgl_response a={0};
    rc=33;
    if (!xr_ring_write(r,false,&batch,tx)) goto out;
    for (unsigned i=0;i<8000;i++) {
        if (!xr_ring_valid(r,view.token)) goto out;
        size_t n=xr_ring_available(r,&r->lane[1],0,false,false);
        if (n==sizeof a) break;
        if (n>sizeof a || n==sizeof a.header || i==7999) goto out;
        usleep(1000);
    }
    rc=34;
    if (!xr_ring_read(r,true,&a,sizeof a) || a.header.req!=q->header.req ||
        a.header.len!=sizeof a.pixels) goto out;
    const unsigned char bg[4]={0,0,255,255};
    rc=35;
    for (int j=0;j<2;j++) {
        const unsigned char *c=q->ink.rgba[j];
        const unsigned char rotated[4]={c[1],c[2],c[0],c[3]};
        int slot=mesh ? side^j : 0;
        if (memcmp(a.pixels.rgba[j][slot],mesh ? rotated : c,4) ||
            memcmp(a.pixels.rgba[j][1-slot],bg,4)) goto out;
    }
    printf("fdgl req=%llu tx=%zu rx=%zu pixels=4 valid=1\n",
           (unsigned long long)q->header.req,tx,sizeof a);
    rc=0;
out:
    xr_guest_close(&view);
    return rc;
}

int main(int argc,char **argv) {
    bool mesh=argc>=2 && !strcmp(argv[1],"--mesh");
    if (mesh) { ++argv; --argc; }
#ifdef XR_MAP_TEST
    // Socket stands in for the kernel's MAP control path only, exactly as
    // in test-xnu.c. All draw data uses ring.h in both builds.
    int p[2], status=0;
    if (argc!=2 || !getenv("YUDI_M2V_LD") || !getenv("YUDI_M2V_LIB") ||
        socketpair(AF_UNIX,SOCK_SEQPACKET,0,p)) return 40;
    pid_t worker=fork();
    if (worker<0) return 41;
    char fd[24];
    snprintf(fd,sizeof fd,"%d",p[worker==0]);
    close(p[worker!=0]);
    if (setenv("XR_MODEL_FD",fd,1)) return 42;
    if (!worker) {
        char *ld=getenv("YUDI_M2V_LD");
        execl(ld,ld,"--library-path",getenv("YUDI_M2V_LIB"),argv[1],"unused","unused","unused",(char *)NULL);
        _exit(43);
    }
    signal(SIGPIPE,SIG_IGN);
    int rc=exercise(mesh);
    close(p[0]);
    if (waitpid(worker,&status,0)!=worker || !WIFEXITED(status) || WEXITSTATUS(status))
        return rc ? rc : 44;
    printf("transport=xr-map-model rc=%d\n",rc);
#else
    if (argc!=1) return 45;
    int rc=exercise(mesh);
    printf("transport=xnudrm rc=%d\n",rc);
#endif
    return rc;
}
