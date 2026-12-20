// SPDX-License-Identifier: GPL-3.0-or-later
// Headless EGL runner for upstream glmark2 SceneLoop and SceneConditionals.
#include <EGL/egl.h>
#include "canvas.h"
#include "scene.h"
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <ctime>
#include <vector>

namespace {
constexpr int W=1280, H=800;
constexpr int count=4;
GLuint textures[count], fbos[count];
void check(bool ok, const char *what) {
    if (!ok) {
        fprintf(stderr,"FAIL %s egl=%#x gl=%#x\n",what,eglGetError(),glGetError());
        exit(1);
    }
}
double ms() {
    timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    return t.tv_sec*1.e3 + t.tv_nsec*1.e-6;
}
void init() {
    EGLDisplay d=eglGetDisplay(EGL_DEFAULT_DISPLAY);
    check(d!=EGL_NO_DISPLAY && eglInitialize(d,nullptr,nullptr),"eglInitialize");
    const EGLint conf[]={EGL_SURFACE_TYPE,EGL_PBUFFER_BIT,EGL_RENDERABLE_TYPE,EGL_OPENGL_ES2_BIT,
                         EGL_RED_SIZE,8,EGL_GREEN_SIZE,8,EGL_BLUE_SIZE,8,EGL_ALPHA_SIZE,8,EGL_NONE};
    EGLConfig cfg;
    EGLint n=0;
    check(eglChooseConfig(d,conf,&cfg,1,&n)&&n==1,"eglChooseConfig");
    const EGLint surface[]={EGL_WIDTH,1,EGL_HEIGHT,1,EGL_NONE};
    EGLSurface s=eglCreatePbufferSurface(d,cfg,surface);
    const EGLint ctxattrs[]={EGL_CONTEXT_CLIENT_VERSION,2,EGL_NONE};
    EGLContext ctx=eglCreateContext(d,cfg,EGL_NO_CONTEXT,ctxattrs);
    check(ctx!=EGL_NO_CONTEXT && s!=EGL_NO_SURFACE && eglMakeCurrent(d,s,s,ctx),"EGL pbuffer");
    printf("GLMARK EGL renderer=%s version=%s size=%dx%d\n",glGetString(GL_RENDERER),glGetString(GL_VERSION),W,H);
    glGenFramebuffers(count,fbos);
    glGenTextures(count,textures);
    for(int i=0;i<count;i++){
        glBindTexture(GL_TEXTURE_2D,textures[i]);
        glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);
        glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA,W,H,0,GL_RGBA,GL_UNSIGNED_BYTE,nullptr);
        glBindFramebuffer(GL_FRAMEBUFFER,fbos[i]);
        glFramebufferTexture2D(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_TEXTURE_2D,textures[i],0);
        check(glCheckFramebufferStatus(GL_FRAMEBUFFER)==GL_FRAMEBUFFER_COMPLETE,"framebuffer");
    }
    glClearColor(0,0,0,0);
    glViewport(0,0,W,H);
    glDisable(GL_DITHER);
    glDisable(GL_DEPTH_TEST);
    glDisable(GL_CULL_FACE);
}
struct Offscreen : Canvas {
    Offscreen():Canvas(W,H){ projection_=LibMatrix::Mat4::perspective(60.0,W/float(H),1.0,1024.0); }
};
template<class T> struct Grid : T {
    explicit Grid(Canvas &c):T(c){}
    void frame(int f) {
        this->rotation_=float(f%600)*0.6f; // Identical angles independent of throughput
        this->draw();
    }
};
void pixels(int i) {
    glBindFramebuffer(GL_FRAMEBUFFER,fbos[i]);
    std::vector<unsigned char> img(W*H*4);
    glReadPixels(0,0,W,H,GL_RGBA,GL_UNSIGNED_BYTE,img.data());
    int covered=0,lit=0;
    for(size_t j=0;j<img.size();j+=4){
        if(img[j+3]) covered++;
        if(img[j]>12) lit++;
    }
    printf("CHECK slot=%d coverage=%d lit=%d\n",i,covered,lit);
    check(covered>W*H/4 && covered<W*H*3/5 && lit>100 && glGetError()==GL_NO_ERROR,"pixels");
}
template<class T> void run(Canvas& canvas,const char *name,int steps,bool loop) {
    Grid<T> scene(canvas);
    check(scene.set_option("fragment-steps",std::to_string(steps)) &&
          scene.set_option("fragment-precision","high,high,default,default"),"scene options");
    if(loop) check(scene.set_option("fragment-uniform","false") &&
                   scene.set_option("vertex-uniform","false"),"loop options");
    check(scene.prepare() && glGetError()==GL_NO_ERROR,"prepare");
    const auto batch=[&](int f,int size){
        for(int i=0;i<size;i++){
            glBindFramebuffer(GL_FRAMEBUFFER,fbos[i]);
            glClear(GL_COLOR_BUFFER_BIT);
            scene.frame(f+i);
        }
        const double submitted=ms();
        glFinish();
        return submitted;
    };
    batch(0,count);
    for(int i=0;i<count;i++)pixels(i);
    if(!getenv("GLMARK_CHECK")) for(int size : {1,count}) {
        const double warm=ms();
        do { batch(0,size); } while(ms()-warm<1000);
        std::vector<double> times;
        double encode=0;
        int frames=0;
        const double start=ms();
        double last=start;
        while(last-start<5000) {
            encode+=batch(frames,size)-last;
            frames+=size;
            const double now=ms();
            times.push_back(now-last);
            last=now;
        }
        check(glGetError()==GL_NO_ERROR,"render");
        std::sort(times.begin(),times.end());
        const double elapsed=last-start;
        printf("RESULT %s batch=%d n=%d ms=%.2f fps=%.2f p50_batch=%.3f p95_batch=%.3f submit_ms=%.3f wait_ms=%.3f\n",
               name,size,frames,elapsed,1000.*frames/elapsed,times[(times.size()-1)/2],
               times[size_t(ceil(times.size()*.95))-1],encode/frames,(elapsed-encode)/frames);
    }
    scene.finish();
}
}
int main(){
    setbuf(stdout,nullptr);
    init();
    Offscreen c;
    run<SceneLoop>(c,"loop1",1,true);
    run<SceneLoop>(c,"loop64",64,true);
    run<SceneConditionals>(c,"cond32",32,false);
    puts("GLMARK done");
}
