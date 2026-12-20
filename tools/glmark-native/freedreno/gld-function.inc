// SPDX-License-Identifier: MIT
// Optional B13 GLD experiment. See README for SPI references and tested OS.
// The system owns GL functions. Resolve them when the pipeline is created,
// after GLD has filled in its per-stage compilation data. Do not change the
// application's pipeline descriptor or advertise support for other IR types.
#include <CommonCrypto/CommonDigest.h>
#include "gld-metadata.h"
#include "gld-reflection.inc"

static id xcmGLProperty(id obj, const char *name) {
    SEL sel=sel_registerName(name);
    return [obj respondsToSelector:sel] ? ((id (*)(id,SEL))objc_msgSend)(obj,sel) : nil;
}
static NSData *xcmGLData(id value) {
    if (![value isKindOfClass:NSData.class] || ![value length] || [value length]>(16u<<20)) return nil;
    return [NSData dataWithBytes:[value bytes] length:[value length]];
}

// One function, two empty metadata records. All supported targets are LE.
static NSData *xcmGLArchive(uint8_t stage, const char *name, const void *bytes, size_t length) {
    if (!name || !*name || !bytes || length<4 || length>(16u<<20)) return nil;
    size_t n=strnlen(name,4096);
    if (n==4096) return nil;
    uint32_t magic=0;
    memcpy(&magic,bytes,sizeof magic);
    if (magic!=0x0b17c0de && magic!=0xdec04342) return nil;
    // LLVM can return either the complete Darwin wrapper or raw bitcode.
    __attribute__((objc_precise_lifetime)) NSMutableData *wrapper=nil;
    if (magic==0xdec04342) {
        uint32_t fields[]={0x0b17c0de,0,20,(uint32_t)length,UINT32_MAX};
        wrapper=[NSMutableData dataWithBytes:fields length:sizeof fields];
        [wrapper appendBytes:bytes length:length];
        bytes=wrapper.bytes;
        length=wrapper.length;
    } else {
        uint32_t h[5];
        if (length<sizeof h) return nil;
        memcpy(h,bytes,sizeof h);
        if (h[2]<sizeof h || h[2]>length || h[3]>length-h[2]) return nil;
    }
    NSMutableData *d=[NSMutableData dataWithLength:96];
    auto attr=[&](const char *key,const void *data,uint16_t len) {
        [d appendBytes:key length:4];
        [d appendBytes:&len length:2];
        [d appendBytes:data length:len];
    };
    unsigned char digest[CC_SHA256_DIGEST_LENGTH];
    CC_SHA256(bytes,(CC_LONG)length,digest);
    uint64_t offsets[3]={};
    attr("NAME",name,(uint16_t)(n+1));
    attr("TYPE",&stage,1);
    attr("HASH",digest,sizeof digest);
    attr("MDSZ",&length,sizeof length);
    attr("OFFT",offsets,sizeof offsets);
    const uint16_t versions[]={2,3,1,0};
    attr("VERS",versions,sizeof versions);
    [d appendBytes:"ENDT" length:4];
    uint32_t size=(uint32_t)d.length-92, count=1;
    // The extension terminator is outside the function record. Each
    // empty metadata list begins with its own byte count, excluding itself.
    [d appendBytes:"ENDT" length:4];
    uint64_t pub=d.length;
    const uint8_t empty[8]={4,0,0,0,'E','N','D','T'};
    [d appendBytes:empty length:8];
    [d appendBytes:empty length:8];
    uint8_t *raw=(uint8_t *)d.mutableBytes;
    const uint8_t abi[16]={'M','T','L','B',1,128,2,0,9,0,0,129,26,0,0,0};
    const uint64_t sections[]={d.length+length,88,size,pub,8,pub+8,8,d.length,length};
    memcpy(raw,abi,16);
    memcpy(raw+16,sections,sizeof sections);
    memcpy(raw+88,&count,4);
    memcpy(raw+92,&size,4);
    [d appendBytes:bytes length:length];
    return d;
}

static bool xcmGLFrame(NSData *data) {
    if (data.length<8) return false;
    uint32_t h[7]={};
    memcpy(h,data.bytes,std::min(sizeof h,(size_t)data.length));
    if (!h[0]) return h[1]==0x0b17c0de || h[1]==0xdec04342;
    if (h[0]==0x0b17c0de) return data.length>=20;
    if (h[0]==3) {
        if (data.length<sizeof h || h[1]>(1u<<20)) return false;
        for (int i=2;i<=4;i++) if (!h[i] || h[i]>(1u<<20)) return false;
        return true;
    }
    return (h[0]==1 || h[0]==2 || h[0]==4) && data.length>=16;
}


