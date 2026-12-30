// SPDX-License-Identifier: MIT
// One foreground confirmation. No auto-launch, scan, association or credential API.
#import <AppKit/AppKit.h>
#import <CoreLocation/CoreLocation.h>
#import <CoreWLAN/CoreWLAN.h>
#import <IOKit/IOKitLib.h>
#include "candidate.h"

static io_service_t station;
static struct yd_ticket ticket;
static BOOL interrupted;

static struct yd_ticket readTicket(void)
{
    struct yd_ticket t={0};
    id value=CFBridgingRelease(IORegistryEntryCreateCFProperty(station,CFSTR(YD_WAIT),
                                                             kCFAllocatorDefault,0));
    if ([value isKindOfClass:[NSData class]] && [(NSData *)value length]==sizeof t)
        [(NSData *)value getBytes:&t length:sizeof t];
    return t;
}

static BOOL pending(void)
{
    return station && yd_same(ticket,readTicket());
}

static BOOL post(struct yd_reply reply)
{
    if (!pending()) return NO;
    NSData *d=[NSData dataWithBytes:&reply length:sizeof reply];
    return IORegistryEntrySetCFProperty(station,CFSTR(YD_WRITE),(__bridge CFDataRef)d)
           ==kIOReturnSuccess;
}

static BOOL focused(void)
{
    return !interrupted && NSApp.active;
}

// Neither Return nor Escape selects an AP or confirms the action. On
// focus loss, sleep or ticket replacement both panels are invalidated.
static BOOL panel(NSString *title, NSString *body, NSView *view, NSString *button)
{
    if (!focused() || !pending()) return NO;
    NSAlert *alert=[NSAlert new];
    alert.messageText=title;
    alert.informativeText=body;
    alert.accessoryView=view;
    [alert addButtonWithTitle:@"取消"].keyEquivalent=@"\r";
    [alert addButtonWithTitle:button].keyEquivalent=@"";
    NSTimer *guard=[NSTimer timerWithTimeInterval:0.2 repeats:YES block:^(NSTimer *t){
        (void)t;
        if (!focused() || !pending()) {
            interrupted=YES;
            [NSApp abortModal];
        }
    }];
    [[NSRunLoop currentRunLoop] addTimer:guard forMode:NSModalPanelRunLoopMode];
    NSModalResponse r=[alert runModal];
    [guard invalidate];
    return r==NSAlertSecondButtonReturn && focused() && pending();
}

static void note(NSString *message)
{
    if (!focused()) return;
    NSAlert *alert=[NSAlert new];
    alert.messageText=message;
    [alert addButtonWithTitle:@"关闭"];
    [alert runModal];
}

static BOOL allowed(CLLocationManager *m)
{
    CLAuthorizationStatus s=m.authorizationStatus;
    return s==kCLAuthorizationStatusAuthorizedAlways;
}

static void permission(CLLocationManager *m)
{
    if (m.authorizationStatus!=kCLAuthorizationStatusNotDetermined) {
        note(@"请先在隐私与安全性中允许位置权限，再从系统 Wi-Fi 菜单重新选择。");
        return;
    }
    NSAlert *alert=[NSAlert new];
    alert.messageText=@"先允许 CoreWLAN 区分接入点";
    alert.informativeText=@"需要位置权限读取网络名称与接入点地址。此工具不会查询坐标。完成后请从系统 Wi-Fi 菜单选网，再打开本工具。";
    [alert addButtonWithTitle:@"取消"];
    [alert addButtonWithTitle:@"请求权限"];
    if ([alert runModal]!=NSAlertSecondButtonReturn || !NSApp.active) return;
    [m requestWhenInUseAuthorization];
    NSDate *limit=[NSDate dateWithTimeIntervalSinceNow:30];
    while (m.authorizationStatus==kCLAuthorizationStatusNotDetermined && limit.timeIntervalSinceNow>0)
        [[NSRunLoop currentRunLoop] runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.2]];
}

static CWInterface *interface(void)
{
    NSArray<CWInterface *> *all=[[CWWiFiClient sharedWiFiClient] interfaces];
    if (all.count!=1) return nil;
    CWInterface *w=all.firstObject;
    return w.interfaceName.length && w.powerOn && !w.bssid.length && !w.ssidData.length ? w : nil;
}

static NSArray<NSData *> *candidates(CWInterface *w)
{
    NSMutableArray *choices=[NSMutableArray array];
    for (CWNetwork *network in w.cachedScanResults) {
        NSData *ssid=network.ssidData;
        NSData *mac=[network.bssid dataUsingEncoding:NSASCIIStringEncoding];
        struct yd_reply p;
        if (yd_candidate(&p,ticket,[network supportsSecurity:kCWSecurityNone],
                         ssid.bytes,ssid.length,mac.bytes,mac.length)) {
            NSData *d=[NSData dataWithBytes:&p length:sizeof p];
            if (![choices containsObject:d]) [choices addObject:d];
        }
    }
    return choices;
}

