// SPDX-License-Identifier: MIT
// Link only to the system OpenGL framework. No fallback context or vendor overrides.
#define GL_SILENCE_DEPRECATION 1
#include <OpenGL/OpenGL.h>
#ifdef FDGL_LEGACY
#include <OpenGL/gl.h>
#include <OpenGL/glext.h>
// Use the same GL 2.1 profile and EXT FBO calls as upstream glmark2.
#define glGenFramebuffers glGenFramebuffersEXT
#define glBindFramebuffer glBindFramebufferEXT
#define glFramebufferTexture2D glFramebufferTexture2DEXT
#define glCheckFramebufferStatus glCheckFramebufferStatusEXT
#define glDeleteFramebuffers glDeleteFramebuffersEXT
#define PROFILE kCGLOGLPVersion_Legacy
#define PROFILE_NAME "legacy"
#else
#include <OpenGL/gl3.h>
#define PROFILE kCGLOGLPVersion_3_2_Core
#define PROFILE_NAME "core32"
#endif
#include <unistd.h>
#include <mach-o/dyld.h>
#include "pixels.h"
#ifdef FDGL_VISUAL
#include "cgl-visual.h"
#endif

static int loaded(const char *suffix) {
    size_t n=strlen(suffix);
    for (uint32_t i=0;i<_dyld_image_count();i++) {
        const char *path=_dyld_get_image_name(i);
        if (path && strlen(path)>=n && !strcmp(path+strlen(path)-n,suffix)) return 1;
    }
    return 0;
}

int main(int argc, char **argv) {
    int metal=argc==2 && !strcmp(argv[1],"--apple-metal");
    if (argc!=1 && !metal) return 2;
    setvbuf(stdout,NULL,_IONBF,0);
    printf("route=%s\n",metal ? "apple-metal" : "direct-freedreno");
    CGLPixelFormatAttribute attrs[] = {
        kCGLPFAOpenGLProfile, (CGLPixelFormatAttribute)PROFILE,
        kCGLPFAAccelerated, kCGLPFANoRecovery, (CGLPixelFormatAttribute)0
    };
    CGLPixelFormatObj fmt = NULL;
    CGLContextObj ctx = NULL;
    GLint n = 0, accelerated = 0, id = 0, screen = -1;
    int rc = 21;
    const char *step="choose";
    CGLError err = CGLChoosePixelFormat(attrs, &fmt, &n);
    printf("backend=system-cgl pid=%ld profile=" PROFILE_NAME " choose=%d formats=%d\n",
           (long)getpid(), err, n);
    if (err || !fmt || n < 1) goto out;
    rc = 22;
    GLint fmt_id=0;
    step="describe-accelerated";
    if ((err=CGLDescribePixelFormat(fmt,0,kCGLPFAAccelerated,&accelerated))) goto out;
    step="describe-id";
    if ((err=CGLDescribePixelFormat(fmt,0,kCGLPFARendererID,&fmt_id))) goto out;
    printf("format_id=%#x accelerated=%d\n",fmt_id,accelerated);
    step="create";
    if ((err=CGLCreateContext(fmt,NULL,&ctx)) || !ctx) goto out;
    step="current";
    if ((err=CGLSetCurrentContext(ctx))) goto out;
    step="screen";
    if ((err=CGLGetVirtualScreen(ctx,&screen))) goto out;
    step="active-accelerated";
    if ((err=CGLDescribePixelFormat(fmt,screen,kCGLPFAAccelerated,&accelerated))) goto out;
    step="active-id";
    if ((err=CGLGetParameter(ctx,kCGLCPCurrentRendererID,&id))) goto out;
    step="gl-strings";
    const char *vendor = (const char *)glGetString(GL_VENDOR);
    const char *renderer = (const char *)glGetString(GL_RENDERER);
    const char *version = (const char *)glGetString(GL_VERSION);
    rc = 23;
    if (!vendor || !renderer || !version || glGetError() != GL_NO_ERROR) goto out;
    printf("screen=%d renderer_id=%#x accelerated=%d vendor=%s renderer=%s version=%s\n",
           screen, id, accelerated, vendor, renderer, version);
    // Require the actual backend as well as a separately correlated KGSL trace.
    if (!accelerated || !id || strcasestr(renderer,"software") || strcasestr(renderer,"zink")) goto out;
    if (metal) {
        if (!loaded("/AppleMetalOpenGLRenderer") || !loaded("/XnuCpuMetal")) goto out;
    } else if (!strcasestr(vendor,"freedreno") || strncmp(renderer,"FD",2)) goto out;
    step="draw";
#ifdef FDGL_VISUAL
    rc = visual_test();
#else
    rc = check_pixels() ? 24 : 0;
#endif
out:
    printf("step=%s cgl_error=%d context=%d\n",step,err,ctx!=NULL);
    printf("apple_gld=%d xnu_metal=%d\n",loaded("/AppleMetalOpenGLRenderer"),loaded("/XnuCpuMetal"));
    if (ctx) {
        if (CGLSetCurrentContext(NULL) && !rc) rc = 25;
        CGLReleaseContext(ctx);
    }
    if (fmt) CGLReleasePixelFormat(fmt);
    printf("cgl_rc=%d error=%d\n", rc, err);
    return rc;
}