// GLD has already consumed its compiler-side plugin info by this boundary.
// Map the GLSL producer metadata. Keep all AIR arguments, entry
// points, resource bindings and LLVM metadata, including shared operands.
// Do not change the normal M2V parser to accept arbitrary unknown names.
static void *xcmGLForM2V(void *llvm, void *ctx, void *module, uint8_t stage, XcmGLReflection *reflection) {
    using Show=char *(*)(void *);
    using Release=void (*)(char *);
    using Buffer=void *(*)(const char *,size_t,const char *);
    using Parse=int (*)(void *,void *,void **,char **);
    auto show=xcmLoadFunction<Show>(llvm,"LLVMPrintModuleToString");
    auto release=xcmLoadFunction<Release>(llvm,"LLVMDisposeMessage");
    auto copy=xcmLoadFunction<Buffer>(llvm,"LLVMCreateMemoryBufferWithMemoryRangeCopy");
    auto parse=xcmLoadFunction<Parse>(llvm,"LLVMParseIRInContext");
    auto dispose=xcmLoadFunction<void (*)(void *)>(llvm,"LLVMDisposeModule");
    if (!show || !release || !copy || !parse || !dispose) {
        if (xcmTraceOn()) fprintf(stderr,"XCM GLIR IR APIs print=%d dispose=%d buffer=%d parse=%d\n",
            !!show,!!release,!!copy,!!parse);
        return module;
    }
    char *raw=show(module);
    if (!raw) return module;
    const size_t limit=16u<<20;
    size_t bytes=strnlen(raw,limit);
    if (bytes==limit) { release(raw); return module; }
    std::string text(raw,bytes);
    release(raw);
    // Only for our consenting probe, never the system session.
    if (xcmTraceOn() && getenv("YUDI_CGL_IR_TRACE") && bytes<=32768) {
        fprintf(stderr,"XCM GLIR dump-start stage=%u\n",stage);
        fwrite(text.data(),1,text.size(),stderr);
        fprintf(stderr,"\nXCM GLIR dump-end stage=%u\n",stage);
    }
    // GL's last-vertex convention cannot be silently lowered to Vulkan's
    // first-vertex convention. Until M2V maps the mode, decline flat input.
    if (stage == 1 && text.find("!\"air.flat\"") != std::string::npos) {
        if (xcmTraceOn()) fprintf(stderr,"XCM GL unsupported flat interpolation\n");
        dispose(module);
        return nullptr;
    }
    if (!xcmGLReflectResources(text,stage,reflection)) {
        if (xcmTraceOn()) fprintf(stderr,"XCM GL unsupported resource reflection stage=%u\n",stage);
        dispose(module);
        return nullptr;
    }
    if (!xcmGLMetadata(text)) return module;
    void *input=copy(text.data(),text.size(),"GLD");
    if (!input) return module;
    void *normalized=nullptr;
    char *message=nullptr;
    int failed=parse(ctx,input,&normalized,&message); // Parse takes ownership of input
    if (xcmTraceOn()) fprintf(stderr,"XCM GLIR stage=%u normalize=%d %.112s\n",
                             stage,!failed && !!normalized,message ?: "");
    if (message) release(message);
    if (failed || !normalized) return module;
    dispose(module);
    return normalized;
}
static NSData *xcmGLCompile(NSData *ir,NSData *options,uint8_t stage,NSString *entry,NSString **resolved,XcmGLReflection *reflection) {
    // Only load a matched pair for the installed compiler. Never mix LLVM versions.
    static std::mutex lock;
    std::lock_guard<std::mutex> exclusive(lock);
    static void *llvm=nullptr,*gl=nullptr;
    static bool ready=false;
    if (!llvm || !gl) {
        NSString *root=@"/System/Library/PrivateFrameworks/GPUCompiler.framework/Versions/";
        NSString *v=[[NSFileManager defaultManager] destinationOfSymbolicLinkAtPath:
            [root stringByAppendingString:@"Current"] error:nil];
        if (![v isEqualToString:@"32023"]) return nil;
        if (!llvm) llvm=dlopen("/System/Library/PrivateFrameworks/GPUCompiler.framework/Versions/32023/Libraries/libLLVM.dylib",RTLD_NOW|RTLD_LOCAL);
        if (!gl) gl=dlopen("/System/Library/Extensions/AppleMetalOpenGLRenderer.bundle/Contents/PlugIns/libGLDPlugin32023.dylib",RTLD_NOW|RTLD_LOCAL);
        if (!llvm || !gl) {
            if (xcmTraceOn()) fprintf(stderr,"XCM GLIR load LLVM=%d GLD=%d\n",llvm!=nullptr,gl!=nullptr);
            return nil;
        }
    }
    using Get=void *(*)(void *);
    using Drop=void (*)(void *);
    auto create=xcmLoadFunction<void *(*)()>(llvm,"LLVMContextCreate");
    auto destroy=xcmLoadFunction<Drop>(llvm,"LLVMContextDispose");
    auto dispose=xcmLoadFunction<Drop>(llvm,"LLVMDisposeModule");
    auto write=xcmLoadFunction<Get>(llvm,"LLVMWriteBitcodeToMemoryBuffer");
    auto bytes=xcmLoadFunction<Get>(llvm,"LLVMGetBufferStart");
    auto len=xcmLoadFunction<size_t (*)(void *)>(llvm,"LLVMGetBufferSize");
    auto release=xcmLoadFunction<Drop>(llvm,"LLVMDisposeMemoryBuffer");
    auto first=xcmLoadFunction<Get>(llvm,"LLVMGetFirstFunction");
    auto next=xcmLoadFunction<Get>(llvm,"LLVMGetNextFunction");
    auto decl=xcmLoadFunction<int (*)(void *)>(llvm,"LLVMIsDeclaration");
    auto name=xcmLoadFunction<const char *(*)(void *)>(llvm,"LLVMGetValueName");
    auto init=xcmLoadFunction<void (*)()>(gl,"oglCodeGenServiceInitialize");
    using Compile=void *(*)(void *,const void *,size_t,const void *,size_t,void **,size_t *);
    auto emit=xcmLoadFunction<Compile>(gl,"oglCodeGenServiceGenerateIRWithPluginDataAndPluginReturnData");
    if (!create||!destroy||!dispose||!write||!bytes||!len||!release||!first||!next||!decl||!name||!init||!emit) {
        if (xcmTraceOn()) fprintf(stderr,"XCM GLIR compiler interface unavailable\n");
        return nil;
    }
    if (!ready) { init(); ready=true; }
    void *ctx=create();
    if (!ctx) return nil;
    void *info=nullptr;
    size_t infoSize=0;
    void *module=emit(ctx,ir.bytes,ir.length,options.bytes,options.length,&info,&infoSize);
    if (info && infoSize && infoSize<=(16u<<20))
        reflection->_glPluginData[stage]=[NSData dataWithBytes:info length:infoSize];
    free(info);
    NSData *archive=nil;
    if (module) module=xcmGLForM2V(llvm,ctx,module,stage,reflection);
    if (module) {
        NSString *symbol=nil;
        for (void *fn=first(module);fn;fn=next(fn)) {
            if (decl(fn)) continue;
            const char *s=name(fn);
            if (!s || !*s) continue;
            NSString *text=[NSString stringWithUTF8String:s];
            if ([text isEqualToString:entry]) { symbol=text; break; }
            if (!symbol || [text isEqualToString:@"__main"] || [text isEqualToString:@"main"] ||
                [text isEqualToString:@"#main"]) symbol=text;
        }
        void *buffer=write(module);
        if (buffer) {
            archive=xcmGLArchive(stage,symbol.UTF8String,bytes(buffer),len(buffer));
            release(buffer);
            if (archive) *resolved=symbol;
        }
        dispose(module);
    }
    destroy(ctx);
    return archive;
}

