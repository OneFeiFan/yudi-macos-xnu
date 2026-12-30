// SPDX-License-Identifier: MIT
// Stands in for YudiStationProbe: the driver's own request parser and client
// against the kernel channel. WCL requests use the layout of 26B123.
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <fcntl.h>
#include <unistd.h>
#include <time.h>
#include "wcl-scan.h"
#include "scan-client.h"
#include "leave-slot.h"
static int dev;
static long call832(void *b,size_t n){return write(dev,b,n);}
unsigned yudi_wifi_query(struct yw_query *q,unsigned op,unsigned i)
{
    q->operation=op;q->index=i;q->status=YW_ERROR;q->count=0;
    return call832(q,sizeof *q)==sizeof *q ? q->status : YW_ERROR;
}
unsigned yudi_wifi_station(struct yw_station *s,struct yw_radio *r)
{
    struct yw_station_query q={{YW_STATION_ABI,YW_ERROR,{0}},{{0}}};
    if (call832(&q,sizeof q)!=sizeof q) return YW_ERROR;
    *s=q.station;*r=q.radio.value;
    return q.radio.status;
}
static double now(void){struct timespec t;clock_gettime(CLOCK_BOOTTIME,&t);return t.tv_sec+t.tv_nsec/1e9;}
static void put32(unsigned char *p,unsigned v){memcpy(p,&v,4);}
static struct yw_client c; static struct yw_bss rows[YW_SCAN_MAX]; static unsigned n; static struct yw_depart gone;
static int scan(void)
{
    double end=now()+20; unsigned r;
    n=0;
    while ((r=yudi_wifi_begin(&c))==YW_BUSY && now()<end) usleep(20000);
    if (r!=YW_PENDING) return -1;
    for (;;) {
        r=yudi_wifi_next(&c);
        if (r==YW_PENDING||r==YW_BUSY) { if (now()>end) break; usleep(40000); continue; }
        if (r!=YW_READY || !c.total) break;
        rows[n++]=c.request.record;
        if (c.next==c.total) break;
    }
    while (yudi_wifi_stop(&c)==YW_BUSY) usleep(5000);
    return r==YW_READY ? (int)n : -1;
}
// lower=1. Candidate count, BSSID and key where fillAssocCandidatesList puts them.
static void request(unsigned char *w,const char *ssid,const unsigned char *bssid,unsigned upper,unsigned cipher,const unsigned char *key,unsigned len)
{
    memset(w,0,YW_ASSOC_PREFIX);
    put32(w+4,0x78); put32(w+0x10,1); put32(w+0x14,upper); put32(w+0x1c,strlen(ssid)); memcpy(w+0x20,ssid,strlen(ssid));
    put32(w+0x44,len); put32(w+0x48,cipher); memcpy(w+0x50,key,len);
    if (len) { w[0xd4]=22; w[0xd6]=48; w[0xd7]=20; }
    put32(w+0x214,1); memcpy(w+0x218+4,bssid,6);
}
int main(void)
{
    char line[512]; dev=open("/dev/xnu-guest",O_WRONLY); if (dev<0) return perror("guest"),1;
    setvbuf(stdout,0,_IOLBF,0);
    while (fgets(line,sizeof line,stdin)) {
        char *a[6]={0},*t=line; line[strcspn(line,"\n")]=0;
        for (int i=0;i<6;i++) a[i]=strsep(&t,"\t");
        if (!strcmp(a[0],"scan")) {
            int k=scan(); printf("rows %d",k);
            for (int i=0;i<k;i++) printf("\t%.*s",rows[i].name_len,rows[i].name);
            puts("");
        } else if (!strcmp(a[0],"survey")) { // what the station posts to macOS for each network
            int k=scan(); struct yw_filter every; unsigned char q[YW_SCAN_BYTES]={0}; static struct yw_message m;
            q[64]=1; printf("survey %d",yw_scan_filter(q,sizeof q,&every) ? -9 : k);
            for (int i=0;i<k;i++) {
                int dbm; if (!yw_beacon(&every,&rows[i],&m)) continue;
                memcpy(&dbm,m.data+48,4);
                printf("\t%02x:%02x:%02x:%02x:%02x:%02x %u %d",m.data[41],m.data[42],m.data[43],m.data[44],m.data[45],m.data[46],m.data[39],dbm);
            }
            puts("");
        } else if (!strcmp(a[0],"radio")) {
            struct yw_station s; struct yw_radio r={0}; unsigned k;
            for (int i=0;i<50 && (k=yudi_wifi_station(&s,&r))==YW_BUSY;i++) usleep(100);
            printf("radio %u flags=%u\n",k,r.flags);
        } else if (!strcmp(a[0],"join")) { // ssid upper cipher key [fake]
            unsigned char w[YW_ASSOC_PREFIX],key[64]={0}; unsigned len=0,cipher=atoi(a[3]);
            const struct yw_bss *b=NULL; struct yw_target target; struct yw_credential secret; double t0=now();
            for (unsigned i=0;i<n;i++) if (rows[i].name_len==strlen(a[1]) && !memcmp(rows[i].name,a[1],rows[i].name_len)) b=&rows[i];
            if (!b) { puts("join norow"); continue; }
            if (cipher==6) for (len=0;len<32;len++) sscanf(a[4]+2*len,"%2hhx",key+len);
            else if (cipher) { len=strlen(a[4]); memcpy(key,a[4],len>64?64:len); }
            request(w,a[1],b->addr,strtoul(a[2],0,0),cipher,key,len);
            int rc=yw_join_request(w,sizeof w,&target,&secret);
            if (rc) { printf("join parse=%d\n",rc); continue; }
            unsigned r=yudi_wifi_join(&c,&target,&secret);
            for (unsigned i=0;i<sizeof c.request.record.ie;i++) if (c.request.record.ie[i]) { puts("join LEAK"); exit(3); }
            if (r!=YW_PENDING) { printf("join refused=%u\n",r); continue; }
            struct yw_key key832=c.request.key;
            while ((r=yudi_wifi_next(&c))==YW_PENDING || r==YW_BUSY) { if (now()-t0>16) break; usleep(40000); }
            while (yudi_wifi_stop(&c)==YW_BUSY) usleep(5000);
            struct yw_station s={0}; struct yw_radio air={0};
            for (int i=0;i<50 && yudi_wifi_station(&s,&air)==YW_BUSY;i++) usleep(100);
            if (r==YW_READY) gone=(struct yw_depart){key832,s,YW_DEPART_ABI,YW_PENDING};
            printf("join status=%u flags=%u seconds=%.1f\n",r,air.flags,now()-t0);
        } else if (!strcmp(a[0],"leave")) {
            double end=now()+8; struct yw_depart q;
            do { q=gone; q.status=YW_ERROR; call832(&q,sizeof q); if (q.status!=YW_PENDING && q.status!=YW_BUSY) break; usleep(100000);} while (now()<end);
            printf("leave status=%u\n",q.status);
        } else puts("?");
    }
}