static NSString *label(NSData *entry)
{
    struct yd_reply p;
    [entry getBytes:&p length:sizeof p];
    NSMutableString *name=[NSMutableString string];
    // Escape controls, direction changes and unprintable bytes losslessly.
    for (unsigned i=0;i<p.length;++i) {
        unsigned b=p.name[i];
        if (b>=33 && b<127 && b!='\\') [name appendFormat:@"%c",b];
        else [name appendFormat:@"\\x%02X",b];
    }
    NSString *decoded=[[NSString alloc] initWithBytes:p.name length:p.length
                                              encoding:NSUTF8StringEncoding];
    NSMutableCharacterSet *unsafe=[NSCharacterSet.controlCharacterSet mutableCopy];
    [unsafe formUnionWithCharacterSet:NSCharacterSet.newlineCharacterSet];
    [unsafe formUnionWithCharacterSet:NSCharacterSet.illegalCharacterSet];
    if (decoded.length && [decoded rangeOfCharacterFromSet:unsafe].location==NSNotFound &&
        ![decoded isEqual:name])
        [name insertString:[NSString stringWithFormat:@"%@  ",decoded] atIndex:0];
    return [NSString stringWithFormat:@"%@  [%02X:%02X:%02X:%02X:%02X:%02X]",name,
            p.address[0],p.address[1],p.address[2],p.address[3],p.address[4],p.address[5]];
}

static BOOL confirm(CLLocationManager *m)
{
    CWInterface *w=interface();
    NSString *name=[w.interfaceName copy];
    NSArray<NSData *> *ap=candidates(w);
    if (!ap.count) return NO;
    NSPopUpButton *menu=[[NSPopUpButton alloc] initWithFrame:NSMakeRect(0,0,540,30) pullsDown:NO];
    menu.autoenablesItems=NO;
    [menu addItemWithTitle:@"请核对名称和接入点地址"];
    for (NSData *entry in ap) [menu addItemWithTitle:label(entry)];
    if (!panel(@"确认待处理的 Wi-Fi 请求",
               @"系统也可能自动发起请求。仅当你刚在系统菜单中主动选了网络时，才选择同一开放接入点。不能确定请取消。",
               menu,@"核对网络")) return NO;
    NSInteger chosen=menu.indexOfSelectedItem;
    if (chosen<1 || (NSUInteger)chosen>ap.count) return NO;
    NSData *selected=ap[chosen-1];
    if (!panel(@"仅允许这一次请求？",label(selected),nil,@"确认一次")) return NO;
    CWInterface *current=interface();
    if (!allowed(m) || ![name isEqual:current.interfaceName] ||
        ![candidates(current) containsObject:selected] || !focused()) return NO;
    struct yd_reply p;
    [selected getBytes:&p length:sizeof p];
    return post(p);
}

static void stop(void)
{
    interrupted=YES;
    if (NSApp.modalWindow) [NSApp abortModal];
}

static void run(void)
{
    CLLocationManager *location=[CLLocationManager new];
    io_iterator_t it=0;
    if (!IOServiceGetMatchingServices(kIOMainPortDefault,
                                     IOServiceMatching("YudiStationProbe"),&it)) {
        station=IOIteratorNext(it);
        io_service_t other=IOIteratorNext(it);
        if (other) {
            IOObjectRelease(other);
            IOObjectRelease(station);
            station=0;
        }
        IOObjectRelease(it);
    }
    if (station) ticket=readTicket();
    struct yd_reply cancel={.ticket=ticket,.action=YD_CANCEL};
    if (!allowed(location)) {
        post(cancel);
        permission(location);
    } else if (!pending()) {
        note(@"没有有效待确认请求。请在系统 Wi-Fi 菜单选择已获本机授权的开放网络，随后立即重新打开本工具。");
    } else {
        NSNotificationCenter *ws=NSWorkspace.sharedWorkspace.notificationCenter;
        for (NSString *n in @[NSWorkspaceSessionDidResignActiveNotification,NSWorkspaceWillSleepNotification])
            [ws addObserverForName:n object:nil queue:NSOperationQueue.mainQueue
                        usingBlock:^(NSNotification *event){ (void)event; stop(); }];
        [NSNotificationCenter.defaultCenter addObserverForName:NSApplicationDidResignActiveNotification
            object:NSApp queue:NSOperationQueue.mainQueue
            usingBlock:^(NSNotification *event){ (void)event; stop(); }];
        if (!confirm(location)) {
            post(cancel);
            note(@"未确认请求。请检查系统菜单、位置权限和开放网络扫描结果后重新选择。");
        } else {
            note(@"已确认本次请求。是否获准联网请查看系统 Wi-Fi 状态。");
        }
    }
    if (station) IOObjectRelease(station);
}

int main(void)
{
    @autoreleasepool {
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
        [NSApp finishLaunching];
        [NSApp activate];
        NSDate *limit=[NSDate dateWithTimeIntervalSinceNow:1];
        while (!NSApp.active && limit.timeIntervalSinceNow>0)
            [[NSRunLoop currentRunLoop] runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.05]];
        if (NSApp.active) run();
    }
    return 0;
}
