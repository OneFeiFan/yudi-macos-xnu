// SPDX-License-Identifier: GPL-2.0-or-later
#import <AppKit/AppKit.h>
#import <AVFoundation/AVFoundation.h>
#import <CoreVideo/CoreVideo.h>
#import <IOSurface/IOSurface.h>
#import <QuartzCore/QuartzCore.h>
#import <dispatch/dispatch.h>
#include <string.h>
#include <unistd.h>
#include "playback-receipt.h"

static VideoSample describe(CVPixelBufferRef b, double pts) {
    IOSurfaceRef surface = CVPixelBufferGetIOSurface(b);
    size_t n = CVPixelBufferGetPlaneCount(b);
    return (VideoSample){
        .format = CVPixelBufferGetPixelFormatType(b),
        .surface = surface ? IOSurfaceGetID(surface) : 0,
        .width = CVPixelBufferGetWidth(b), .height = CVPixelBufferGetHeight(b),
        .planes = n,
        .stride0 = n ? CVPixelBufferGetBytesPerRowOfPlane(b, 0) : CVPixelBufferGetBytesPerRow(b),
        .stride1 = n >= 2 ? CVPixelBufferGetBytesPerRowOfPlane(b, 1) : 0,
        .bytes = surface ? IOSurfaceGetAllocSize(surface) : 0, .pts = pts
    };
}

static int check_pixel_format(void) {
    CVPixelBufferRef b = NULL;
    NSDictionary *opts = @{(__bridge NSString *)kCVPixelBufferIOSurfacePropertiesKey: @{}};
    CVReturn e = CVPixelBufferCreate(NULL, 3840, 2160, kCVPixelFormatType_420YpCbCr10BiPlanarVideoRange,
                                     (__bridge CFDictionaryRef)opts, &b);
    if (e != kCVReturnSuccess || !b) return 1;
    Playback p = {0};
    observe(&p, describe(b, 0), stdout);
    CVPixelBufferRelease(b);
    return p.x420 == 1 ? 0 : 1;
}

@interface YudiPlayback : NSObject <NSApplicationDelegate, NSWindowDelegate> {
    NSWindow *_window;
    AVPlayer *_player;
    AVPlayerLayer *_layer;
    AVPlayerItemVideoOutput *_output;
    NSTimer *_timer;
    double _start, _nextTick;
    Playback _state;
    BOOL _finished;
}
@property(nonatomic, strong) NSURL *url;
@property(nonatomic) FILE *log;
@property(nonatomic) int result;
@end

@implementation YudiPlayback
- (void)finish:(const char *)reason ended:(BOOL)ended {
    if (_finished) return;
    _finished = YES;
    [_timer invalidate];
    [[NSNotificationCenter defaultCenter] removeObserver:self];
    [_player pause];
    double duration = CMTimeGetSeconds(_player.currentItem.duration);
    NSError *error = _player.currentItem.error ?: _player.error;
    if (error) fprintf(_log, "YUDI_PLAYBACK_ERROR %s\n", error.localizedDescription.UTF8String);
    _result = completion(_log, &_state, ended && !error, reason, duration) ? 0 : 1;
    fflush(_log);
    [NSApp stop:nil];
    [NSApp postEvent:[NSEvent otherEventWithType:NSEventTypeApplicationDefined
        location:NSZeroPoint modifierFlags:0 timestamp:0 windowNumber:0 context:nil
        subtype:0 data1:0 data2:0] atStart:NO];
}

- (void)ended:(NSNotification *)n {
    BOOL success = [n.name isEqualToString:AVPlayerItemDidPlayToEndTimeNotification];
    dispatch_async(dispatch_get_main_queue(), ^{
        [self finish:success ? "ended" : "failed" ended:success];
    });
}

- (void)windowWillClose:(NSNotification *)n {
    (void)n;
    [self finish:"closed" ended:NO];
}