static XcmFunction *xcmGLFunction(id dev,id fn,uint8_t stage,NSError **error,XcmGLReflection *reflection) {
    if (!fn || [fn isKindOfClass:XcmFunction.class]) return fn;
    SEL type=sel_registerName("bitcodeType");
    unsigned kind=[fn respondsToSelector:type] ? ((uint8_t (*)(id,SEL))objc_msgSend)(fn,type) : 0;
    NSData *ir=xcmGLData(xcmGLProperty(fn,"bitcodeData"));
    if (!ir) {
        id lib=xcmGLProperty(fn,"libraryData");
        ir=xcmGLData(xcmGLProperty(xcmGLProperty(lib,"libraryDataContents"),"bitcodeData"));
        if (!ir) ir=xcmGLData(xcmGLProperty(lib,"bitcodeData"));
    }
    NSData *options=xcmGLData(xcmGLProperty(fn,"pluginData"));
    NSString *entry=xcmGLProperty(fn,"name");
    if (xcmTraceOn()) fprintf(stderr,"XCM GLIR stage=%u cls=%s kind=%u n=%zu params=%zu valid=%d\n",
        stage,object_getClassName(fn),kind,(size_t)ir.length,(size_t)options.length,xcmGLFrame(ir));
    if (kind!=1 || !xcmGLFrame(ir) || options.length<(stage ? 0x70u:0x80u)) return nil;
    __block NSString *name=nil;
    __block NSData *archive=nil;
    xcmOnLargeStack(^{
        NSString *symbol=nil;
        archive=xcmGLCompile(ir,options,stage,entry,&symbol,reflection);
        name=symbol;
    });
    id<MTLLibrary> lib=archive ? xcmDev_newLibraryFromNSData(dev,archive,"system-gl",error) : nil;
    id result=lib ? [lib newFunctionWithName:name] : nil;
    if (xcmTraceOn()) fprintf(stderr,"XCM GLIR stage=%u archive=%zu name=%s lib=%d fn=%d status=%.260s\n",
        stage,(size_t)archive.length,name.UTF8String ?: "-",lib!=nil,result!=nil,
        result ? "ok" : (xm2v_last_error() ?: "-"));
    return result;
}
