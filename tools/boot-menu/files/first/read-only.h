// SPDX-License-Identifier: MIT
// Added only to the paired first-use controller after the regular approval,
// deadline, local credentials and interface checks. No extra endpoint.
#pragma once
#include "archive.h"

static bool first_only;
static bool first_request(const char *token) {
    char line[512];
    size_t n=0;
    do {
        if (n+1>=sizeof(line) || get_bytes(line+n,1)!=1 || !line[n]) return false;
        n++;
    } while (n<4 || memcmp(line+n-4,"\r\n\r\n",4));
    line[n]=0;
    static const char get[]="GET /get HTTP/1.1\r\n";
    if (strncmp(line,get,sizeof(get)-1)) return false;
    unsigned seen=0;
    const char *received=NULL;
    char *p=line+sizeof(get)-1;
    while (*p) {
        char *end=strstr(p,"\r\n");
        if (!end) return false;
        if (end==p) break;
        *end=0;
        for (char *s=p;*s;s++) if (*s<32 || (unsigned char)*s>=127) return false;
        unsigned field;
        if (!strcmp(p,"Host: 192.168.77.4:8080")) field=1;
        else if (!strncmp(p,"Authorization: Basic ",21) && strlen(p+21)==28) {
            field=2;
            received=p+21;
        } else if (!strncmp(p,"User-Agent: curl/",17)) field=4;
        else if (!strcmp(p,"Accept: */*")) field=8;
        else if (!strcmp(p,"Connection: close")) field=16;
        else return false;
        if (seen&field) return false;
        seen|=field;
        p=end+2;
    }
    if ((seen&3)!=3 || !received) return false;
    unsigned char input[21]="yudi:", encoded[29];
    memcpy(input+5,token,16);
    bool ok=EVP_EncodeBlock(encoded,input,sizeof(input))==28 &&
            CRYPTO_memcmp(encoded,received,28)==0;
    OPENSSL_cleanse(input,sizeof(input));
    OPENSSL_cleanse(encoded,sizeof(encoded));
    OPENSSL_cleanse(line,sizeof(line));
    if (!ok) return false;
    // Never parse a pipelined request or accept a request body.
    char extra;
    ssize_t r=recv(peer,&extra,1,MSG_DONTWAIT|MSG_PEEK);
    return r==0 || (r<0 && (errno==EAGAIN || errno==EWOULDBLOCK));
}

static bool first_download(int file,const char *token,const char *sha,off_t size) {
    if (size!=FIRST_SIZE || strcmp(sha,FIRST_SHA) || !first_request(token)) return false;
    // Freeze just the public package, reverify those same bytes and send that
    // buffer. Replacing a file after the initial digest cannot change the reply.
    unsigned char *zip=malloc(FIRST_SIZE);
    if (!zip) return false;
    unsigned char digest[EVP_MAX_MD_SIZE];
    char actual[65];
    unsigned int length=0;
    bool ok=wait_io(-1,0) && pread(file,zip,FIRST_SIZE,0)==FIRST_SIZE &&
            EVP_Digest(zip,FIRST_SIZE,digest,&length,EVP_sha256(),NULL) && length==32;
    if (ok) {
        hex(actual,digest,32);
        ok=!strcmp(actual,FIRST_SHA);
    }
    static const char response[]="HTTP/1.1 200 OK\r\n"
        "Content-Length: " FIRST_LENGTH "\r\n"
        "Content-Type: application/zip\r\n"
        "Content-Disposition: attachment; filename=\"Yudi-Exchange.zip\"\r\n"
        "X-Yudi-SHA256: " FIRST_SHA "\r\n"
        "Cache-Control: no-store\r\nX-Content-Type-Options: nosniff\r\n"
        "Connection: close\r\n\r\n";
    char extra;
    // curl consumes Content-Length and closes first. Preserve FILE-9's
    // two FINs and final ACK instead of treating a write as delivery.
    ok=ok && send_all(response,sizeof(response)-1) && send_all(zip,FIRST_SIZE) &&
       get_bytes(&extra,1)==0;
    free(zip);
    return ok;
}
