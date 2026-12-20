// SPDX-License-Identifier: GPL-3.0-or-later
// The app and the original benchmark share one process. No frame relay.
#import <AppKit/AppKit.h>
#include <cstdio>
#include <string>
#include <vector>
#include <unistd.h>
#include "default-benchmarks.h"
#include "window-result.h"

int glmark2Main(int argc, char **argv);
bool previewEndedEarly();
void previewHide();

static void message(NSString *title, NSString *details, NSString *directory=nil) {
    [NSApp activateIgnoringOtherApps:YES];
    NSAlert *a = [NSAlert new];
    a.messageText = title;
    a.informativeText = details;
    [a addButtonWithTitle:@"关闭"];
    if (directory) [a addButtonWithTitle:@"查看结果文件夹"];
    if ([a runModal] == NSAlertSecondButtonReturn)
        [NSWorkspace.sharedWorkspace openURL:[NSURL fileURLWithPath:directory isDirectory:YES]];
}

static bool checkAssets() {
    NSString *list = [NSString stringWithContentsOfFile:@"data.sha256"
        encoding:NSUTF8StringEncoding error:nil];
    if (!list || [list componentsSeparatedByString:@"\n"].count != 137) return false;
    NSTask *check = [NSTask new];
    check.executableURL = [NSURL fileURLWithPath:@"/usr/bin/shasum"];
    check.arguments = @[@"-a", @"256", @"-c", @"data.sha256"];
    check.standardOutput = NSFileHandle.fileHandleWithNullDevice;
    if (![check launchAndReturnError:nil]) return false;
    [check waitUntilExit];
    return check.terminationStatus == 0;
}

static NSString *value(NSXMLElement *node, NSString *key) {
    return [node elementsForName:key].firstObject.stringValue ?: @"";
}

static NSInteger choose(const std::vector<std::string>& items, bool &left) {
    NSAlert *a = [NSAlert new];
    a.messageText = @"glmark2   ·   OpenGL";
    a.informativeText = @"800 × 600  ·  窗口预览包含像素读回\n完整测试约 6 分钟。按 Esc 可提前结束。";
    NSView *v = [[NSView alloc] initWithFrame:NSMakeRect(0,0,410,64)];
    NSPopUpButton *list = [[NSPopUpButton alloc] initWithFrame:NSMakeRect(0,34,410,28) pullsDown:NO];
    [list addItemWithTitle:@"动画演示   ·   马模型   ·   25 秒"];
    [list addItemWithTitle:@"完整测试   ·   上游默认 33 项"];
    [list.menu addItem:NSMenuItem.separatorItem];
    unsigned i=0;
    for (const auto &entry : items)
        [list addItemWithTitle:[NSString stringWithFormat:@"%02u   %s",++i,entry.c_str()]];
    NSButton *toggle = [NSButton checkboxWithTitle:@"在右侧为性能面板留出位置" target:nil action:nil];
    toggle.frame = NSMakeRect(2,1,400,24);
    toggle.state = NSControlStateValueOn;
    [v addSubview:list];
    [v addSubview:toggle];
    a.accessoryView = v;
    [a addButtonWithTitle:@"开始"];
    [a addButtonWithTitle:@"取消"];
    if ([a runModal] != NSAlertFirstButtonReturn) return -1;
    left = toggle.state == NSControlStateValueOn;
    return list.indexOfSelectedItem;
}

