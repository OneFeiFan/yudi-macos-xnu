// SPDX-License-Identifier: MIT
#pragma once
static unsigned be(const uint8_t *p,unsigned n) {
    unsigned v=0;
    for(unsigned i=0;i<n;i++) v=(v<<8)|p[i];
    return v;
}
static int nal(uint8_t *out,unsigned *used,const uint8_t *data,unsigned n) {
    if(n<2 || n>AU_MAX-4 || *used>AU_MAX-4-n) return -1;
    memcpy(out+*used,"\0\0\0\1",4);
    memcpy(out+*used+4,data,n);
    *used+=4+n;
    return 0;
}
static unsigned extract(uint8_t *out,const uint8_t *file,unsigned bytes) {
    if(bytes<32 || memcmp(file+4,"ftypheic",8)) return 0;
    const uint8_t *conf=NULL,*image=NULL;
    unsigned n=0,m=0,used=0;
    for(unsigned j=4;j+4<=bytes;j++) {
        if(!memcmp(file+j,"grid",4)) return 0;
        int c=!memcmp(file+j,"hvcC",4);
        if(!c && memcmp(file+j,"mdat",4)) continue;
        unsigned len=be(file+j-4,4);
        if(len<9 || len>bytes-(j-4)) return 0;
        if(c) { if(conf) return 0; conf=file+j+4; n=len-8; }
        else { if(image) return 0; image=file+j+4; m=len-8; }
    }
    if(!conf || !image || n<23 || conf[0]!=1 || (conf[21]&3)!=3) return 0;
    unsigned i=23;
    for(unsigned a=0;a<conf[22];a++) {
        if(n-i<3) return 0;
        unsigned count=be(conf+i+1,2);
        i+=3;
        for(unsigned b=0;b<count;b++) {
            if(n-i<2) return 0;
            unsigned len=be(conf+i,2);
            i+=2;
            if(len>n-i || nal(out,&used,conf+i,len)) return 0;
            i+=len;
        }
    }
    if(i!=n) return 0;
    for(i=0;i<m;) {
        if(m-i<4) return 0;
        unsigned len=be(image+i,4);
        i+=4;
        if(len>m-i || nal(out,&used,image+i,len)) return 0;
        i+=len;
    }
    return used;
}
