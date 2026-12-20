#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Offline A/B of the generated guest and the real ring. Never patch the checkout.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/../.." && pwd)
xr="$root/source/xnulinux/gpu/xnu-m2v-remote"
inc="$xr/../xnu-cpu-metal/src/xnu-m2v-bridge/include"
mkdir -p "$root/out"
work=$(mktemp -d "$root/out/check-retired-schedule.XXXXXXXX")
trap 'rm -rf -- "$work"' EXIT
cat >"$work/check.c" <<'C'
#include "client.c"
#include <assert.h>
static struct xr_ring ring;
static unsigned char staging[XR_OUT];
static struct xh cb={.kind=K_Xm2vCommandBuffer,.committed=true,.final=true,
                     .retired=true,.status=4,.id=73,.serial=48};
enum { waits = 5, remote = waits - HIT };
static void *host(void *opaque) {
    (void)opaque;
    for (int i=0;i<remote;++i) {
        struct xr_hdr h;
        uint64_t id;
        assert(xr_ring_read(&ring,false,&h,sizeof h));
        assert(h.op==OP_xm2v_command_buffer_wait_until_scheduled && h.len==8 && h.req);
        assert(xr_ring_read(&ring,false,&id,sizeof id) && id==cb.id);
        struct xr_ans a={.req=h.req,.len=8};
        uint64_t result=(i!=remote-2);
        assert(xr_ring_write(&ring,true,&a,sizeof a));
        assert(xr_ring_write(&ring,true,&result,sizeof result));
    }
    return NULL;
}
static bool wait_cb(void) {
    return xm2v_command_buffer_wait_until_scheduled((const Xm2vCommandBuffer *)&cb);
}
int main(void) {
    xr_ring_init(&ring,17);
    command_view.base=&ring;
    command_view.token=17;
    atomic_store(&ring.facts.tag,XR_FACTS_V1);
    ring.facts.trace=true;
    xr_out=staging;
    pthread_t reader, responder;
    assert(!pthread_create(&reader,NULL,xr_reader,NULL));
    assert(!pthread_create(&responder,NULL,host,NULL));
    assert(wait_cb());                         // successful and retired
    assert(atomic_load(&ring.lane[0].producer)==(1-HIT)*32);
    cb.retired=false;
    assert(wait_cb());                         // status without retirement
    cb.status=3; cb.final=false;
    assert(wait_cb());                         // scheduled, not yet complete
    cb.status=5; cb.final=true; cb.retired=true;
    assert(!wait_cb());                        // preserve failure
    cb.status=4;
    atomic_store(&ring.facts.tag,0);
    assert(wait_cb());                         // older renderer
    assert(!pthread_join(responder,NULL));
    assert(atomic_load(&ring.facts.queries[OP_xm2v_command_buffer_wait_until_scheduled].local)==HIT);
    assert(atomic_load(&ring.lane[0].producer)==remote*32);
    assert(atomic_load(&ring.lane[1].producer)==remote*24);
    xr_dead=true;
    xr_ring_stop(&ring);
    assert(!pthread_join(reader,NULL));
    assert(!wait_cb());                        // disconnected renderer
    printf("scheduled requests=%u local=%u outbound=%u inbound=%u\n",remote,HIT,remote*32,remote*24);
}
C
for hit in 0 1; do
    build="$work/$hit"
    mkdir "$build"
    cp "$xr/gen.py" "$build"
    if (( hit )); then patch -s -d "$build" --fuzz=0 -p5 <"$here/retired-schedule.patch"; fi
    python3 -B "$build/gen.py" "$inc/xnu_m2v.h" "$build" >"$build/gen.log"
    if (( hit )); then
        cmp "$work/0/gen_server.inc" "$build/gen_server.inc"
        cmp "$work/0/gen_ops.h" "$build/gen_ops.h"
    fi
    "${CC:-cc}" -std=gnu11 -O2 -Wall -Werror -Wno-unused-function -DXR_RING \
        -DXR_XNU_MAP -DXR_MAP_TEST -DHIT="$hit" -pthread -I"$build" -I"$xr" -I"$inc" \
        "$work/check.c" "$xr/xnu-view.c" "$xr/test-xnu.c" -o "$build/check"
    timeout 10 "$build/check"
done
