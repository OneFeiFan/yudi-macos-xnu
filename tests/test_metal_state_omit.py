"""Run the guest's single-slot setters on a host without Metal or an Objective-C runtime."""
from pathlib import Path
import re
import subprocess
import tempfile
import unittest

SRC = Path(__file__).resolve().parents[1] / 'source/xnulinux/gpu/xnu-cpu-metal/src/xnu-cpu-metal-bundle/XnuCpuMetalPlugin.mm'
MOCK = r"""
#include <cassert>
#include <cstdint>
#include <cstdio>
#include <cstring>
#define nil nullptr
#define NSUIntegerMax UINT64_MAX
#define NO false
#define YES true
using NSUInteger=uint64_t;
using id=void*;
using Xm2vBuffer=int;
using Xm2vSampler=int;
struct XcmBuffer { int *_handle; NSUInteger _length; };
using XcmSampler=XcmBuffer;
using XcmRenderPipeline=XcmBuffer;
struct MTLViewport { double originX,originY,width,height,znear,zfar; };
struct MTLScissorRect { uint64_t x,y,width,height; };
struct Encoder {
    int _handle=1, _tFsampMask=0, _tFbufMask=0;
    bool _tHasVp=false,_tHasScissor=false,_hasPipeline=false,_pipelineSent=false;
    MTLViewport _tVp{};
    MTLScissorRect _tScissor{};
    XcmBuffer *_fbufs[31]{}, *_curPso=nullptr;
    uint64_t _fragmentOffsets[31]{};
    Xm2vSampler *_plainSamplers[16]{};
    bool accept=true;
    int sent[5]{}, omitted[5]{};
    void xcmOmitRenderState(int k){omitted[k]++;}
    bool xcmTraceOn(){return false;}
    const char *xm2v_last_error(){return "expected rejection";}
    bool xm2v_render_encoder_set_pipeline(...){sent[0]++;return accept;}
    bool xm2v_render_encoder_set_viewport(...){sent[1]++;return accept;}
    bool xm2v_render_encoder_set_scissor(...){sent[2]++;return accept;}
    bool xm2v_render_encoder_set_fragment_buffer(...){sent[3]++;return accept;}
    bool xm2v_render_encoder_set_fragment_sampler(...){sent[4]++;return accept;}
    bool xm2v_render_encoder_set_fragment_sampler_lod(...){sent[4]++;return accept;}
"""
CHECK = r"""
};
int main(){
    int a=0,b=1;
    XcmBuffer x{&a,128},y{&b,128};
    Encoder e;
    e.pipeline(&x); e.pipeline(&x); e.pipeline(&y); e.pipeline(nullptr); e.pipeline(&y);
    assert(e.sent[0]==3 && e.omitted[0]==1);
    MTLViewport v{0,0,40,40,0,1}; MTLScissorRect r{0,0,40,40};
    e.viewport(v); e.viewport(v); v.originX=-0.; e.viewport(v);
    e.scissor(r); e.scissor(r); r.width--; e.scissor(r);
    assert(e.sent[1]==2 && e.sent[2]==2);
    e.fragment(&x,0,0); e.fragment(&x,0,0); e.fragment(&x,0,1); e.offset(8,1);
    e.offset(8,1); e.fragment(&y,8,1); e.fragment(nullptr,0,1); e.fragment(&y,8,1);
    assert(e.sent[3]==6 && e.omitted[3]==2);
    e.fragment(&x,128,0); e.fragment(&x,128,0); e.fragment(&x,1,31);
    e.accept=false; e.fragment(&x,4,0); e.accept=true; e.fragment(&x,4,0);
    assert(e.sent[3]==11);
    e.sampler(&x,0);e.sampler(&x,0);e.lod(&x,1,2,0);e.sampler(&x,0);
    e.sampler(nullptr,0);e.sampler(&x,0);e.sampler(&x,16);e.sampler(&x,16);
    assert(e.sent[4]==7 && e.omitted[4]==1);
    Encoder other;other.fragment(&x,0,0);other.viewport(v);
    assert(other.sent[3]==1 && other.sent[1]==1);
}
"""


class OmitState(unittest.TestCase):
    def test_actual_setters(self):
        src = SRC.read_text().split('@implementation XcmRenderEncoder\n', 1)[1].split('\n@end', 1)[0]
        methods = [
            ('setRenderPipelineState:', 'pipeline(id pipelineState)'),
            ('setViewport:', 'viewport(MTLViewport vp)'),
            ('setScissorRect:', 'scissor(MTLScissorRect r)'),
            ('setFragmentBuffer:', 'fragment(id buffer, NSUInteger offset, NSUInteger index)'),
            ('setFragmentBufferOffset:', 'offset(NSUInteger offset, NSUInteger index)'),
            ('setFragmentSamplerState:(id<MTLSamplerState>)sampler atIndex:', 'sampler(id sampler, NSUInteger index)'),
            ('setFragmentSamplerState:(id<MTLSamplerState>)sampler lodMinClamp:', 'lod(id sampler,float lodMin,float lodMax,NSUInteger index)'),
        ]
        code = MOCK
        for selector, name in methods:
            body = src.split('- (void)' + selector, 1)[1].split('{', 1)[1].split('\n}', 1)[0]
            body = re.sub(r'\[(?:\(id\))?(\w+) isKindOfClass:\[\w+ class\]\]', r'(\1 != nullptr)', body)
            body = re.sub(r'\[_cmdBuf retainResource:\w+\]', r'(void)0', body)
            body = re.sub(r'if \(_compositionWitness && accepted\).*', '', body)
            code += 'void ' + name + '{' + body + '\n}\n'
        for array, invalidate in [('setViewports:', '_tHasVp = NO;'), ('setScissorRects:', '_tHasScissor = NO;'),
                                  ('setFragmentBytes:', '_fbufs[index] = nil;')]:
            self.assertIn(invalidate, src.split('- (void)' + array, 1)[1].split('\n}', 1)[0])
        with tempfile.TemporaryDirectory() as d:
            exe = Path(d)/'setters'
            subprocess.run(['c++', '-std=c++20', '-x', 'c++', '-', '-o', exe],
                           input=code + CHECK, text=True, check=True)
            subprocess.run([exe], cwd=d, check=True, capture_output=True)


if __name__ == '__main__':
    unittest.main()
