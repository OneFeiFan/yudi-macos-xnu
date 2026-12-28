// SPDX-License-Identifier: MIT
#include "window.h"

// This panel observes only the current station. It cannot send a decision.
// Sleep/session changes call stop(). No polling after dismissal.
static BOOL preparePanel(CLLocationManager *location)
{
    NSAlert *a=[NSAlert new];
    a.messageText=@"准备选网";
    a.informativeText=@"在系统 Wi-Fi 菜单选择已在橙狐批准的热点，随即回到此窗口。看到请求后，请立即核对名称和地址。系统可能在约 10 秒后取消连接。";
    [a addButtonWithTitle:@"关闭"].keyEquivalent=@"\r";
    [a addButtonWithTitle:@"检查本次请求"].keyEquivalent=@"";
    NSTimer *watch=[NSTimer timerWithTimeInterval:0.25 repeats:YES block:^(NSTimer *timer) {
        if (!focused() || !allowed(location)) return;
        unsigned n=findStation();
        if (yq_preview(focused(),allowed(location),n,ticket)) {
            [timer invalidate];
            [NSApp stopModalWithCode:NSAlertThirdButtonReturn];
        } else closeRequest(NO);
    }];
    [NSRunLoop.currentRunLoop addTimer:watch forMode:NSModalPanelRunLoopMode];
    NSModalResponse r=[a runModal];
    [watch invalidate];
    return focused() && (r==NSAlertThirdButtonReturn || r==NSAlertSecondButtonReturn);
}

@interface YudiRowAction : NSObject
- (void)pick:(NSButton *)sender;
@end
@implementation YudiRowAction
- (void)pick:(NSButton *)sender
{
    if (focused() && NSApp.modalWindow==sender.window && NSApp.currentEvent.type==NSEventTypeLeftMouseUp)
        [NSApp stopModalWithCode:NSAlertFirstButtonReturn+sender.tag+1];
}
@end

static enum ui_state review(CLLocationManager *m,CWInterface *w)
{
    NSString *name=[w.interfaceName copy];
    NSArray<NSData *> *ap=candidates(w);
    if (!ap.count) return w.cachedScanResults.count ? UI_NO_OPEN_AP : UI_EMPTY_CACHE;
    enum ui_state status=check(m);
    if (status!=UI_REVIEW) return status;
    NSAlert *a=[NSAlert new];
    a.messageText=@"确认刚才选择的 Wi-Fi";
    a.informativeText=@"仅点击你刚主动选择、且已在橙狐核对过地址的开放热点。点击即确认一次。不确定时请取消。";
    [a addButtonWithTitle:@"取消本次请求"].keyEquivalent=@"\r";
    CGFloat height=MIN(ap.count,6u)*42;
    NSView *content=[[NSView alloc] initWithFrame:NSMakeRect(0,0,534,height+26)];
    NSScrollView *scroller=[[NSScrollView alloc] initWithFrame:NSMakeRect(0,26,534,height)];
    scroller.hasVerticalScroller=YES;
    scroller.autohidesScrollers=YES;
    NSView *rows=[[NSView alloc] initWithFrame:NSMakeRect(0,0,510,42*ap.count)];
    __attribute__((objc_precise_lifetime)) YudiRowAction *action=[YudiRowAction new];
    for (NSUInteger i=0;i<ap.count;i++) {
        struct yd_reply p=bytesOf(ap[i]);
        NSString *full=label(ap[i]), *addr=addressOf(p);
        NSString *suffix=[NSString stringWithFormat:@"  [%@]",addr];
        if ([full hasSuffix:suffix]) full=[full substringToIndex:full.length-suffix.length];
        NSString *title=[NSString stringWithFormat:@"确认  %@    %@",addr,full];
        NSButton *row=[NSButton buttonWithTitle:title target:action action:@selector(pick:)];
        row.frame=NSMakeRect(0,42*(ap.count-i-1),510,40);
        row.bezelStyle=NSBezelStylePush;
        row.alignment=NSTextAlignmentLeft;
        row.tag=i;
        row.toolTip=title;
        row.keyEquivalent=@"";
        [rows addSubview:row];
    }
    scroller.documentView=rows;
    [rows scrollPoint:NSMakePoint(0,NSHeight(rows.bounds)-height)];
    [content addSubview:scroller];
    NSTextField *time=[NSTextField labelWithString:@"核对热点地址后立即确认，系统可能提前结束请求。"];
    time.frame=NSMakeRect(0,0,534,22);
    [content addSubview:time];
    a.accessoryView=content;
    __block enum ui_state guard=UI_REVIEW;
    NSTimer *timer=[NSTimer timerWithTimeInterval:0.15 repeats:YES block:^(NSTimer *t){
        guard=check(m);
        if (guard!=UI_REVIEW) {
            [t invalidate];
            [NSApp abortModal];
        }
    }];
    [NSRunLoop.currentRunLoop addTimer:timer forMode:NSModalPanelRunLoopMode];
    NSModalResponse r=[a runModal];
    [timer invalidate];
    if (guard!=UI_REVIEW) return guard;
    int index=yq_selected(r,NSAlertFirstButtonReturn,ap.count);
    if (index<0) return UI_CANCEL;
    NSData *selected=ap[index];
    struct yd_reply p=bytesOf(selected);
