// SPDX-License-Identifier: MIT
// REC input and display sampler for the centered 1280x800 Settings window.
#define _GNU_SOURCE
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <stdint.h>
#include <time.h>
#include <fcntl.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <unistd.h>
#include <errno.h>
static int sock,inp,output;
static char dir[110]="/tmp/yudi-recovery-live/read-XXXXXX";
static struct sockaddr_un addr={.sun_family=AF_UNIX,.sun_path="/tmp/yudi-recovery-live/display.sock"};
static int df;
static long long stamp(void){struct timespec ts; clock_gettime(CLOCK_BOOTTIME,&ts);return (long long)ts.tv_sec*1000000000+ts.tv_nsec;}
static void clean(void) {if(df>=0){unlinkat(df,"pixels",0);unlinkat(df,"done",0);close(df);rmdir(dir);}}
static void click(int x, int y){
 struct E{uint16_t t,c;uint32_t v;} e[]={{3,0,(32767*x+640)/1280},{3,1,(32767*y+400)/800},{0,0,0},{1,272,1},{0,0,0},{1,272,0},{0,0,0}};
 if(write(inp,e,sizeof e)!=sizeof e) exit(10);
}
static unsigned last;
static int selected=-1;
static uint8_t gray[174*154];
static int idx;
static int seen;
static long long snap(void) {
 char req[9];sprintf(req,"RD%.6s",dir+strlen(dir)-6);
 long long a=stamp();
 if(sendto(sock,req,8,0,(struct sockaddr*)&addr,sizeof addr)!=8)exit(2);
 int fd;
 for(;;){fd=openat(df,"done",O_RDONLY|O_NOFOLLOW);if(fd>=0)break;if(stamp()-a>1000000000LL){fprintf(stderr,"sample timeout\n");exit(3);}usleep(900);}
 long long b=stamp();
 char meta[256]={0};int n=read(fd,meta,255);close(fd);unsigned serial=0;
 if(n<1||!strstr(meta,"serial=")||sscanf(strstr(meta,"serial="),"serial=%u",&serial)!=1)exit(4);
 int pic=-1;
 if(serial!=last){
  fd=openat(df,"pixels",O_RDONLY|O_NOFOLLOW);struct stat st;
  if(fd<0||fstat(fd,&st)||st.st_size!=4096000)exit(5);
  uint8_t* p=mmap(0,st.st_size,PROT_READ,MAP_SHARED,fd,0);if(p==MAP_FAILED)exit(6);
  int sel=-1;
  for(int row=0;row<=5;row++){
   int count=0;
   for(int dy=-7;dy<=7;dy+=2)for(int x=428;x<=454;x+=3){
    uint8_t* c=p+4*((411+row*32+dy)*1280+x);
    if(c[0]>160&&c[0]>c[2]+65&&c[0]>c[1]+32)count++;
   }
   if(count>48)sel=row;
  }
  selected=sel;
  int j=0;
  for(int y=72;y<688;y+=4)for(int x=292;x<988;x+=4){
   unsigned v=0;for(int dy=0;dy<4;dy++){uint8_t* c=p+4*((y+dy)*1280+x);for(int dx=0;dx<4;dx++,c+=4)v+=c[0]+c[1]*2+c[2];}
   gray[j++]=v>>6;
  }
  munmap(p,st.st_size);close(fd);
  if(write(output,gray,sizeof gray)!=sizeof gray)exit(7);
  last=serial;pic=idx++;
 }
 unlinkat(df,"pixels",0);unlinkat(df,"done",0);
 printf("F %lld %lld %u %d %d\n",a,b,serial,pic,selected);seen++;
 return b;
}
int main(int argc,char**argv){
 if(argc!=6 || strcmp(argv[3],"0") ||
    (strcmp(argv[5],"2") && strcmp(argv[5],"4"))) return 31;
 char *end=NULL;
 long period=strtol(argv[4],&end,10);
 if(*end || period<16 || period>250) return 31;
 char actual[4096]={0};
 int check=open("/sys/module/xnu/parameters/input_in",O_RDONLY);
 if(check<0)return 31;
 ssize_t len=read(check,actual,sizeof(actual)-1);
 close(check);
 if(len<=0 || len==(ssize_t)sizeof(actual)-1)return 31;
 actual[strcspn(actual,"\n")]=0;
 if(!actual[0] || strcmp(actual,argv[1]))return 31;
 umask(077);int out=open(argv[2],O_WRONLY|O_CREAT|O_EXCL,0600);
 if(out<0)return 32;
 output=out;
 inp=open(argv[1],O_WRONLY|O_APPEND|O_NOFOLLOW);
 if(inp<0||!mkdtemp(dir))return 33;
 df=open(dir,O_DIRECTORY|O_RDONLY|O_NOFOLLOW);
 if(df<0){rmdir(dir);return 34;}
 atexit(clean);
 sock=socket(AF_UNIX,SOCK_DGRAM|SOCK_NONBLOCK,0);
 setlinebuf(stdout);
 int prev=0;
 for(int i=0;i<4;i++){snap();usleep(67000);}
 for(char*s=argv[5];*s;s++){
  int dest=*s-'0';
  if(selected!=prev||dest>5||dest<0){fprintf(stderr,"unexpected selection %d expected %d\n",selected,prev);return 50;}
  long long t=stamp();click(383,411+dest*32);
  printf("C %lld %d\n",t,dest);
  int ok=0;
  for(int j=1;j*period<=4100;j++){
   long long left=t+j*period*1000000LL-stamp();
   if(left>0)usleep(left/1000);
   long long b=snap();
   if(selected==dest)ok=1;
   if(b-t>1500000000LL&&!ok){fprintf(stderr,"selection incomplete\n");return 52;}
  }
  if(!ok)return 52;
 }
 return 0;
}
