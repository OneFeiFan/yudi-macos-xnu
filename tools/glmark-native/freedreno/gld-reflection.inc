// SPDX-License-Identifier: MIT
// GLD uses the pipeline reflection to decide which resources to bind. Read
// GLD's own AIR annotations while they are still available, before the
// translator removes compiler-only records. Do not infer bindings from
// source order, the number of uniforms, or the values supplied by a client.
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
@interface XcmGLArgument : MTLArgument <MTLBinding> {
@public
    NSString *_glName;
    NSUInteger _glArgument, _glSlot, _glLength;
    MTLArgumentType _glKind;
}
@end
@implementation XcmGLArgument
- (void)doesNotRecognizeSelector:(SEL)sel {
    if (xcmTraceOn()) fprintf(stderr,"XCM GL missing %s %s\n",object_getClassName(self),sel_getName(sel));
    [super doesNotRecognizeSelector:sel];
}
- (NSString *)name { return _glName; }
- (MTLArgumentType)type { return _glKind; }
- (MTLBindingAccess)access { return MTLBindingAccessReadOnly; }
- (NSUInteger)index { return _glSlot; }
- (NSUInteger)argumentIndex { return _glArgument; }
- (BOOL)isUsed { return YES; }
- (BOOL)isActive { return YES; }
- (BOOL)isArgument { return YES; }
- (NSUInteger)arrayLength { return _glLength; }
- (MTLType *)dataTypeDescription { return nil; }
@end

@interface XcmGLBufferArgument : XcmGLArgument <MTLBufferBinding> {
@public
    NSUInteger _glSize, _glAlign;
}
@end
@implementation XcmGLBufferArgument
- (NSUInteger)bufferAlignment { return _glAlign; }
- (NSUInteger)bufferDataSize { return _glSize; }
- (MTLDataType)bufferDataType { return MTLDataTypeUChar; }
- (MTLStructType *)bufferStructType { return nil; }
- (MTLPointerType *)bufferPointerType { return nil; }
@end

// Only sampled 2D float textures pass the AIR checks below.
@interface XcmGLTextureArgument : XcmGLArgument <MTLTextureBinding>
@end
@implementation XcmGLTextureArgument
- (MTLTextureType)textureType { return MTLTextureType2D; }
- (MTLDataType)textureDataType { return MTLDataTypeFloat; }
- (BOOL)isDepthTexture { return NO; }
@end
#pragma clang diagnostic pop

@interface XcmGLReflection : MTLRenderPipelineReflection {
@public
    NSArray *_glBindings[2];
    NSData *_glPluginData[2];
}
@end
@implementation XcmGLReflection
- (void)doesNotRecognizeSelector:(SEL)sel {
    if (xcmTraceOn()) fprintf(stderr,"XCM GL missing %s %s\n",object_getClassName(self),sel_getName(sel));
    [super doesNotRecognizeSelector:sel];
}
// No additional GLD linker flags or hardware performance dictionary are
// available on this bridge. Bindings come from the concrete AIR arguments.
- (uint64_t)usageFlags {
    if (xcmTraceOn()) fprintf(stderr,"XCM GL reflection usageFlags\n");
    return 0;
}
- (NSDictionary *)performanceStatistics {
    if (xcmTraceOn()) fprintf(stderr,"XCM GL reflection performanceStatistics\n");
    return @{};
}
- (NSArray *)vertexArguments { return _glBindings[0] ?: @[]; }
- (NSArray *)fragmentArguments {
    if (xcmTraceOn()) fprintf(stderr,"XCM GL reflection fragmentArguments count=%lu\n",(unsigned long)_glBindings[1].count);
    return _glBindings[1] ?: @[];
}
- (NSArray *)vertexBindings { return _glBindings[0] ?: @[]; }
- (NSArray *)fragmentBindings { return _glBindings[1] ?: @[]; }
- (NSArray *)tileBindings { return @[]; }
- (NSArray *)tileArguments { return @[]; }
- (NSArray *)objectBindings { return @[]; }
- (NSArray *)meshBindings { return @[]; }
- (NSData *)vertexPluginReturnData { return _glPluginData[0]; }
- (NSData *)fragmentPluginReturnData { return _glPluginData[1]; }
@end

