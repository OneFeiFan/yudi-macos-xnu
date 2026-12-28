// SPDX-License-Identifier: MIT
#import <mach/mach_time.h>
#include "session.h"

// The preparation panel owns no ticket, radio handle, selection or timer.
// Only an explicit foreground retry or the initial open takes a snapshot.
static unsigned secondsLeft(void)
{
    mach_timebase_info_data_t clock={0};
    if (mach_timebase_info(&clock)!=KERN_SUCCESS) return 0;
    return ui_remaining(ticket,mach_continuous_time(),clock.numer,clock.denom);
}

static enum ui_state check(CLLocationManager *m)
{
    return ui_guard(focused(),allowed(m),ticket,readTicket(),secondsLeft());
}

static NSString *message(enum ui_state state)
{
    switch (state) {
        case UI_LOCATION:
            return @"请在“系统设置 → 隐私与安全性 → 定位服务”中允许本工具读取网络名称和接入点地址。不会读取坐标。";
        case UI_MISSING_STATION:
            return @"未找到配套的 Wi-Fi 确认接口。请检查是否启用了支持桌面确认的访客版本。";
        case UI_MANY_STATIONS:
            return @"检测到多个确认接口。为了避免确认错误的请求，请先检查访客启动配置。";
        case UI_MISSING_WLAN:
            return @"系统需要恰好一个可识别的 Wi-Fi 接口。请先检查系统 Wi-Fi 菜单。";
        case UI_POWER:
            return @"Wi-Fi 未打开。请从系统菜单打开 Wi-Fi，再选择本次在橙狐批准的网络。";
        case UI_CONNECTED:
            return @"当前已有 Wi-Fi 连接。换网前请在系统中手动断开。若要更换橙狐批准的接入点，需返回橙狐重新选择。";
        case UI_READY:
            return @"请保持此窗口打开，从系统 Wi-Fi 菜单选择本次在橙狐批准的开放网络，再立即回来点“检查本次请求”。";
        case UI_EXPIRED:
            return @"这次确认已超时。请回到系统 Wi-Fi 菜单重新选网，再回来检查。";
        case UI_REPLACED:
            return @"这次请求已结束或被替换。未确认其他请求。请从系统菜单重新选择。";
        case UI_EMPTY_CACHE:
            return @"没有可读取的扫描结果。请在系统 Wi-Fi 菜单等待附近网络出现，重新选择后再检查。";
        case UI_NO_OPEN_AP:
            return @"扫描缓存中没有同时包含名称和完整地址的开放接入点。请核对定位权限和网络类型。";
        case UI_CHANGED_AP:
            return @"刚才的接口或接入点已变化。请刷新系统菜单，重新核对名称和地址。";
        case UI_NOT_SELECTED:
            return @"未选中接入点，已放弃本次请求。请重新选网。";
        case UI_DENIED:
            return @"驱动未接受确认。请检查本次橙狐授权、网络地址和系统权限，再从菜单选择。";
        case UI_SUBMITTED:
            return @"本次确认已交给驱动。请在系统 Wi-Fi 菜单查看连接结果。";
        default:
            return @"未确认本次请求。";
    }
}

// Return, Escape and the first button always abandon the current step.
static BOOL question(NSString *title,NSString *text,NSString *button)
{
    if (!focused()) return NO;
    NSAlert *a=[NSAlert new];
    a.messageText=title;
    a.informativeText=text;
    [a addButtonWithTitle:@"关闭"].keyEquivalent=@"\r";
    [a addButtonWithTitle:button].keyEquivalent=@"";
    return [a runModal]==NSAlertSecondButtonReturn && focused();
}

static BOOL requestPermission(CLLocationManager *m)
{
    if (!question(@"先允许系统识别接入点",
                  @"CoreWLAN 需要定位权限才能核对接入点地址。工具不读取坐标。授权后请从系统菜单重新选择网络。",@"请求权限"))
        return NO;
    [m requestWhenInUseAuthorization];
    NSDate *end=[NSDate dateWithTimeIntervalSinceNow:30];
    while (!interrupted && m.authorizationStatus==kCLAuthorizationStatusNotDetermined &&
           end.timeIntervalSinceNow>0)
        [NSRunLoop.currentRunLoop runUntilDate:[NSDate dateWithTimeIntervalSinceNow:0.2]];
    return focused();
}

