// SPDX-License-Identifier: GPL-3.0-or-later
// Isolate AppKit presentation from model formats and multi-attribute shaders.
#pragma once
#include <math.h>
#include <time.h>
extern int visualOpen(int,int);
extern int visualPump(void);
extern int visualPresent(const unsigned char *);

static double now_s(void) {
    struct timespec ts;
    clock_gettime(CLOCK_MONOTONIC,&ts);
    return ts.tv_sec+ts.tv_nsec*1e-9;
}

static int visual_test(void) {
    enum { w=640, h=480, count=8 };
    static unsigned char pixels[h][w][4];
    static const unsigned char palette[count][3]={
        {255,86,98},{255,154,69},{255,214,77},{89,218,149},
        {31,191,213},{74,128,251},{148,97,239},{237,94,169}
    };
    if (!visualOpen(w,h)) return 30;
    GLuint vs=test_shader(GL_VERTEX_SHADER,"#version 120\nattribute vec2 pos;void main(){gl_Position=vec4(pos,0.,1.);}");
    GLuint fs=test_shader(GL_FRAGMENT_SHADER,"#version 120\nuniform vec4 ink;void main(){gl_FragColor=ink;}");
    if (!vs || !fs) return 31;
    GLuint p=glCreateProgram(), tex=0, fb=0, vbo=0;
    glAttachShader(p,vs);
    glAttachShader(p,fs);
    glLinkProgram(p);
    GLint ok=0;
    glGetProgramiv(p,GL_LINK_STATUS,&ok);
    if (!ok) return 32;
    glUseProgram(p);
    GLint pos=glGetAttribLocation(p,"pos"), ink=glGetUniformLocation(p,"ink");
    if (pos<0 || ink<0) return 33;
    glGenTextures(1,&tex);
    glBindTexture(GL_TEXTURE_2D,tex);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);
    glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA8,w,h,0,GL_RGBA,GL_UNSIGNED_BYTE,NULL);
    glGenFramebuffers(1,&fb);
    glBindFramebuffer(GL_FRAMEBUFFER,fb);
    glFramebufferTexture2D(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_TEXTURE_2D,tex,0);
    if (glCheckFramebufferStatus(GL_FRAMEBUFFER)!=GL_FRAMEBUFFER_COMPLETE) return 34;
    glGenBuffers(1,&vbo);
    glBindBuffer(GL_ARRAY_BUFFER,vbo);
    glEnableVertexAttribArray(pos);
    glDisable(GL_DITHER);
    glViewport(0,0,w,h);
    glClearColor(12.f/255,19.f/255,40.f/255,1);
    unsigned n=0, changes=0;
    double start=now_s(), t;
    unsigned char last[4]={0};
    while ((t=now_s()-start)<50 && visualPump()) {
        GLfloat xy[count][3][2];
        for (int j=0;j<count;j++) {
            double a=t*.85+j*M_PI/4;
            for (int i=0;i<3;i++) {
                double angle=a+(i==1?.69:i==2?-.04:0.);
                double r=i==0?.13:i==1?.49:.79+.09*sin(t*2.7+j*M_PI/2);
                xy[j][i][0]=.75*r*cos(angle);
                xy[j][i][1]=r*sin(angle);
            }
        }
        glBufferData(GL_ARRAY_BUFFER,sizeof xy,xy,GL_STREAM_DRAW);
        glVertexAttribPointer(pos,2,GL_FLOAT,GL_FALSE,0,NULL);
        glClear(GL_COLOR_BUFFER_BIT);
        for (int j=0;j<count;j++) {
            const unsigned char *rgb=palette[j];
            glUniform4f(ink,rgb[0]/255.f,rgb[1]/255.f,rgb[2]/255.f,1);
            glDrawArrays(GL_TRIANGLES,3*j,3);
        }
        glFinish();
        glReadPixels(0,0,w,h,GL_RGBA,GL_UNSIGNED_BYTE,pixels);
        if (glGetError()!=GL_NO_ERROR) return 35;
        if (!visualPresent(&pixels[0][0][0])) return 36;
        if (memcmp(last,pixels[h/2][w*2/3],4)) ++changes;
        memcpy(last,pixels[h/2][w*2/3],4);
        if (++n==1) printf("first frame corner=%u,%u,%u\n",pixels[0][0][0],pixels[0][0][1],pixels[0][0][2]);
        usleep(16000);
    }
    printf("visual frames=%u changes=%u elapsed=%.2f\n",n,changes,t);
    glBindFramebuffer(GL_FRAMEBUFFER,0);
    glUseProgram(0);
    glDeleteBuffers(1,&vbo);
    glDeleteFramebuffers(1,&fb);
    glDeleteTextures(1,&tex);
    glDeleteProgram(p);
    glDeleteShader(vs);
    glDeleteShader(fs);
    return n>1 && changes>1 && glGetError()==GL_NO_ERROR ? 0 : 37;
}
