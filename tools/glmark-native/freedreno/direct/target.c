// SPDX-License-Identifier: GPL-2.0-or-later
// Candidate for the existing KGSL EGLDevice worker, with a current GL context.
// The session retains the granted fd until the last GPU and CPU use ends.
#define GL_GLEXT_PROTOTYPES 1
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GL/glcorearb.h>
#include <libdrm/drm_fourcc.h>
#include <linux/dma-buf.h>
#include <sys/ioctl.h>
#include <errno.h>
#include <string.h>
#include "frame.h"

struct target { GLuint fbo, texture; int fd; bool cpu; };

static bool has(const char *s,const char *name) {
    if (!s) return false;
    size_t len=strlen(name);
    for (const char *p=s;(p=strstr(p,name));p+=len)
        if ((p==s || p[-1]==' ') && (!p[len] || p[len]==' ')) return true;
    return false;
}
static bool sync_read(int fd,uint64_t mode) {
    struct dma_buf_sync req={.flags=DMA_BUF_SYNC_READ|mode};
    int rc;
    do rc=ioctl(fd,DMA_BUF_IOCTL_SYNC,&req); while (rc<0 && (errno==EINTR || errno==EAGAIN));
    return rc==0;
}
// Run once per fresh, owner-checked grant (zero-initialized target).
bool direct_import(struct target *t,EGLDisplay display,int fd) {
    const char *ext=eglQueryString(display,EGL_EXTENSIONS);
    if (fd<0 || t->fbo || !has(ext,"EGL_EXT_image_dma_buf_import") ||
        !has(ext,"EGL_EXT_image_dma_buf_import_modifiers")) return false;
    GLint count=0;
    glGetIntegerv(GL_NUM_EXTENSIONS,&count);
    bool storage=false;
    for (GLint i=0;i<count;i++) {
        const char *name=(const char *)glGetStringi(GL_EXTENSIONS,i);
        if (name && !strcmp(name,"GL_EXT_EGL_image_storage")) storage=true;
    }
    PFNGLEGLIMAGETARGETTEXSTORAGEEXTPROC bind=
        (PFNGLEGLIMAGETARGETTEXSTORAGEEXTPROC)eglGetProcAddress("glEGLImageTargetTexStorageEXT");
    if (!storage || !bind || glGetError()!=GL_NO_ERROR) return false;
    const EGLAttrib attrs[]={
        EGL_WIDTH,WIDTH,EGL_HEIGHT,HEIGHT,EGL_LINUX_DRM_FOURCC_EXT,DRM_FORMAT_ABGR8888,
        EGL_DMA_BUF_PLANE0_FD_EXT,fd,EGL_DMA_BUF_PLANE0_OFFSET_EXT,0,
        EGL_DMA_BUF_PLANE0_PITCH_EXT,PITCH,
        EGL_DMA_BUF_PLANE0_MODIFIER_LO_EXT,DRM_FORMAT_MOD_LINEAR,
        EGL_DMA_BUF_PLANE0_MODIFIER_HI_EXT,0,EGL_NONE};
    EGLImage im=eglCreateImage(display,EGL_NO_CONTEXT,EGL_LINUX_DMA_BUF_EXT,NULL,attrs);
    if (im==EGL_NO_IMAGE) return false;
    GLuint tex=0,fbo=0;
    glGenTextures(1,&tex);
    glBindTexture(GL_TEXTURE_2D,tex);
    bind(GL_TEXTURE_2D,im,NULL);
    EGLBoolean destroyed=eglDestroyImage(display,im);
    glGenFramebuffers(1,&fbo);
    glBindFramebuffer(GL_FRAMEBUFFER,fbo);
    glFramebufferTexture2D(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_TEXTURE_2D,tex,0);
    if (!destroyed || !fbo || !tex || glCheckFramebufferStatus(GL_FRAMEBUFFER)!=GL_FRAMEBUFFER_COMPLETE ||
        glGetError()!=GL_NO_ERROR) {
        glDeleteFramebuffers(1,&fbo); glDeleteTextures(1,&tex); return false;
    }
    *t=(struct target){fbo,tex,fd,false};
    return true;
}
// Only after the guest reissues this slot following provider release.
bool direct_begin(struct target *t) {
    if (!t->fbo || (t->cpu && !sync_read(t->fd,DMA_BUF_SYNC_END))) return false;
    t->cpu=false;
    glBindFramebuffer(GL_FRAMEBUFFER,t->fbo);
    glViewport(0,0,WIDTH,HEIGHT);
    return glGetError()==GL_NO_ERROR;
}
// Issue a completion record only on success. A failed sync ends the trial.
bool direct_ready(struct target *t) {
    if (!t->fbo || t->cpu) return false;
    glFinish();
    if (glGetError()!=GL_NO_ERROR || !sync_read(t->fd,DMA_BUF_SYNC_START)) return false;
    t->cpu=true;
    return true;
}
bool direct_destroy(struct target *t) {
    bool ok=!t->cpu || sync_read(t->fd,DMA_BUF_SYNC_END);
    glDeleteFramebuffers(1,&t->fbo); glDeleteTextures(1,&t->texture);
    *t=(struct target){0};
    return ok && glGetError()==GL_NO_ERROR;
}