static bool xcmGLReflectResources(const std::string &text,uint8_t stage,XcmGLReflection *reflection) {
    if (!reflection || stage>1) return false;
    NSMutableArray *args=[NSMutableArray array];
    size_t at=0;
    // The same numerical index is valid once in each of Metal's separate
    // buffer, texture and sampler tables. Keep the AIR argument order.
    uint32_t buffers=0, textures=0, samplers=0;
    while ((at=text.find("\n!",at))!=std::string::npos) {
        size_t begin=++at;
        size_t end=text.find('\n',begin);
        if (end==std::string::npos) end=text.size();
        std::string record=text.substr(begin,end-begin);
        at=end;
        bool buffer=record.find("!\"air.buffer\",")!=std::string::npos;
        bool texture=record.find("!\"air.texture\",")!=std::string::npos;
        bool sampler=record.find("!\"air.sampler\",")!=std::string::npos;
        if (!buffer && !texture && !sampler) continue;
        unsigned argument=0;
        if (buffer+texture+sampler!=1 ||
            sscanf(record.c_str(),"!%*9u = !{i32 %9u,",&argument)!=1) return false;
        auto number=[&](const char *key,unsigned *first,unsigned *second=nullptr) {
            size_t begin=record.find(key);
            if (begin==std::string::npos) return false;
            const char *value=record.c_str()+begin+strlen(key);
            return second ? sscanf(value,", i32 %9u, i32 %9u",first,second)==2
                          : sscanf(value,", i32 %9u",first)==1;
        };
        auto string=[&](const char *key) {
            size_t begin=record.find(key);
            if (begin==std::string::npos) return std::string();
            begin+=strlen(key);
            size_t stop=record.find('"',begin);
            if (stop==std::string::npos || stop-begin>255) return std::string();
            return record.substr(begin,stop-begin);
        };
        unsigned slot=0,length=0,size=0,align=0;
        std::string name=string("!\"air.arg_name\", !\"");
        std::string type=string("!\"air.arg_type_name\", !\"");
        if (!number("!\"air.location_index\"",&slot,&length) || length!=1 ||
            name.empty() || name.find('\\')!=std::string::npos) return false;
        uint32_t &slots=buffer ? buffers : (texture ? textures : samplers);
        if (slot>=(buffer ? 31u : texture ? 32u : 16u) || (slots & (1u<<slot))) return false;
        XcmGLArgument *arg;
        if (buffer) {
            if (record.find("!\"air.read\"")==std::string::npos || type!="uchar" ||
                !number("!\"air.arg_type_size\"",&size) || !size ||
                !number("!\"air.arg_type_align_size\"",&align) || !align) return false;
            XcmGLBufferArgument *item=[[XcmGLBufferArgument alloc] init];
            item->_glSize=size;
            item->_glAlign=align;
            arg=item;
            arg->_glKind=MTLArgumentTypeBuffer;
        } else if (texture) {
            if (type!="texture2d<float, sample>" || record.find("!\"air.sample\"")==std::string::npos)
                return false;
            arg=[[XcmGLTextureArgument alloc] init];
            arg->_glKind=MTLArgumentTypeTexture;
        } else {
            if (type!="sampler") return false;
            arg=[[XcmGLArgument alloc] init];
            arg->_glKind=MTLArgumentTypeSampler;
        }
        arg->_glName=[NSString stringWithUTF8String:name.c_str()];
        if (!arg->_glName) return false;
        arg->_glArgument=argument;
        arg->_glSlot=slot;
        arg->_glLength=length;
        [args addObject:arg];
        slots|=1u<<slot;
        if (xcmTraceOn()) fprintf(stderr,"XCM GL reflection stage=%u slot=%u size=%u align=%u name=%s kind=%lu argument=%u\n",
                                  stage,slot,size,align,name.c_str(),(unsigned long)arg->_glKind,argument);
    }
    reflection->_glBindings[stage]=[args copy];
    return true;
}
