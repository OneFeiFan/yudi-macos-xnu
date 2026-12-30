// SPDX-License-Identifier: MIT
// One private hand-off to the local approval UI. Keep the fixed CTRL path,
// scan transaction, time budget, raw IE parser and bound from the host reader.
// Link with --gc-sections so its unused network selection helper is discarded.
#include "../../scan.c"
#include <sys/stat.h>

enum { LINE=12+1+64+1, MAX_AGE=10 };
struct evidence {
    uint32_t id, update, age;
    uint8_t addr[6];
    int open;
};

static int readable(struct yw_scan *s)
{
    struct pollfd p={s->fd,POLLIN,0};
    for (;;) {
        int64_t left=s->until_ms-now_ms();
        if (left<=0 || left>18000) return -1;
        int n=poll(&p,1,(int)left);
        if (n<0 && errno==EINTR) continue;
        return n==1 && p.revents==POLLIN ? 0 : -1;
    }
}

// During the metadata reads a second scan invalidates the snapshot.
static int response(struct yw_scan *s,char *buf,size_t size)
{
    for (;;) {
        if (readable(s)) return -1;
        ssize_t n=recv(s->fd,buf,size-1,MSG_TRUNC);
        if (n<0 && (errno==EINTR || errno==EAGAIN)) continue;
        if (n<0 || (size_t)n>=size || memchr(buf,0,(size_t)n)) return -1;
        buf[n]=0;
        if (buf[0]!='<') return 0;
        if (!strchr(buf,'>') || strstr(buf,"CTRL-EVENT-SCAN-") ||
            strstr(buf,"CTRL-EVENT-TERMINATING")) return -1;
    }
}

static int number(const char *v,uint32_t *out)
{
    if (!*v || v[strspn(v,"0123456789")]) return -1;
    errno=0;
    unsigned long n=strtoul(v,NULL,10);
    if (errno || n>UINT32_MAX) return -1;
    *out=(uint32_t)n;
    return 0;
}

static int parse_row(char *text,struct evidence *e,int details)
{
    unsigned used=0;
    *e=(struct evidence){0};
    while (text && *text) {
        char *key=strsep(&text,"\n"), *value=strchr(key,'=');
        if (!value) return -1;
        *value++=0;
        unsigned mask;
        if (!strcmp(key,"id")) {
            mask=1;
            if (number(value,&e->id) || e->id>=INT_MAX) return -1;
        } else if (!strcmp(key,"update_idx")) {
            mask=2;
            if (number(value,&e->update)) return -1;
        } else if (!strcmp(key,"age")) {
            mask=4;
            if (number(value,&e->age)) return -1;
        } else if (!strcmp(key,"flags")) {
            mask=8;
            e->open=!strcmp(value,"[ESS]");
        } else if (!strcmp(key,"bssid")) {
            mask=16;
            if (octets(value,e->addr,6,1)) return -1;
        } else return -1;
        if (used&mask) return -1;
        used|=mask;
    }
    return used==(details?31u:3u) ? 0 : -1;
}

// The WPA 2.10 BSS list includes cached entries from earlier scans. Read
// its generation before SCAN, then require the newest generation, fresh age
// and the same exact [ESS] classification enforced by link.sh after SCAN.
static int metadata(struct yw_scan *s,struct evidence *rows,uint32_t *latest)
{
    uint32_t next=0;
    unsigned count=0;
    *latest=0;
    for (;;) {
        char cmd[60],buf[8193];
        snprintf(cmd,sizeof cmd,"BSS RANGE=%u- MASK=%s",next,rows?"420a03":"420001");
        if (request(s,cmd,YW_PAGE) || response(s,buf,sizeof buf)) return -1;
        if (!*buf) return count ? -1 : 0;
        char *p=buf;
        while (*p) {
            char *more=strstr(p,"\n====\n"), *end=strstr(p,"\n####\n");
            int last=end && (!more || end<more);
            if (!last) end=more;
            if (!end || (last && end[6]) || count>=YW_SCAN_MAX) return -1;
            *end=0;
            struct evidence row;
            if (parse_row(p,&row,rows!=NULL) || row.id<next) return -1;
            if (row.update>*latest) *latest=row.update;
            next=row.id+1;
            if (rows) rows[count]=row;
            ++count;
            if (last) return (int)count;
            p=end+6;
        }
    }
}

