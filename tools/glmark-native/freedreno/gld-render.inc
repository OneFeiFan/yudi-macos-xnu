/* SPDX-License-Identifier: MIT
 * GLD sets both polygon faces and line/point defaults before its first draw.
 * This lab supports solid triangles with the normal viewport transform.
 * Do not silently render a different polygon mode or substitute CPU work.
 */
- (void)xcmGLUnsupportedState:(SEL)selector {
    NSString *why = [NSString stringWithFormat:@"Unsupported GL render state: %s", sel_getName(selector)];
    fprintf(stderr, "XCM GL %s\n", why.UTF8String);
    [_cmdBuf _abandonRenderEncoderWithError:[NSError errorWithDomain:MTLCommandBufferErrorDomain
        code:MTLCommandBufferErrorInternal userInfo:@{NSLocalizedDescriptionKey:why}]];
}
- (void)setTriangleFrontFillMode:(MTLTriangleFillMode)front backFillMode:(MTLTriangleFillMode)back {
    if (xcmTraceOn()) fprintf(stderr, "XCM GL polygon=%lu/%lu\n", (unsigned long)front, (unsigned long)back);
    if (front != back) { [self xcmGLUnsupportedState:_cmd]; return; }
    [self setTriangleFillMode:front];
}
- (void)setDepthClipModeSPI:(NSUInteger)mode {
    if (xcmTraceOn()) fprintf(stderr, "XCM GL depth clip=%lu\n", (unsigned long)mode);
    [self setDepthClipMode:(MTLDepthClipMode)mode];
}
- (void)setLineWidth:(float)width {
    if (xcmTraceOn()) fprintf(stderr, "XCM GL line width=%g\n", width);
    if (width != 1.0f) [self xcmGLUnsupportedState:_cmd];
}
- (void)setPointSize:(float)size {
    if (xcmTraceOn()) fprintf(stderr, "XCM GL point size=%g\n", size);
    if (size != 1.0f) [self xcmGLUnsupportedState:_cmd];
}
- (void)setViewportTransformEnabled:(BOOL)enabled {
    if (xcmTraceOn()) fprintf(stderr, "XCM GL viewport transform=%d\n", (int)enabled);
    if (!enabled) [self xcmGLUnsupportedState:_cmd];
}
- (void)setPrimitiveRestartEnabled:(BOOL)enabled {
    if (xcmTraceOn()) fprintf(stderr, "XCM GL primitive restart=%d\n", (int)enabled);
    if (enabled) [self xcmGLUnsupportedState:_cmd];
}
- (void)setPrimitiveRestartEnabled:(BOOL)enabled index:(NSUInteger)index {
    [self setPrimitiveRestartEnabled:enabled];
}
// GL chooses which vertex supplies flat varyings. B13 has no per-draw
// override, so the GL compiler rejects flat interpolation before encoding.
// Smooth/perspective interpolation and uniform-only fragments do not use it.
- (void)setProvokingVertexMode:(NSUInteger)mode {
    if (xcmTraceOn()) fprintf(stderr, "XCM GL provoking vertex=%lu\n", (unsigned long)mode);
    if (mode > 1) [self xcmGLUnsupportedState:_cmd];
}
- (void)setAlphaTestReferenceValue:(float)value {
    if (xcmTraceOn()) fprintf(stderr, "XCM GL alpha reference=%g\n", value);
    if (value != 0.0f) [self xcmGLUnsupportedState:_cmd];
}
- (void)setDepthTestMinBound:(float)minBound maxBound:(float)maxBound {
    if (minBound != 0.0f || maxBound != 1.0f) [self xcmGLUnsupportedState:_cmd];
}
- (void)setColorStoreActionOptions:(MTLStoreActionOptions)opts atIndex:(NSUInteger)index {
    if (opts || index >= 8) [self xcmGLUnsupportedState:_cmd];
}
- (void)setDepthStoreActionOptions:(MTLStoreActionOptions)opts {
    if (opts) [self xcmGLUnsupportedState:_cmd];
}
- (void)setStencilStoreActionOptions:(MTLStoreActionOptions)opts {
    if (opts) [self xcmGLUnsupportedState:_cmd];
}
- (void)setVertexAmplificationCount:(NSUInteger)count viewMappings:(const MTLVertexAmplificationViewMapping *)views {
    if (count != 1 || (views && (views->viewportArrayIndexOffset || views->renderTargetArrayIndexOffset)))
        [self xcmGLUnsupportedState:_cmd];
}
