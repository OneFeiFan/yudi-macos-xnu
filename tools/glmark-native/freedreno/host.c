// SPDX-License-Identifier: MIT
#define _GNU_SOURCE
#define GL_GLEXT_PROTOTYPES 1
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GL/glcorearb.h>
#include <dirent.h>
#include <sys/stat.h>
#include <unistd.h>
#include "pixels.h"

static int kgsl_open(void) {
    struct stat gpu,fd;
    if (stat("/dev/kgsl-3d0",&gpu) || !S_ISCHR(gpu.st_mode)) return 0;
    DIR *dir=opendir("/proc/self/fd");
    if (!dir) return 0;
    int found=0;
    struct dirent *e;
    while ((e=readdir(dir))) {
        if (!fstatat(dirfd(dir),e->d_name,&fd,0) && S_ISCHR(fd.st_mode) && fd.st_rdev==gpu.st_rdev)
            found++;
    }
    closedir(dir);
    return found;
}
// lfdevs PR 139. KGSL is a non-DRM EGLDevice. Never select devices[0]
// implicitly or request a software fallback on systems without KGSL.
#ifndef EGL_EXT_device_type
#define EGL_DEVICE_TYPE_EXT 0x3590
#define EGL_DEVICE_TYPE_OTHER_EXT 0x3591
#endif
static EGLDisplay kgsl_display(EGLint *major, EGLint *minor) {
    PFNEGLQUERYDEVICESEXTPROC devices=(PFNEGLQUERYDEVICESEXTPROC)eglGetProcAddress("eglQueryDevicesEXT");
    PFNEGLQUERYDEVICESTRINGEXTPROC prop=(PFNEGLQUERYDEVICESTRINGEXTPROC)eglGetProcAddress("eglQueryDeviceStringEXT");
    PFNEGLQUERYDEVICEATTRIBEXTPROC attr=(PFNEGLQUERYDEVICEATTRIBEXTPROC)eglGetProcAddress("eglQueryDeviceAttribEXT");
    PFNEGLQUERYDISPLAYATTRIBEXTPROC bound=(PFNEGLQUERYDISPLAYATTRIBEXTPROC)eglGetProcAddress("eglQueryDisplayAttribEXT");
    EGLDeviceEXT list[32];
    EGLint count=0;
    if (!devices || !prop || !attr || !bound || !devices(32,list,&count) || count>32)
        return EGL_NO_DISPLAY;
    printf("egl_devices=%d\n",count);
    for (int i=0;i<count;i++) {
        const char *ext=prop(list[i],EGL_EXTENSIONS);
        EGLAttrib type=0, current=0;
        if (!ext || !strstr(ext,"EGL_EXT_device_type") || strstr(ext,"EGL_MESA_device_software") ||
            strstr(ext,"EGL_EXT_device_drm") || !attr(list[i],EGL_DEVICE_TYPE_EXT,&type) ||
            type!=EGL_DEVICE_TYPE_OTHER_EXT) continue;
        EGLDisplay d=eglGetPlatformDisplay(EGL_PLATFORM_DEVICE_EXT,list[i],NULL);
        if (d==EGL_NO_DISPLAY || !eglInitialize(d,major,minor)) continue;
        if (bound(d,EGL_DEVICE_EXT,&current) && (EGLDeviceEXT)current==list[i] && kgsl_open()) {
            printf("egl_device=%d bound=1 kgsl=1\n",i);
            return d;
        }
        eglTerminate(d);
    }
    return EGL_NO_DISPLAY;
}
#ifdef XR_FDGL_PROBE
#include "request.h"
int fdgl_draw(const struct fdgl_ink *ink, const struct fdgl_mesh *mesh, struct fdgl_pixels *result) {
#else
int main(void) {
#endif
    setvbuf(stdout,NULL,_IONBF,0);
    printf("backend=egl-device pid=%ld\n",(long)getpid());
    if (kgsl_open()) return 11;
    EGLint major,minor;
    EGLDisplay d=kgsl_display(&major,&minor);
    if (d==EGL_NO_DISPLAY) {
        fprintf(stderr,"initialize=%#x\n",eglGetError());
        return 12;
    }
    printf("egl=%d.%d vendor=%s\n",major,minor,eglQueryString(d,EGL_VENDOR));
    EGLint attrs[]={EGL_CONTEXT_MAJOR_VERSION,3,EGL_CONTEXT_MINOR_VERSION,2,
                    EGL_CONTEXT_OPENGL_PROFILE_MASK,EGL_CONTEXT_OPENGL_CORE_PROFILE_BIT,EGL_NONE};
    int rc=13;
    if (!eglBindAPI(EGL_OPENGL_API)) goto out;
    EGLContext ctx=eglCreateContext(d,EGL_NO_CONFIG_KHR,EGL_NO_CONTEXT,attrs);
    if (!ctx) goto out;
    if (eglMakeCurrent(d,EGL_NO_SURFACE,EGL_NO_SURFACE,ctx)) {
        const char *vendor=(const char *)glGetString(GL_VENDOR);
        const char *renderer=(const char *)glGetString(GL_RENDERER);
        int live=kgsl_open();
        printf("GL_VENDOR=%s GL_RENDERER=%s GL_VERSION=%s kgsl_fd_count=%d\n",
               vendor,renderer,glGetString(GL_VERSION),live);
        rc=14;
        if (live && vendor && renderer && strstr(vendor,"freedreno") &&
            !strncmp(renderer,"FD",2) && !strcasestr(renderer,"zink")) {
#ifdef XR_FDGL_PROBE
            rc=draw_pixels(ink->rgba, mesh, result->rgba) ? 15 : 0;
#else
            rc=check_pixels() ? 15 : 0;
#endif
        }
        eglMakeCurrent(d,EGL_NO_SURFACE,EGL_NO_SURFACE,EGL_NO_CONTEXT);
    }
    eglDestroyContext(d,ctx);
out:
    if (rc) fprintf(stderr,"host failed stage=%d egl=%#x\n",rc,eglGetError());
    eglTerminate(d);
    eglReleaseThread();
    int remaining=kgsl_open();
    if (!rc && remaining) rc=16;
    printf("host_rc=%d remaining_kgsl_fds=%d\n",rc,remaining);
    return rc;
}
