// SPDX-License-Identifier: GPL-3.0-or-later
// Upstream FBO on CGL. Optional visible readback preview, no native swapchain.
#pragma once
#include "native-state.h"
#include "gl-state.h"
#include "gl-visual-config.h"
#include <OpenGL/OpenGL.h>
#include <dlfcn.h>

#ifdef GLMARK2_CGL_WINDOW
#include <vector>
#include <cstdio>
#include <cstdlib>
bool previewPump();
bool previewOpen(int, int);
bool previewPresent(const unsigned char *);
#endif

class NativeStateCGL final : public NativeState {
    WindowProperties size_;
#ifdef GLMARK2_CGL_WINDOW
    std::vector<unsigned char> rgba_;
    unsigned long frames_ = 0;
#endif
public:
    bool init_display() override {
#ifdef GLMARK2_CGL_WINDOW
        Options::frame_end = Options::FrameEndSwap;
        Log::info("AppKit FBO preview with per-frame readback. Not a native swap benchmark.\n");
        return true;
#else
        if (!Options::offscreen)
            Log::error("The CGL backend requires --off-screen\n");
        return Options::offscreen;
#endif
    }
    void *display() override { return this; }
    bool create_window(const WindowProperties &p) override {
#ifdef GLMARK2_CGL_WINDOW
        if (p.fullscreen || p.width<=0 || p.height<=0 || p.width>8192 || p.height>8192 ||
            !previewOpen(p.width,p.height)) return false;
        rgba_.resize(size_t(p.width)*p.height*4);
#endif
        size_ = p;
        return p.width > 0 && p.height > 0 && !p.fullscreen;
    }
    void *window(WindowProperties &p) override { p=size_; return &size_; }
    void visible(bool) override {}
#ifdef GLMARK2_CGL_WINDOW
    ~NativeStateCGL() override {
        std::fprintf(stderr,"AppKit preview frames=%lu\\n",frames_);
    }
    bool should_quit() override { return !previewPump(); }
    void flip() override {
        glReadPixels(0,0,size_.width,size_.height,GL_RGBA,GL_UNSIGNED_BYTE,rgba_.data());
        GLenum err = glGetError();
        if (err != GL_NO_ERROR) {
            Log::error("GL frame failed with %#x before presentation\\n",unsigned(err));
            std::exit(3);
        }
        if (!previewPresent(rgba_.data())) {
            Log::error("Cannot present FBO pixels\n");
            std::exit(2);
        }
        ++frames_;
    }
#else
    bool should_quit() override { return false; }
    void flip() override {}
#endif
};

class GLStateCGL final : public GLState {
    CGLPixelFormatObj format_ = nullptr;
    CGLContextObj ctx_ = nullptr;
    static GLADapiproc load(const char *name) {
        return reinterpret_cast<GLADapiproc>(dlsym(RTLD_DEFAULT, name));
    }
public:
    ~GLStateCGL() override {
        reset();
        if (format_) CGLReleasePixelFormat(format_);
    }
    bool init_display(void *, GLVisualConfig &) override {
        // Upstream desktop GLSL and EXT framebuffer entry points require compatibility GL.
        CGLPixelFormatAttribute attrs[] = {
            kCGLPFAOpenGLProfile, CGLPixelFormatAttribute(kCGLOGLPVersion_Legacy),
            kCGLPFAAccelerated, kCGLPFANoRecovery, CGLPixelFormatAttribute(0)
        };
        GLint n=0;
        return !CGLChoosePixelFormat(attrs, &format_, &n) && n && format_;
    }
    bool init_surface(void *target) override { return target != nullptr; }
    bool init_gl_extensions() override {
#define BIND(fn,ext) if (!(GLExtensions::fn = gl##fn##ext)) return false
        BIND(MapBuffer,); BIND(UnmapBuffer,);
        BIND(GenFramebuffers,EXT); BIND(DeleteFramebuffers,EXT); BIND(BindFramebuffer,EXT);
        BIND(FramebufferTexture2D,EXT); BIND(FramebufferRenderbuffer,EXT);
        BIND(CheckFramebufferStatus,EXT); BIND(GenRenderbuffers,EXT);
        BIND(DeleteRenderbuffers,EXT); BIND(BindRenderbuffer,EXT);
        BIND(RenderbufferStorage,EXT); BIND(GenerateMipmap,EXT);
#undef BIND
        return true;
    }
    bool valid() override {
        if (ctx_ && ctx_ == CGLGetCurrentContext()) return true;
        if (!ctx_) {
            CGLError err=CGLCreateContext(format_, nullptr, &ctx_);
            if (err || !ctx_) {
                Log::error("CGLCreateContext error %d\n",int(err));
                return false;
            }
        }
        GLint screen=-1, accel=0, rid=0;
        if (CGLSetCurrentContext(ctx_) || CGLGetVirtualScreen(ctx_, &screen) ||
            CGLDescribePixelFormat(format_,screen,kCGLPFAAccelerated,&accel) || !accel ||
            CGLGetParameter(ctx_,kCGLCPCurrentRendererID,&rid) || !rid) return false;
        return gladLoadGL(load) && init_gl_extensions();
    }
    bool reset() override {
        if (ctx_ && ctx_ == CGLGetCurrentContext() && CGLSetCurrentContext(nullptr)) return false;
        if (ctx_) CGLReleaseContext(ctx_);
        ctx_=nullptr;
        return true;
    }
    void swap() override { glFlush(); }
    bool gotNativeConfig(intptr_t &id) override { id=0; return format_ != nullptr; }
    void getVisualConfig(GLVisualConfig &v) override {
        // This specifies the benchmark's offscreen renderbuffers, not a window format.
        v.red=v.green=v.blue=v.alpha=8;
        v.depth=24; v.buffer=32; v.samples=0; v.stencil=0;
    }
};
