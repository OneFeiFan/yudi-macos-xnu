// SPDX-License-Identifier: MIT
// Same desktop GL draw on the CGL client and the independent KGSL backend.
// Core GL or the glmark2 compatibility probe. One triangle, two distinct draws, interior and exterior samples.
#pragma once
#include "mesh.h"
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static GLuint test_shader(GLenum stage, const char *text) {
    GLuint shader = glCreateShader(stage);
    if (!shader) return 0;
    glShaderSource(shader, 1, &text, NULL);
    glCompileShader(shader);
    GLint ok = 0;
    glGetShaderiv(shader, GL_COMPILE_STATUS, &ok);
    if (!ok) {
        char buf[512] = {0};
        glGetShaderInfoLog(shader, sizeof buf, NULL, buf);
        fprintf(stderr, "shader: %s\n", buf);
        glDeleteShader(shader);
        return 0;
    }
    return shader;
}

// The caller chooses two RGB colors. The probe reads back two RGBA8
// texels per draw. It never sends a framebuffer or a guest pointer.
static int draw_pixels(const unsigned char colors[2][4], const struct fdgl_mesh *mesh, unsigned char samples[2][2][4]) {
    static const char vs[] = "#version 150\n"
        "void main(){vec2 p[3]=vec2[3](vec2(-.9,-.9),vec2(.9,-.9),vec2(0,.9));"
        " gl_Position=vec4(p[gl_VertexID],0,1);}";
    static const char fs[] = "#version 150\n"
        "out vec4 color; uniform vec4 ink; void main(){color=ink;}";
    const uint8_t bg[4] = {0,0,255,255};
    int result = 1;
    GLuint program = 0, vao = 0, vbo = 0, tex = 0, fbo = 0;
    GLuint vert = test_shader(GL_VERTEX_SHADER, mesh ? mesh->vertex : vs);
    GLuint frag = test_shader(GL_FRAGMENT_SHADER, mesh ? mesh->fragment : fs);
    if (!vert || !frag) goto done;
    program = glCreateProgram();
    glAttachShader(program, vert);
    glAttachShader(program, frag);
    glLinkProgram(program);
    GLint ok = 0;
    glGetProgramiv(program, GL_LINK_STATUS, &ok);
    if (!ok) goto done;
    glUseProgram(program);
    GLint loc = glGetUniformLocation(program, "ink");
    if (loc < 0) goto done;
#ifndef FDGL_LEGACY
    glGenVertexArrays(1,&vao);
    glBindVertexArray(vao);
#else
    (void)vao;
#endif
    if (mesh) {
        GLint pos=glGetAttribLocation(program,"pos");
        if (pos<0) goto done;
        glGenBuffers(1,&vbo);
        glBindBuffer(GL_ARRAY_BUFFER,vbo);
        glBufferData(GL_ARRAY_BUFFER,sizeof mesh->xy,mesh->xy,GL_STATIC_DRAW);
        glVertexAttribPointer((GLuint)pos,2,GL_FLOAT,GL_FALSE,0,NULL);
        glEnableVertexAttribArray((GLuint)pos);
    }
    glGenTextures(1,&tex);
    glBindTexture(GL_TEXTURE_2D,tex);
    glTexParameteri(GL_TEXTURE_2D,GL_TEXTURE_MIN_FILTER,GL_NEAREST);
    glTexImage2D(GL_TEXTURE_2D,0,GL_RGBA8,64,64,0,GL_RGBA,GL_UNSIGNED_BYTE,NULL);
    glGenFramebuffers(1,&fbo);
    glBindFramebuffer(GL_FRAMEBUFFER,fbo);
    glFramebufferTexture2D(GL_FRAMEBUFFER,GL_COLOR_ATTACHMENT0,GL_TEXTURE_2D,tex,0);
    if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE) goto done;
    glDisable(GL_DITHER);
    glViewport(0,0,64,64);
    glClearColor(0,0,1,1);
    for (unsigned j=0; j<2; ++j) {
        uint8_t *inside=samples[j][0], *outside=samples[j][1];
        const uint8_t *c=colors[j];
        glClear(GL_COLOR_BUFFER_BIT);
        glUniform4f(loc,c[0]/255.f,c[1]/255.f,c[2]/255.f,1);
        glDrawArrays(GL_TRIANGLES,mesh ? 3*j : 0,3);
        glFinish();
        glReadPixels(mesh ? 16 : 32,32,1,1,GL_RGBA,GL_UNSIGNED_BYTE,inside);
        glReadPixels(mesh ? 48 : 1,mesh ? 32 : 62,1,1,GL_RGBA,GL_UNSIGNED_BYTE,outside);
        GLenum err=glGetError();
        printf("draw=%u inside=%02x%02x%02x%02x outside=%02x%02x%02x%02x error=%#x\n",j,
               inside[0],inside[1],inside[2],inside[3],outside[0],outside[1],outside[2],outside[3],err);
        if (err || (!mesh && (memcmp(c,inside,4) || memcmp(bg,outside,4)))) goto done;
    }
    result=0;
done:
    glBindFramebuffer(GL_FRAMEBUFFER,0);
#ifndef FDGL_LEGACY
    glBindVertexArray(0);
#endif
    glUseProgram(0);
#ifndef FDGL_LEGACY
    glDeleteVertexArrays(1,&vao);
#endif
    if (vbo) glDeleteBuffers(1,&vbo);
    glDeleteFramebuffers(1,&fbo);
    glDeleteTextures(1,&tex);
    if (program) glDeleteProgram(program);
    if (vert) glDeleteShader(vert);
    if (frag) glDeleteShader(frag);
    return result || glGetError()!=GL_NO_ERROR;
}

#ifndef XR_FDGL_PROBE
static int check_pixels(void) {
    const unsigned char ink[2][4] = {{239, 43, 91, 255}, {17, 202, 71, 255}};
    unsigned char samples[2][2][4] = {0};
#ifdef FDGL_LEGACY
    struct fdgl_mesh mesh={
        .xy={{-.9f,-.9f},{.9f,-.9f},{0,.9f},{-.9f,-.9f},{.9f,-.9f},{0,.9f}},
        .vertex="#version 120\nattribute vec2 pos;void main(){gl_Position=vec4(pos,0.,1.);}",
        .fragment="#version 120\nuniform vec4 ink;void main(){gl_FragColor=ink;}"
    };
    // x=16 is the boundary of a centered triangle. Move the centroid left.
    for (int j=0;j<6;j++) mesh.xy[j][0]=mesh.xy[j][0]*.46f-.5f;
    if (draw_pixels(ink, &mesh, samples)) return 1;
    const uint8_t bg[4]={0,0,255,255};
    for (int j=0;j<2;j++)
        if (memcmp(samples[j][0],ink[j],4) || memcmp(samples[j][1],bg,4)) return 1;
    return 0;
#else
    return draw_pixels(ink, NULL, samples);
#endif
}
#endif
