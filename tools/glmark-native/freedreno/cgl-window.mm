// SPDX-License-Identifier: GPL-3.0-or-later
// AppKit display for the upstream FBO. No Metal or OpenGL entry points here.
#import <AppKit/AppKit.h>
#import <CoreGraphics/CoreGraphics.h>
#include <cstdio>
#include <cstdlib>
#include <cstring>

@interface GLMarkPreview : NSView {
    CGImageRef image_;
}
- (void)present:(CGImageRef)image;
@end

@implementation GLMarkPreview
- (BOOL)isOpaque { return YES; }
- (void)present:(CGImageRef)image {
    CGImageRelease(image_);
    image_ = CGImageRetain(image);
    [self setNeedsDisplay:YES];
    [self displayIfNeeded];
}
- (void)drawRect:(NSRect)dirty {
    if (!image_) {
        [[NSColor windowBackgroundColor] setFill];
        NSRectFill(dirty);
        return;
    }
    CGContextRef ctx = NSGraphicsContext.currentContext.CGContext;
    CGContextSaveGState(ctx);
    // OpenGL returns the bottom row first.
    CGContextTranslateCTM(ctx, 0, self.bounds.size.height);
    CGContextScaleCTM(ctx, 1, -1);
    CGContextDrawImage(ctx, self.bounds, image_);
    CGContextRestoreGState(ctx);
}
- (void)dealloc { CGImageRelease(image_); }
@end

static NSWindow *panel;
static GLMarkPreview *preview;
static int width, height;
#ifdef GLMARK2_CGL_APP
static bool endedEarly;
bool previewEndedEarly() { return endedEarly; }
void previewHide() { [panel orderOut:nil]; }
#endif

bool previewPump() {
    @autoreleasepool {
        for (int i=0; i<64; ++i) {
            NSEvent *e = [NSApp nextEventMatchingMask:NSEventMaskAny
                untilDate:NSDate.distantPast inMode:NSDefaultRunLoopMode dequeue:YES];
            if (!e) break;
            if (e.type == NSEventTypeKeyDown && e.keyCode == 53) {
#ifdef GLMARK2_CGL_APP
                endedEarly=true;
#endif
                [panel close];
                return false;
            }
            [NSApp sendEvent:e];
        }
        [NSApp updateWindows];
#ifdef GLMARK2_CGL_APP
        if (!panel.visible && !panel.miniaturized) endedEarly=true;
#endif
        return panel.visible || panel.miniaturized;
    }
}

bool previewOpen(int w, int h) {
    @autoreleasepool {
        if (panel) return w==width && h==height;
#ifndef GLMARK2_CGL_APP
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
        [NSApp finishLaunching];
#endif
        NSScreen *screen = NSScreen.mainScreen;
        if (!screen) return false;
        NSRect work = screen.visibleFrame;
        CGFloat scale = MIN(work.size.width * .84 / w, work.size.height * .82 / h);
        const char *left = std::getenv("GLMARK2_PREVIEW_LEFT");
        bool reserveRight = left && !std::strcmp(left,"1");
        if (reserveRight) scale = MIN(scale, work.size.width * .495 / w);
        NSRect rect = NSMakeRect(0, 0, floor(w*scale), floor(h*scale));
        panel = [[NSWindow alloc] initWithContentRect:rect
            styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskMiniaturizable
            backing:NSBackingStoreBuffered defer:NO screen:screen];
        panel.releasedWhenClosed = NO;
#ifdef FDGL_VISUAL
        panel.title = @"OpenGL   ·   CGL animation test   ·   640 × 480";
#else
        panel.title = [NSString stringWithFormat:@"glmark2 2023.01   ·   OpenGL   ·   %d × %d   ·   FBO Preview",w,h];
#endif
        preview = [[GLMarkPreview alloc] initWithFrame:rect];
        panel.contentView = preview;
        width = w;
        height = h;
        [panel center];
        if (reserveRight) {
            NSRect f = panel.frame;
            [panel setFrameOrigin:NSMakePoint(NSMinX(work)+work.size.width*.135,
                                              NSMidY(work)-f.size.height*.5)];
        }
        [panel makeKeyAndOrderFront:nil];
        [NSApp activateIgnoringOtherApps:YES];
        return previewPump();
    }
}

bool previewPresent(const unsigned char *rgba) {
    @autoreleasepool {
        if (panel.miniaturized) return true;
        // Keep the latest snapshot alive for AppKit expose/redraw events.
        CFDataRef snapshot = CFDataCreate(nullptr,rgba,4L*width*height);
        if (!snapshot) return false;
        CGDataProviderRef data = CGDataProviderCreateWithCFData(snapshot);
        CFRelease(snapshot);
        if (!data) return false;
        CGColorSpaceRef space = CGColorSpaceCreateWithName(kCGColorSpaceSRGB);
        CGImageRef img = CGImageCreate(width,height,8,32,4*width,space,
            CGBitmapInfo(kCGBitmapByteOrder32Big) | CGBitmapInfo(kCGImageAlphaNoneSkipLast),
            data,nullptr,true,kCGRenderingIntentDefault);
        CGColorSpaceRelease(space);
        CGDataProviderRelease(data);
        if (!img) return false;
        [preview present:img];
        CGImageRelease(img);
        return true;
    }
}

#ifdef FDGL_VISUAL
extern "C" int visualOpen(int w,int h) { return previewOpen(w,h); }
extern "C" int visualPump() { return previewPump(); }
extern "C" int visualPresent(const unsigned char *data) { return previewPresent(data); }
#endif
