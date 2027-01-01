// SPDX-License-Identifier: MIT
// Same LocalCompiler class as the candidate bundle; no Metal command encoding.
#import <Foundation/Foundation.h>
#include <dlfcn.h>
#include <mutex>
#include <limits.h>
#include <time.h>
#include "driver/StageCache.h"
#include "driver/AirEnvelope.h"
#include "ProbeCompiler.inc"
#include "fixture.h"

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc!=2 || getuid()<501) return 64;
        NSBundle *bundle=[NSBundle bundleWithPath:@"/Library/GPUBundles/TurnipMetal.bundle"];
        if (!bundle) return 65;
        const bool cold=!strcmp(argv[1],"build");
        if (!cold && strcmp(argv[1],"reuse")) return 64;
        LocalCompiler compiler(bundle);
        if (!compiler.disk.enabled()) {
            fprintf(stderr,"YUDI_PROBE cache unavailable uid=%u compiler=%d\n",getuid(),!!compiler.instance);
            return 66;
        }
        shader::CompileKey key{};
        key.stage=shader::Stage::Compute;
        NSString *err=nil;
        auto start=clock_gettime_nsec_np(CLOCK_UPTIME_RAW);
        NSData *one=compiler.compile({fixture,sizeof fixture},key,nil,&err);
        auto elapsed=clock_gettime_nsec_np(CLOCK_UPTIME_RAW)-start;
        if (!one) { fprintf(stderr,"YUDI_PROBE %s\n",err.UTF8String); return 67; }
        NSData *two=compiler.compile({fixture,sizeof fixture},key,nil,&err);
        auto bytes=yudi::Bytes{static_cast<const uint8_t *>(one.bytes),one.length};
        if (![one isEqualToData:two] || !yudi::StageCache::matches(bytes,key)) return 68;
        printf("YUDI_PROBE pid=%d disk=%llu builds=%llu ram=%llu writes=%llu native=%zu us=%llu digest=",
               getpid(),compiler.diskHits,compiler.compiles,compiler.ramHits,compiler.writes,
               bytes.size(),(unsigned long long)(elapsed/1000));
        for(auto b : yudi::digest(bytes)) printf("%02x",b);
        puts("");
        return !(compiler.ramHits==1 && compiler.compiles==cold && compiler.diskHits==!cold &&
                 compiler.writes==cold);
    }
}