- (void)sample:(NSTimer *)timer {
    (void)timer;
    if (_finished) return;
    double now = CACurrentMediaTime(), elapsed = now - _start;
    if (_player.status == AVPlayerStatusFailed || _player.currentItem.status == AVPlayerItemStatusFailed) {
        [self finish:"failed" ended:NO];
        return;
    }
    if (elapsed >= 35) { [self finish:"timeout" ended:NO]; return; }
    BOOL visible = _window.isVisible && !_window.isMiniaturized &&
                   (_window.occlusionState & NSWindowOcclusionStateVisible);
    if (_layer.readyForDisplay && visible && !CGRectIsEmpty(_layer.videoRect)) _state.visible++;
    double current = CMTimeGetSeconds(_player.currentTime);
    if (isfinite(current) && current > _state.max_time) _state.max_time = current;
    CMTime t = [_output itemTimeForHostTime:now];
    if (CMTIME_IS_NUMERIC(t) && [_output hasNewPixelBufferForItemTime:t]) {
        CMTime displayed = kCMTimeInvalid;
        CVPixelBufferRef b = [_output copyPixelBufferForItemTime:t itemTimeForDisplay:&displayed];
        if (b) {
            observe(&_state, describe(b, CMTimeGetSeconds(displayed)), _log);
            CVPixelBufferRelease(b);
        }
    }
    if (elapsed >= _nextTick) {
        _nextTick = elapsed + 1;
        fprintf(_log, "YUDI_PLAYBACK_TICK elapsed=%.3f time=%.3f layer_ready=%d visible=%d "
                "rate=%.2f control=%ld videoRect=%.0fx%.0f observed=%u\n", elapsed, current,
                (int)_layer.readyForDisplay, (int)visible, _player.rate, (long)_player.timeControlStatus,
                _layer.videoRect.size.width, _layer.videoRect.size.height, _state.frames);
    }
}

- (void)applicationDidFinishLaunching:(NSNotification *)n {
    (void)n;
    AVPlayerItem *item = [AVPlayerItem playerItemWithURL:_url];
    _output = [[AVPlayerItemVideoOutput alloc] initWithPixelBufferAttributes:nil];
    _output.suppressesPlayerRendering = NO;
    [item addOutput:_output];
    _player = [AVPlayer playerWithPlayerItem:item];
    _layer = [AVPlayerLayer playerLayerWithPlayer:_player];
    _layer.videoGravity = AVLayerVideoGravityResizeAspect;
    _window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0,0,960,540)
        styleMask:NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskResizable
        backing:NSBackingStoreBuffered defer:NO];
    _window.releasedWhenClosed = NO;
    _window.delegate = self;
    _window.title = @"Yudi · 4K Main10";
    _window.contentView.layer = _layer;
    _window.contentView.wantsLayer = YES;
    [_window center];
    [_window makeKeyAndOrderFront:nil];
    [NSApp activate];
    NSNotificationCenter *center = [NSNotificationCenter defaultCenter];
    for (NSString *event in @[AVPlayerItemDidPlayToEndTimeNotification, AVPlayerItemFailedToPlayToEndTimeNotification])
        [center addObserver:self selector:@selector(ended:) name:event object:item];
    fprintf(_log, "YUDI_PLAYBACK_BEGIN pid=%d mode=observed\n", getpid());
    _start = CACurrentMediaTime();
    _timer = [NSTimer timerWithTimeInterval:1.0/60.0 target:self selector:@selector(sample:) userInfo:nil repeats:YES];
    [[NSRunLoop mainRunLoop] addTimer:_timer forMode:NSRunLoopCommonModes];
    [_player play];
}
@end

int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc == 2 && !strcmp(argv[1], "--check-pixel-format")) return check_pixel_format();
        if (argc != 5 || strcmp(argv[2], "--observe-output") || strcmp(argv[3], "--log")) {
            fprintf(stderr, "usage: yudi-video-playback MOVIE --observe-output --log FILE\n");
            return 2;
        }
        NSString *file = [NSString stringWithUTF8String:argv[1]];
        if (!file || ![[NSFileManager defaultManager] isReadableFileAtPath:file]) return 2;
        FILE *log = fopen(argv[4], "wx");
        if (!log) { perror("playback log"); return 2; }
        setvbuf(log, NULL, _IOLBF, 0);
        YudiPlayback *app = [YudiPlayback new];
        app.log = log;
        app.url = [NSURL fileURLWithPath:file];
        app.result = 1;
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
        NSApp.delegate = app;
        [NSApp run];
        fclose(log);
        return app.result;
    }
}