static unsigned findStation(void)
{
    io_iterator_t it=0;
    if (IOServiceGetMatchingServices(kIOMainPortDefault,
                                     IOServiceMatching("YudiStationProbe"),&it))
        return 0;
    station=IOIteratorNext(it);
    io_service_t other=IOIteratorNext(it);
    IOObjectRelease(it);
    if (other) {
        IOObjectRelease(other);
        IOObjectRelease(station);
        station=0;
        return 2;
    }
    if (station) ticket=readTicket();
    return station ? 1 : 0;
}

static void closeRequest(BOOL cancel)
{
    if (cancel && yd_live(ticket))
        post((struct yd_reply){.ticket=ticket,.action=YD_CANCEL});
    if (station) IOObjectRelease(station);
    station=0;
    ticket=(struct yd_ticket){0};
}

static enum ui_state inspect(CLLocationManager *m,unsigned count,CWInterface **candidate)
{
    if (!focused()) return UI_NOT_ACTIVE;
    if (!allowed(m)) return UI_LOCATION;
    NSArray<CWInterface *> *all=[[CWWiFiClient sharedWiFiClient] interfaces];
    CWInterface *w=all.firstObject;
    unsigned adapters=all.count==1 && w.interfaceName.length ? 1 : 0;
    BOOL powered=adapters && w.powerOn;
    BOOL associated=powered && (w.ssidData.length || w.bssid.length);
    enum ui_state state=ui_ready(focused(),allowed(m),count,adapters,powered,associated,
                                 ticket,secondsLeft());
    if (state==UI_REVIEW) {
        *candidate=w;
        state=check(m);
    }
    return state;
}

static NSString *timeText(void)
{
    return [NSString stringWithFormat:@"确认时间最多还剩 %u 秒，系统可能提前撤销请求。",secondsLeft()];
}

static enum ui_state reviewPanel(CLLocationManager *m,NSString *title,NSString *body,
                                 NSPopUpButton *menu,NSString *button)
{
    enum ui_state state=check(m);
    if (state!=UI_REVIEW) return state;
    NSAlert *a=[NSAlert new];
    a.messageText=title;
    a.informativeText=body;
    NSView *content=[[NSView alloc] initWithFrame:NSMakeRect(0,0,510,menu?60:25)];
    NSTextField *time=[NSTextField labelWithString:timeText()];
    time.frame=NSMakeRect(0,0,510,24);
    [content addSubview:time];
    if (menu) [content addSubview:menu];
    a.accessoryView=content;
    [a addButtonWithTitle:@"取消本次请求"].keyEquivalent=@"\r";
    [a addButtonWithTitle:button].keyEquivalent=@"";
    __block enum ui_state guard=UI_REVIEW;
    NSTimer *timer=[NSTimer timerWithTimeInterval:0.2 repeats:YES block:^(NSTimer *t){
        if (guard==UI_REVIEW) guard=check(m);
        if (guard!=UI_REVIEW) {
            [t invalidate];
            [NSApp abortModal];
        } else time.stringValue=timeText();
    }];
    [NSRunLoop.currentRunLoop addTimer:timer forMode:NSModalPanelRunLoopMode];
    NSModalResponse r=[a runModal];
    [timer invalidate];
    if (guard!=UI_REVIEW) return guard;
    if (r!=NSAlertSecondButtonReturn) return UI_CANCEL;
    return check(m);
}

static struct yd_reply bytesOf(NSData *item)
{
    struct yd_reply p={0};
    if (item.length==sizeof p) [item getBytes:&p length:sizeof p];
    return p;
}

static NSString *addressOf(struct yd_reply p)
{
    return [NSString stringWithFormat:@"%02X:%02X:%02X:%02X:%02X:%02X",
            p.address[0],p.address[1],p.address[2],p.address[3],p.address[4],p.address[5]];
}