static int approved(const struct yw_bss *b,const struct evidence *rows,int n,uint32_t fresh)
{
    if (!yw_valid(b) || !b->name_len || !b->beacon || b->dbm>=0 || b->update!=fresh ||
        (b->capabilities&0x13)!=1 || (b->addr[0]&1) ||
        !memcmp(b->addr,(uint8_t[6]){0},6) || !memcmp(b->name,(uint8_t[32]){0},b->name_len))
        return 0;
    const struct evidence *hit=NULL;
    for (int i=0;i<n;++i) if (!memcmp(b->addr,rows[i].addr,6)) {
        if (hit) return 0; // ambiguous BSSID, including a protected or hidden twin
        hit=rows+i;
    }
    if (!hit || hit->id!=b->id || hit->update!=fresh || hit->age>MAX_AGE || !hit->open)
        return 0;
    // Reject inconsistent security advertisements even if flags look open.
    for (unsigned i=0;i<b->ie_len;) {
        if (i+2>b->ie_len) return 0;
        unsigned tag=b->ie[i++], len=b->ie[i++];
        if (i+len>b->ie_len || tag==48 || tag==68 || tag==244) return 0;
        if (tag==221 && (len<3 || (len>=4 &&
            (!memcmp(b->ie+i,"\x00\x50\xf2\x01",4) || !memcmp(b->ie+i,"\x00\x50\xf2\x04",4) ||
             !memcmp(b->ie+i,"\x50\x6f\x9a\x1c",4)))))
            return 0;
        i+=len;
    }
    return 1;
}

static int strongest(const void *a,const void *b)
{
    const struct yw_bss *x=*(const struct yw_bss *const *)a,*y=*(const struct yw_bss *const *)b;
    return x->dbm==y->dbm ? memcmp(x->addr,y->addr,6) : y->dbm-x->dbm;
}

static int offers(struct yw_scan *s,char output[YW_SCAN_MAX*LINE])
{
    char ack[256];
    uint32_t baseline,fresh;
    if (response(s,ack,sizeof ack) || strcmp(ack,"OK\n") ||
        metadata(s,NULL,&baseline)<0 || request(s,"SCAN",YW_START)) return -1;
    int rc=0;
    while (!rc) {
        if (readable(s)) return -1;
        rc=yw_scan_step(s);
    }
    if (rc!=1) return -1;
    struct evidence rows[YW_SCAN_MAX];
    int n=metadata(s,rows,&fresh);
    if (n<0 || (unsigned)n!=s->count+s->skipped || now_ms()>=s->until_ms) return -1;
    if (!fresh || fresh<=baseline) return 0;
    const struct yw_bss *chosen[YW_SCAN_MAX];
    unsigned count=0;
    for (unsigned i=0;i<s->count;++i)
        if (approved(&s->records[i],rows,n,fresh)) chosen[count++]=s->records+i;
    qsort(chosen,count,sizeof(chosen[0]),strongest);
    static const char hexchars[]="0123456789abcdef";
    char *out=output;
    for (unsigned i=0;i<count;++i) {
        const struct yw_bss *b=chosen[i];
        for (unsigned j=0;j<6u+b->name_len;++j) {
            if (j==6) *out++=' ';
            uint8_t byte=j<6?b->addr[j]:b->name[j-6];
            *out++=hexchars[byte>>4];
            *out++=hexchars[byte&15];
        }
        *out++='\n';
    }
    return (int)(out-output);
}

int main(int argc,char **argv)
{
    (void)argv;
    struct stat st;
    if (argc!=1 || geteuid()!=0 || fstat(STDOUT_FILENO,&st) || !S_ISFIFO(st.st_mode) ||
        lstat("/tmp/yudi-wifi",&st) || !S_ISDIR(st.st_mode) || st.st_uid || st.st_gid ||
        (st.st_mode&07777)!=0700 || lstat("/tmp/yudi-wifi/ctrl",&st) ||
        !S_ISDIR(st.st_mode) || st.st_uid || lstat("/tmp/yudi-wifi/ctrl/wlan0",&st) ||
        !S_ISSOCK(st.st_mode) || st.st_uid) return 2;
    static struct yw_bss snapshot[YW_SCAN_MAX];
    struct yw_scan s;
    if (yw_scan_open(&s,snapshot)) return 3;
    char out[YW_SCAN_MAX*LINE];
    int n=offers(&s,out);
    yw_scan_close(&s);
    if (n<0) return 4;
    for (int pos=0;pos<n;) {
        ssize_t sent=write(STDOUT_FILENO,out+pos,n-pos);
        if (sent<0 && errno==EINTR) continue;
        if (sent<=0) return 5;
        pos+=(int)sent;
    }
    return 0;
}
