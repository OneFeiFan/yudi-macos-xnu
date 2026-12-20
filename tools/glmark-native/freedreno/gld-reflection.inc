// SPDX-License-Identifier: MIT
// GLD uses the pipeline reflection to decide which resources to bind. Read
// GLD's own AIR annotations while they are still available, before the
// translator removes compiler-only records. Do not infer bindings from
// source order, the number of uniforms, or the values supplied by a client.
#pragma clang diagnostic push
#pragma clang diagnostic ignored "-Wdeprecated-declarations"
@interface XcmGLArgument : MTLArgument <MTLBufferBinding> {
@public
    NSString *_glName;
    NSUInteger _glArgument, _glSlot, _glSize, _glAlign, _glLength;
    MTLDataType _glType;
}
@end
@implementation XcmGLArgument
- (void)doesNotRecognizeSelector:(SEL)sel {
    if (xcmTraceOn()) fprintf(stderr,"XCM GL missing %s %s\n",object_getClassName(self),sel_getName(sel));
    [super doesNotRecognizeSelector:sel];
}
- (NSString *)name { return _glName; }
- (MTLArgumentType)type { return MTLArgumentTypeBuffer; }
- (MTLBindingAccess)access { return MTLBindingAccessReadOnly; }
- (NSUInteger)index { return _glSlot; }
- (NSUInteger)argumentIndex { return _glArgument; }
- (BOOL)isUsed { return YES; }
- (BOOL)isActive { return YES; }
- (BOOL)isArgument { return YES; }
- (NSUInteger)bufferAlignment { return _glAlign; }
- (NSUInteger)bufferDataSize { return _glSize; }
- (MTLDataType)bufferDataType { return _glType; }
- (NSUInteger)arrayLength { return _glLength; }
- (MTLStructType *)bufferStructType { return nil; }
- (MTLPointerType *)bufferPointerType { return nil; }
- (MTLType *)dataTypeDescription { return nil; }
@end
#pragma clang diagnostic pop

@interface XcmGLReflection : MTLRenderPipelineReflection {
@public
    NSArray *_glBuffers[2];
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
- (NSArray *)vertexArguments { return _glBuffers[0] ?: @[]; }
- (NSArray *)fragmentArguments {
    if (xcmTraceOn()) fprintf(stderr,"XCM GL reflection fragmentArguments count=%lu\n",(unsigned long)_glBuffers[1].count);
    return _glBuffers[1] ?: @[];
}
- (NSArray *)vertexBindings { return _glBuffers[0] ?: @[]; }
- (NSArray *)fragmentBindings { return _glBuffers[1] ?: @[]; }
- (NSArray *)tileBindings { return @[]; }
- (NSArray *)tileArguments { return @[]; }
- (NSArray *)objectBindings { return @[]; }
- (NSArray *)meshBindings { return @[]; }
- (NSData *)vertexPluginReturnData { return _glPluginData[0]; }
- (NSData *)fragmentPluginReturnData { return _glPluginData[1]; }
@end

static bool xcmGLReflectBuffers(const std::string &text,uint8_t stage,XcmGLReflection *reflection) {
    if (!reflection || stage>1) return false;
    NSMutableArray *args=[NSMutableArray array];
    size_t at=0;
    uint32_t slots=0;
    while ((at=text.find("!\"air.buffer\",",at))!=std::string::npos) {
        size_t begin=text.rfind('\n',at);
        unsigned argument=0;
        if (begin==std::string::npos || sscanf(text.c_str()+begin+1,"!%*9u = !{i32 %9u,",&argument)!=1)
            return false;
        size_t end=text.find('\n',at);
        if (end==std::string::npos) return false;
        std::string record=text.substr(at,end-at);
        at=end+1;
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
        if (record.find("!\"air.read\"")==std::string::npos ||
            !number("!\"air.location_index\"",&slot,&length) ||
            !number("!\"air.arg_type_size\"",&size) || !number("!\"air.arg_type_align_size\"",&align) ||
            slot>=31 || length!=1 || (slots & (1u<<slot)) || !size || !align ||
            type!="uchar" || name.empty() || name.find('\\')!=std::string::npos) return false;
        XcmGLArgument *arg=[[XcmGLArgument alloc] init];
        arg->_glName=[NSString stringWithUTF8String:name.c_str()];
        if (!arg->_glName) return false;
        arg->_glArgument=argument;
        arg->_glSlot=slot;
        arg->_glSize=size;
        arg->_glAlign=align;
        arg->_glLength=length;
        arg->_glType=MTLDataTypeUChar;
        [args addObject:arg];
        slots|=1u<<slot;
        if (xcmTraceOn()) fprintf(stderr,"XCM GL reflection stage=%u slot=%u size=%u align=%u name=%s\n",
                                  stage,slot,size,align,name.c_str());
    }
    reflection->_glBuffers[stage]=[args copy];
    return true;
}