static enum ui_state review(CLLocationManager *m,CWInterface *w)
{
    NSString *name=[w.interfaceName copy];
    NSArray<NSData *> *ap=candidates(w);
    if (!ap.count) return w.cachedScanResults.count ? UI_NO_OPEN_AP : UI_EMPTY_CACHE;
    NSPopUpButton *menu=[[NSPopUpButton alloc] initWithFrame:NSMakeRect(0,26,510,30) pullsDown:NO];
    menu.autoenablesItems=NO;
    [menu addItemWithTitle:@"请选择刚才的接入点"];
    for (NSData *entry in ap) {
        // Put the address before long names, which may be clipped.
        struct yd_reply p=bytesOf(entry);
        NSString *full=label(entry);
        NSString *suffix=[NSString stringWithFormat:@"  [%@]",addressOf(p)];
        if ([full hasSuffix:suffix]) full=[full substringToIndex:full.length-suffix.length];
        [menu addItemWithTitle:[NSString stringWithFormat:@"%@    %@",addressOf(p),full]];
    }
    enum ui_state status=reviewPanel(m,@"核对本次 Wi-Fi 请求",
        @"系统也会自行请求加入。只在你刚主动选网时核对地址。无法判断时请取消。",menu,@"核对地址");
    if (status!=UI_REVIEW) return status;
    NSInteger i=menu.indexOfSelectedItem;
    if (i<1 || (NSUInteger)i>ap.count) return UI_NOT_SELECTED;
    NSData *selected=ap[i-1];
    struct yd_reply p=bytesOf(selected);
    BOOL duplicate=NO;
    for (NSData *other in ap) {
        struct yd_reply q=bytesOf(other);
        if (ui_duplicate(&p,&q)) { duplicate=YES; break; }
    }
    NSString *title=duplicate ? @"有同名网络，请再次核对接入点地址" : @"仅确认这一次请求？";
    status=reviewPanel(m,title,label(selected),nil,@"确认一次");
    if (status!=UI_REVIEW) return status;
    CWInterface *current=nil;
    status=inspect(m,1,&current);
    if (status!=UI_REVIEW) return status;
    BOOL same=[name isEqual:current.interfaceName];
    BOOL present=same && [candidates(current) containsObject:selected];
    status=ui_final(check(m),same,present,ticket,&p);
    if (status!=UI_REVIEW) return status;
    return post(p) ? UI_SUBMITTED : UI_DENIED;
}

static void run(void)
{
    CLLocationManager *location=[CLLocationManager new];
    NSNotificationCenter *ws=NSWorkspace.sharedWorkspace.notificationCenter;
    for (NSString *n in @[NSWorkspaceSessionDidResignActiveNotification,NSWorkspaceWillSleepNotification])
        [ws addObserverForName:n object:nil queue:NSOperationQueue.mainQueue
                    usingBlock:^(NSNotification *event){ (void)event; stop(); }];
    [NSNotificationCenter.defaultCenter addObserverForName:NSApplicationDidResignActiveNotification
        object:NSApp queue:NSOperationQueue.mainQueue
        usingBlock:^(NSNotification *event){ (void)event; if (station) stop(); }];

    BOOL asked=NO;
    while (focused()) @autoreleasepool {
        unsigned count=findStation();
        CWInterface *w=nil;
        enum ui_state status=inspect(location,count,&w);
        if (status==UI_REVIEW) status=review(location,w);
        closeRequest(status!=UI_SUBMITTED);
        if (status==UI_CANCEL || status==UI_NOT_ACTIVE || !focused()) return;
        if (status==UI_LOCATION && !asked &&
            location.authorizationStatus==kCLAuthorizationStatusNotDetermined) {
            asked=YES;
            if (!requestPermission(location)) return;
            status=allowed(location) ? UI_READY : UI_LOCATION;
        }
        // No observation of future tickets or network activity in this
        // panel. The user may visit the system menu and return explicitly.
        NSString *title=status==UI_SUBMITTED ? @"已交给系统处理" :
                        status==UI_READY ? @"准备选网" : @"暂未确认网络";
        if (!question(title,message(status),@"检查本次请求")) return;
    }
}
