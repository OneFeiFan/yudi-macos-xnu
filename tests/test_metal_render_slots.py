"""Run the real Metal render buffer selectors with recording command sinks."""
import os
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / 'source/xnulinux/gpu/xnu-cpu-metal/src/xnu-cpu-metal-bundle/XnuCpuMetalPlugin.mm'


def harness(src):
    s = src[src.index('@interface XcmRenderEncoder :'):]

    def span(a, b):
        i = s.index(a)
        return s[i:s.index(b, i)]

    slots = span('    XcmBuffer *_vbufs', '    BOOL _hasPipeline;')
    selectors = ''.join([
        span('- (void)setVertexBuffer:', '- (void)setVertexTexture:'),
        span('- (void)setFragmentBuffer:', '- (void)setFragmentTexture:'),
        span('- (void)setVertexBufferOffset:', '- (void)setVertexTextures:'),
    ])
    return r"""
#import <Foundation/Foundation.h>
#include <cassert>
#include <cstdint>
#include <cstring>
@protocol MTLBuffer @end
using Xm2vBuffer = int;
static bool xcmTraceOn() { return true; }
static const char *xm2v_last_error() { return "unexpected"; }
@interface XcmBuffer : NSObject <MTLBuffer> {
@public Xm2vBuffer *_handle;
}
@end
@implementation XcmBuffer @end
@interface Owner : NSObject {
@public NSUInteger retained;
}
- (void)retainResource:(id)b;
@end
@implementation Owner
- (void)retainResource:(id)b { assert(b); retained++; }
@end
struct Call { bool fragment; Xm2vBuffer *buf; uint64_t offset; uint32_t index; };
static Call last;
static unsigned count;
#define SINK(k,f) \
static bool xm2v_render_encoder_set_##k##_buffer(void *, Xm2vBuffer *b,uint64_t o,uint32_t i) { \
    last={f,b,o,i}; count++; return true; } \
static bool xm2v_render_encoder_set_##k##_bytes(void *, const void *p,size_t,uint32_t) {return p!=nullptr;}
SINK(vertex,false)
SINK(fragment,true)
@interface Encoder : NSObject {
@public
    void *_handle;
    Owner *_cmdBuf;
    uint32_t _tVbufMask, _tFbufMask, _tFbytesSlot;
    size_t _tFbytesLen;
    unsigned char _tFbytesHead[16];
""" + slots + r"""
}
@end
@implementation Encoder
""" + selectors + r"""
@end
int main() {
    @autoreleasepool {
        auto e=[Encoder new]; e->_handle=&count; e->_cmdBuf=[Owner new];
        auto a=[XcmBuffer new], b=[XcmBuffer new];
        int x=0,y=1; a->_handle=&x;b->_handle=&y;
        [e setVertexBufferOffset:5 atIndex:0]; assert(count==0);
        [e setVertexBuffer:a offset:1 atIndex:30];
        [e setFragmentBuffer:b offset:2 atIndex:30];
        for (uint64_t n=0;n<3420;++n) {
            [e setVertexBufferOffset:n*4 atIndex:30];
            assert(last.buf==&x && !last.fragment && last.offset==n*4 && last.index==30);
            [e setFragmentBuffer:b offset:n*8 atIndex:30];
            assert(last.buf==&y && last.fragment && last.offset==n*8);
        }
        assert(count==6842 && e->_cmdBuf->retained==2);
        printf("same slots: recorded=%u, holds=%lu\n",count,(unsigned long)e->_cmdBuf->retained);
        [e setVertexBuffer:b offset:3 atIndex:30];
        assert(last.buf==&y && e->_cmdBuf->retained==3);
        [e setVertexBytes:&x length:sizeof x atIndex:30];
        [e setVertexBufferOffset:6 atIndex:30]; assert(count==6843);
        [e setFragmentBufferOffset:9 atIndex:30]; assert(count==6844 && last.buf==&y);
        [e setFragmentBytes:&x length:sizeof x atIndex:30];
        [e setFragmentBufferOffset:9 atIndex:30]; assert(count==6844);
        [e setVertexBuffer:b offset:0 atIndex:30]; assert(e->_cmdBuf->retained==4);
        [e setVertexBytes:nullptr length:0 atIndex:30];
        [e setVertexBufferOffset:UINT64_MAX atIndex:30];
        assert(last.buf==&y && last.offset==UINT64_MAX);
        [e setVertexBuffer:nil offset:0 atIndex:30]; assert(last.buf==nullptr);
        unsigned before=count;
        [e setVertexBufferOffset:100 atIndex:30]; [e setFragmentBufferOffset:0 atIndex:31];
        assert(count==before);
        id<MTLBuffer> items[]={a,b};NSUInteger offsets[]={9,11};
        [e setFragmentBuffers:items offsets:offsets withRange:NSMakeRange(0,2)];
        [e setFragmentBufferOffset:13 atIndex:0];assert(last.buf==&x && last.offset==13);
        [e setFragmentBufferOffset:14 atIndex:1];assert(last.buf==&y && last.offset==14);
        [e setVertexBuffer:a offset:42 atIndex:31];
        assert(last.index==31 && last.buf==&x);
        before=count;
        [e setVertexBufferOffset:1 atIndex:31];
        e->_handle=nullptr;
        [e setFragmentBufferOffset:3 atIndex:1];assert(count==before);
    }
}
"""


class RenderSlotTests(unittest.TestCase):
    def test_update_without_ownership_change(self):
        if sys.platform == 'darwin':
            flags = ['-fobjc-arc', '-framework', 'Foundation']
        elif os.getenv('YUDI_GNUSTEP_FLAGS'):
            flags = shlex.split(os.environ['YUDI_GNUSTEP_FLAGS'])
        else:
            self.skipTest('Requires Apple Foundation or YUDI_GNUSTEP_FLAGS')
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'slots.mm'
            path.write_text(harness(PLUGIN.read_text()))
            exe = path.with_suffix('')
            subprocess.run([os.environ.get('CXX', 'clang++'), '-std=c++20', '-O2',
                            str(path), '-o', str(exe), *flags], check=True)
            subprocess.run([str(exe)], check=True, timeout=10)


if __name__ == '__main__':
    unittest.main()