static int report(NSString *dir, int rc, bool full, const std::vector<std::string> &expected) {
    NSString *txt = [NSString stringWithContentsOfFile:[dir stringByAppendingPathComponent:@"run.log"]
        encoding:NSUTF8StringEncoding error:nil] ?: @"";
    NSURL *path = [NSURL fileURLWithPath:[dir stringByAppendingPathComponent:@"results.xml"]];
    NSXMLDocument *xml = [[NSXMLDocument alloc] initWithContentsOfURL:path options:NSXMLNodeLoadExternalEntitiesNever error:nil];
    NSArray<NSXMLElement *> *rows = [xml.rootElement elementsForName:@"benchmark"];
    NSString *gpu = value([xml.rootElement elementsForName:@"info"].firstObject,@"gl_renderer");
    unsigned good=0, index=0;
    NSMutableString *table=[NSMutableString stringWithString:@"scenario\tfps\tframe_ms\tstatus\n"];
    for (NSXMLElement *row in rows) {
        NSString *name=value(row,@"name"), *fps=value(row,@"fps"), *ms=value(row,@"frame_time");
        BOOL match=index<expected.size() && [name hasPrefix:[NSString stringWithFormat:@"[%s]",expected[index].c_str()]];
        BOOL valid=match && fps.integerValue>0 && ms.doubleValue>0 &&
            [value(row,@"status") isEqual:@"Success"];
        ++index;
        if (valid) ++good;
        [table appendFormat:@"%@\t%@\t%@\t%@\n",name,fps,ms,valid?@"RESULT":@"CHECK"];
    }
    [table writeToFile:[dir stringByAppendingPathComponent:@"scenes.tsv"] atomically:YES encoding:NSUTF8StringEncoding error:nil];
    NSString *status=@"未通过，未计分";
    NSString *details=[NSString stringWithFormat:@"%@\n已核对 %u / %zu 项。请查看运行日志。",gpu,good,expected.size()];
    NSRange frames=[txt rangeOfString:@"AppKit preview frames=" options:NSBackwardsSearch];
    BOOL drew=frames.location!=NSNotFound && [txt substringFromIndex:NSMaxRange(frames)].integerValue>0;
    bool sw=fallbackReported(txt.UTF8String ?: "");
    if (sw) {
        status=@"检测到软件回退，未计分";
        details=@"至少一项绘制未能保持硬件路径。请检查运行日志和单项结果。";
    }
    bool complete = drew && !sw && !rc && !previewEndedEarly() && good==expected.size() && rows.count==good &&
        [gpu localizedCaseInsensitiveContainsString:@"Adreno"] && ![txt containsString:@"Error:"] &&
        ![txt containsString:@"Set up failed"] && ![txt containsString:@"Unsupported"];
    if (complete && !full) {
        status=@"单项预览完成";
        details=[NSString stringWithFormat:@"%@\n%@ FPS  ·  %@ ms\n包含窗口读回开销，不计算总分。",
            gpu,value(rows.firstObject,@"fps"),value(rows.firstObject,@"frame_time")];
    } else if (complete) {
        NSRange marker=[txt rangeOfString:@"glmark2 Score:" options:NSBackwardsSearch];
        NSInteger score=marker.location==NSNotFound ? 0 : [txt substringFromIndex:NSMaxRange(marker)].integerValue;
        NSAlert *review=[NSAlert new];
        review.messageText=@"33 项都有结果，画面是否全程正常？";
        review.informativeText=@"出现黑屏、缺图、花屏或未观察到全部画面时，请保留为待核验。";
        [review addButtonWithTitle:@"待核验"];
        [review addButtonWithTitle:@"确认画面正常"];
        if (score>0 && [review runModal]==NSAlertSecondButtonReturn) {
            status=[NSString stringWithFormat:@"窗口测试得分   %ld",(long)score];
            details=[NSString stringWithFormat:@"%@\n33 / 33 项  ·  800 × 600\n包含像素读回。分数只适合同模式对比。",gpu];
        } else {
            status=@"待核验，未计分";
            details=@"保留了全部单项结果和日志。";
        }
    }
    [[NSString stringWithFormat:@"%@\n%@\n",status,details] writeToFile:[dir stringByAppendingPathComponent:@"summary.txt"]
        atomically:YES encoding:NSUTF8StringEncoding error:nil];
    message(status,details,dir);
    return complete ? 0 : 1;
}

int main(int argc, char **argv) {
    @autoreleasepool {
        const auto& items=DefaultBenchmarks::get();
        NSString *path=NSBundle.mainBundle.resourcePath;
        bool valid=path && chdir(path.fileSystemRepresentation)==0 && items.size()==33 && checkAssets();
        if (argc==2 && !strcmp(argv[1],"--check-kit")) {
            printf("entries=%zu assets=%s\n",items.size(),valid?"ok":"failed");
            return valid?0:2;
        }
        [NSApplication sharedApplication];
        [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];
        [NSApp finishLaunching];
        [NSApp activateIgnoringOtherApps:YES];
        if (!valid) {
            message(@"无法打开测试素材",@"请重新解包完整的应用，并确认当前用户可以读取所有素材。");
            return 2;
        }
        bool left=true;
        NSInteger pick=choose(items,left);
        if (pick<0) return 0;
        if (pick==2 || pick>=(NSInteger)items.size()+3) return 2;
        if (left) setenv("GLMARK2_PREVIEW_LEFT","1",1);
        else unsetenv("GLMARK2_PREVIEW_LEFT");
        NSDateFormatter *fmt=[NSDateFormatter new];
        fmt.dateFormat=@"yyyyMMdd-HHmmss";
        NSString *dir=[NSHomeDirectory() stringByAppendingPathComponent:
            [NSString stringWithFormat:@"Library/Logs/yudi-glmark2/%@-%d",[fmt stringFromDate:NSDate.date],getpid()]];
        if (![NSFileManager.defaultManager createDirectoryAtPath:dir withIntermediateDirectories:YES attributes:nil error:nil] ||
            !freopen([dir stringByAppendingPathComponent:@"run.log"].fileSystemRepresentation,"w",stdout) ||
            dup2(fileno(stdout),STDERR_FILENO)<0) {
            message(@"无法创建结果文件",@"请检查当前用户的日志目录和可用空间。");
            return 2;
        }
        setvbuf(stdout,nullptr,_IOLBF,0);
        std::vector<std::string> args={argv[0],"--results-file", [dir stringByAppendingPathComponent:@"results.xml"].fileSystemRepresentation};
        std::vector<std::string> expected;
        if (pick==1) {
            for (const auto &entry : items) expected.push_back(entry.substr(0,entry.find(':')));
        } else {
            std::string entry=pick==0 ? "build:use-vbo=true:duration=25" : items.at(pick-3);
            expected.push_back(entry.substr(0,entry.find(':')));
            args.emplace_back("-b");
            args.push_back(entry);
        }
        std::vector<char *> av;
        for (auto &arg:args) av.push_back(arg.data());
        av.push_back(nullptr);
        int rc=glmark2Main((int)args.size(),av.data());
        fflush(nullptr);
        previewHide();
        return report(dir,rc,pick==1,expected);
    }
}
