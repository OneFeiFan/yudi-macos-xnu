"""Run the plugin's actual fallback copy and commit loop with stub Metal buffers."""
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PLUGIN = (Path(__file__).resolve().parents[1] / 'source/xnulinux/gpu/xnu-cpu-metal/src/'
          'xnu-cpu-metal-bundle/XnuCpuMetalPlugin.mm')


def program():
    text = PLUGIN.read_text()
    lo = text.index('- (void)syncFromFallbackHostMemory {')
    copy = text[lo:text.index('- (id<MTLDevice>)device', lo)]
    lo = text.index('    for (id res in retSnapshot) {')
    commit = text[lo:text.index('    if (xcmTraceOn()) fprintf(stderr, "XCM commit', lo)]
    return r'''
#import <Foundation/Foundation.h>
#include <atomic>
#include <cassert>
#include <cstring>
#include <cstdint>
static std::atomic<uint64_t> gNoCopyCommitSyncCopies, gNoCopyCommitSyncBytes;
static void xcmMaybeLogNoCopyStats(){}
static int misses, modified;
static void *xm2v_buffer_contents(void *p) {
    if (misses) { --misses; return nullptr; }
    return p;
}
static void xm2v_buffer_did_modify_range(void *, unsigned offset, NSUInteger n){
    assert(offset==0 && n==4);++modified;
}
enum {MTLStorageModeManaged=1};
@interface XcmBuffer:NSObject {
@public
    void *_fallbackPtr, *_handle;
    NSUInteger _fallbackLen;
    BOOL _fallbackAliased, _fallbackReadOnly, _contentsAccessed;
}
@end
@implementation XcmBuffer
// Even two objects that compare equal must retain distinct GPU destinations.
- (BOOL)isEqual:(id)obj{return [obj isKindOfClass:[XcmBuffer class]];}
- (NSUInteger)hash{return 1;}
- (int)storageMode{return MTLStorageModeManaged;}
''' + copy + r'''
@end
@interface XcmTexture:NSObject { @public XcmBuffer *_buffer; }
@end
@implementation XcmTexture
@end
static void commit(NSArray *retSnapshot) {
''' + commit + r'''

}
int main() {
 @autoreleasepool {
    int src=9,dst=0,other=0;
    XcmBuffer *a=[XcmBuffer new], *b=[XcmBuffer new];
    a->_fallbackPtr=b->_fallbackPtr=&src;
    a->_fallbackLen=b->_fallbackLen=4;
    a->_handle=&dst;b->_handle=&other;
    XcmTexture *t=[XcmTexture new],*u=[XcmTexture new],*empty=[XcmTexture new];
    t->_buffer=u->_buffer=a;
    NSArray *bindings=@[a,b,t,@"sampler",empty,u,b,a];
    commit(bindings);
    assert(dst==9 && other==9 && modified==6);
    src=18;commit(@[t,b]);
    assert(dst==18 && other==18 && modified==8);
    src=25;misses=1;commit(@[u,a]);
    assert(!misses && dst==25 && modified==9);
    src=31;
    a->_fallbackAliased=YES;b->_fallbackReadOnly=YES;commit(bindings);
    a->_fallbackAliased=NO;b->_fallbackReadOnly=NO;
    a->_contentsAccessed=YES;b->_handle=nullptr;commit(bindings);
    assert(dst==25 && other==18 && modified==9);
    a->_contentsAccessed=NO;
    for(unsigned n=0;n<2;++n) {
        ++src;commit(@[t]);assert(dst==src);
    }
    assert(modified==11 && gNoCopyCommitSyncBytes==44);
 }
}
'''


# Declarations only. Clang can type-check the unmodified Objective-C++ source
# without an SDK. The separate native test still requires a real Foundation.
DECLARATIONS = r"""
using NSUInteger = unsigned long;
using BOOL = signed char;
enum { NO = 0, YES = 1 };
__attribute__((objc_root_class))
@interface NSObject
+ (instancetype)new;
+ (Class)class;
- (BOOL)isKindOfClass:(Class)c;
@end
@interface NSArray : NSObject
+ (instancetype)arrayWithObjects:(const id [])objects count:(NSUInteger)n;
- (NSUInteger)countByEnumeratingWithState:(void *)state
    objects:(id __unsafe_unretained *)items count:(NSUInteger)n;
@end
"""


class CommitBuffers(unittest.TestCase):
    def test_extracted_commit_paths(self):
        source = program()
        # Extraction must cover both direct bindings and a texture's backing
        # buffer even if this host cannot run Objective-C.
        self.assertIn('[(XcmBuffer *)res syncFromFallbackHostMemory]', source)
        self.assertIn('((XcmTexture *)res)->_buffer', source)
        self.assertIn('[b syncFromFallbackHostMemory]', source)
        self.assertLess(source.index('memcpy(dst, _fallbackPtr, _fallbackLen)'),
                        source.index('xm2v_buffer_did_modify_range(_handle,'))
        clang = shutil.which('clang++')
        if clang and sys.platform.startswith('linux'):
            syntax = source.replace('#import <Foundation/Foundation.h>', DECLARATIONS, 1)
            subprocess.run([clang, '-std=c++20', '-x', 'objective-c++', '-fsyntax-only',
                            '-fobjc-runtime=gnustep-2.0', '-fobjc-arc', '-'],
                           input=syntax, text=True, check=True, timeout=20)

    def test_buffer_and_texture_bindings(self):
        if sys.platform == 'darwin':
            flags = ['-fobjc-arc', '-framework', 'Foundation']
        elif os.getenv('YUDI_GNUSTEP_FLAGS'):
            flags = shlex.split(os.environ['YUDI_GNUSTEP_FLAGS'])
        else:
            self.skipTest('Requires Apple Foundation or YUDI_GNUSTEP_FLAGS')
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / 'sync.mm'
            src.write_text(program())
            exe = src.with_suffix('')
            subprocess.run([os.environ.get("CXX", "clang++"), '-std=c++20', '-O2', str(src),
                            '-o', str(exe), *flags], check=True)
            subprocess.run([str(exe)], check=True, timeout=12)
