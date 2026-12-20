// SPDX-License-Identifier: MIT
// Read family support from the device returned to an ordinary Metal app.
// Never opens CGL, submits commands or changes the driver's capabilities.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <stdio.h>
#include <unistd.h>

int main(void) {
    @autoreleasepool {
        id<MTLDevice> dev = MTLCreateSystemDefaultDevice();
        if (!dev || ![dev respondsToSelector:@selector(supportsFamily:)]) return 2;
        printf("metal-info pid=%d class=%s name=%s registry=%llu\n",
               getpid(), NSStringFromClass([dev class]).UTF8String,
               dev.name.UTF8String, (unsigned long long)dev.registryID);
        const MTLGPUFamily families[] = {
            MTLGPUFamilyApple1, MTLGPUFamilyApple2, MTLGPUFamilyApple3,
            MTLGPUFamilyApple4, MTLGPUFamilyApple5, MTLGPUFamilyApple6,
            MTLGPUFamilyApple7, MTLGPUFamilyApple8, MTLGPUFamilyApple9,
            MTLGPUFamilyMac2, MTLGPUFamilyCommon1, MTLGPUFamilyCommon2,
            MTLGPUFamilyCommon3, MTLGPUFamilyMetal3,
        };
        for (size_t i=0; i<sizeof(families)/sizeof(families[0]); ++i) {
            printf("family=%ld supported=%d\n", (long)families[i],
                   (int)[dev supportsFamily:families[i]]);
        }
    }
    return 0;
}
