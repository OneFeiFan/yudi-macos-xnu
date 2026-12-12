"""Check CPU cache visibility and error reporting in the actual KGSL IB walker."""
from pathlib import Path
import subprocess
import tempfile
import unittest


DRIVER = Path(__file__).resolve().parents[1] / 'source/graphics/host/kgsl_renderer.c'


def program(source):
    def section(start, end):
        a = source.index(start)
        return source[a:source.index(end, a)]

    return r'''
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#define ARRAY_SIZE(a) (sizeof(a)/sizeof(*(a)))
#define MIN2(a,b) ((a)<(b)?(a):(b))
#define MSM_BO_GPU_READONLY 2
struct drm_context { int dummy; };
struct kgsl_context { int dummy; };
struct kgsl_object {
    uint8_t *map;
    uint64_t iova, sealed_ib_address;
    size_t blob_size, sealed_ib_length;
    unsigned flags;
    bool native_bo, host_only, exportable;
};
struct kgsl_ib_object_index { void *objects; };
static struct kgsl_context *to_kgsl_context(struct drm_context *ctx) { (void)ctx; return NULL; }
static int kgsl_map_object(struct kgsl_context *ctx, struct kgsl_object *bo) { return !bo->map; }
static uint64_t kgsl_history_fingerprint(void *p, size_t n) { return n; }
static struct kgsl_object *child;
static void *cleaned[12];
static unsigned passes;
static void kgsl_cache_clean_inv(void *p, size_t n) {
    assert(n && passes<ARRAY_SIZE(cleaned));
    cleaned[passes++]=p;
}
''' + section('struct kgsl_submit_object {', 'struct kgsl_submit_fault {') + \
        section('static bool\nkgsl_object_covers(', 'static struct kgsl_object *\nkgsl_find_command_object(') + \
        section('enum { KGSL_IB_MAX_DEPTH', 'static struct kgsl_object *\nkgsl_ib_resolve_object(') + r'''
static struct kgsl_object *kgsl_ib_resolve_object(struct kgsl_ib_publication *job,
                                                uint64_t addr, size_t n) {
    return child && kgsl_object_covers(child,addr,n) ? child : NULL;
}
static struct kgsl_submit_span *kgsl_history_span(struct kgsl_ib_publication *job,
    struct kgsl_object *obj, uint64_t addr, size_t n, unsigned depth, struct kgsl_ib_link link) {
    return job->record ? job->record->spans : NULL;
}
''' + section('static bool\nkgsl_ib_canonical_header(', 'static struct kgsl_submit_object\nkgsl_history_object(') + \
        section('static bool\nkgsl_publish_guest_ib(', 'static void\nkgsl_ib_report_issue(')


class Publication(unittest.TestCase):
    def test_exclusive_commands_and_shared_aliases(self):
        body = program(DRIVER.read_text()) + r'''
static bool publish(struct kgsl_ib_publication *job,struct kgsl_object *o,size_t n) {
    return kgsl_publish_guest_ib(job,o,o->iova,n,0,(struct kgsl_ib_link){0},true);
}
int main(void) {
    uint32_t leaf[]={0x40000101,42};
    struct kgsl_object o={.map=(uint8_t *)leaf, .iova=4096, .blob_size=8};
    struct kgsl_ib_publication job;
    for(unsigned bits=0;bits<32;bits++) {
        struct kgsl_submit_span span={0};
        struct kgsl_submit_record rec={.spans=&span};
        memset(&job,0,sizeof(job)); passes=0;
        o.native_bo=bits&1; o.host_only=bits&2; o.exportable=bits&4;
        o.flags=bits&8?MSM_BO_GPU_READONLY:0;
        if(bits&16) job.record=&rec;
        assert(publish(&job,&o,8));
        assert(passes==((bits&16)?3:(bits==11)?1:2));
        for(int i=0;i<passes;i++) assert(cleaned[i]==leaf);
    }
    o.native_bo=o.host_only=true; o.exportable=false; o.flags=MSM_BO_GPU_READONLY;
    uint32_t chain[]={0x703f0003,4096,0,2};
    struct kgsl_object root={.iova=2048,.blob_size=16,.map=(uint8_t *)chain,.native_bo=true};
    child=&o;
    memset(&job,0,sizeof(job)); passes=0;
    assert(publish(&job,&root,16));
    assert(passes==3 && cleaned[0]==chain && cleaned[1]==leaf && cleaned[2]==chain);
    assert(job.coverage.nested==1);
    assert(publish(&job,&root,16) && passes==3);
    memset(&job,0,sizeof(job)); passes=0; leaf[0]=0;
    assert(!publish(&job,&o,8) && job.issue.reject && passes==1);
    assert(job.issue.reason==KGSL_IB_ISSUE_ZERO_HEADER);
    memset(&job,0,sizeof(job)); passes=0; leaf[0]=0x40000101;
    assert(!publish(&job,&o,4) && job.issue.reject && passes==1);
    assert(job.issue.reason==KGSL_IB_ISSUE_TRUNCATED_PACKET);
}
'''
        with tempfile.TemporaryDirectory() as directory:
            exe = Path(directory) / 'publication'
            subprocess.run(['cc', '-std=c11', '-O2', '-x', 'c', '-', '-o', str(exe)],
                           input=body, text=True, check=True)
            subprocess.run([str(exe)], check=True, timeout=10)
