// SPDX-License-Identifier: GPL-2.0-or-later
#import <AppKit/AppKit.h>
#include "frame.h"

// The application's session owns the pool, not this view. Drain all provider
// releases asynchronously before xr_view_drop or xr_guest_close.
static void return_slot(void *info,const void *base,size_t len) {
    struct slot *slot=info;
    if (slot->base==base && len==PLANE) released(slot);
}

@interface FDDirectView : NSView
- (BOOL)present:(struct slot *)s frame:(struct frame)frame;
@end

@implementation FDDirectView {
    CGImageRef current;
}
- (BOOL)present:(struct slot *)s frame:(struct frame)frame {
    if (!NSThread.isMainThread || !complete(s,frame)) return NO;
    CGDataProviderRef provider=CGDataProviderCreateWithData(s,s->base,PLANE,return_slot);
    if (!provider) { released(s); return NO; }
    CGColorSpaceRef cs=CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
    // Opaque little-endian DRM_FORMAT_ABGR8888 bytes are R,G,B,A.
    CGImageRef next=cs ? CGImageCreate(WIDTH,HEIGHT,8,32,PITCH,cs,
        kCGBitmapByteOrder32Big|kCGImageAlphaNoneSkipLast,provider,NULL,false,
        kCGRenderingIntentDefault) : NULL;
    if (cs) CGColorSpaceRelease(cs);
    CGDataProviderRelease(provider);
    if (!next) return NO; // provider's release callback frees the slot
    CGImageRef old=current;
    current=next;
    if (old) CGImageRelease(old);
    [self setNeedsDisplay:YES];
    return YES;
}
- (void)drawRect:(NSRect)dirty {
    if (!current) return;
    CGContextRef ctx=NSGraphicsContext.currentContext.CGContext;
    CGContextSaveGState(ctx);
    CGContextTranslateCTM(ctx,0,self.bounds.size.height);
    CGContextScaleCTM(ctx,1,-1);
    CGContextDrawImage(ctx,self.bounds,current);
    CGContextRestoreGState(ctx);
}
- (void)dealloc { if (current) CGImageRelease(current); }
@end
