// SPDX-License-Identifier: MIT
// An unattached Apple GL drawable has no default framebuffer. Applications
// with their own FBO can render without a WindowServer surface. A window
// binding must fail until we can resolve its actual IOSurface and lifetime.
@interface XcmOffscreenGLDrawable : NSObject {
    int32_t _interval, _limit;
    uint32_t _rect[4];
}
@end
@implementation XcmOffscreenGLDrawable
- (int)clearDrawable { memset(_rect, 0, sizeof _rect); return 0; }
- (uint32_t)width { return 0; }
- (uint32_t)height { return 0; }
- (uint32_t)surfaceWidth { return 0; }
- (uint32_t)surfaceHeight { return 0; }
- (uint64_t)windowMode { return 0; }
- (int)setSwapRectX:(uint32_t)x y:(uint32_t)y w:(uint32_t)w h:(uint32_t)h {
    _rect[0]=x; _rect[1]=y; _rect[2]=w; _rect[3]=h;
    return 0;
}
- (int)setSwapInterval:(int32_t)i limit:(int32_t)n {
    _interval=i; _limit=n;
    return 0;
}
- (int)setDrawableSurface:(uint32_t)sid mode:(uint64_t)mode colorDepthMode:(uint32_t)depth
        face:(uint32_t)face level:(uint32_t)level volatile:(uint32_t)flags fixedSource:(uint32_t)fixed
        scaleOptions:(uint32_t)scale scaledWidth:(uint32_t)width scaledHeight:(uint32_t)height {
    if (xcmTraceOn()) fprintf(stderr,"XCM GL surface sid=%u width=%u height=%u\n",sid,width,height);
    return sid ? (int)kIOReturnUnsupported : [self clearDrawable];
}
- (IOSurfaceRef)lookupIOSurfaceAtIndex:(uint64_t)idx CF_RETURNS_RETAINED { return nullptr; }
- (int)signalSharedEvent:(id)event value:(uint64_t)value operation:(uint64_t)op {
    // No default drawable / display transaction to signal.
    return (int)kIOReturnUnsupported;
}
@end
static id xcmDev_newGLDrawable(id,SEL) NS_RETURNS_RETAINED;
static id xcmDev_newGLDrawable(id,SEL) {
    if (xcmTraceOn()) fprintf(stderr,"XCM GL newGLDrawable\n");
    return [[XcmOffscreenGLDrawable alloc] init];
}
