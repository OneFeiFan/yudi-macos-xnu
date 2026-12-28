// SPDX-License-Identifier: MIT
// One REC selection. Never authorise a connection on its own. No borrowed
// station/SSID pointers survive a callback and no names enter diagnostic logs.
#include <sys/file.h>
#ifndef YW_PERMIT_REPLAY
#define YW_PERMIT_DIR "/tmp/yudi-wifi"
#define YW_PERMIT_BOOT "/proc/sys/kernel/random/boot_id"
#define YW_PERMIT_IFINDEX "/sys/class/net/wlan0/ifindex"
#define YW_PERMIT_UID 0
#define YW_PERMIT_GID 0
#endif
static struct {
    uint64_t boot, issued, expires, scan, seen;
    unsigned index, update;
    struct yw_station station;
    struct yw_target ap;
    int pending, profile, id, retire, admitted;
} yw_once;

static int yw_line(int fd,char *buf,size_t cap)
{
    ssize_t n=read(fd,buf,cap);
    char extra;
    if (n<2 || n>=(ssize_t)cap || buf[n-1]!='\n' ||
        read(fd,&extra,1)!=0 || memchr(buf,0,n) || memchr(buf,'\n',n-1)) return 0;
    buf[n-1]=0;
    return 1;
}

static int yw_system_line(const char *path,char *buf,size_t cap)
{
    int fd=open(path,O_RDONLY|O_CLOEXEC|O_NOFOLLOW);
    if (fd<0) return 0;
    int ok=yw_line(fd,buf,cap);
    close(fd);
    return ok;
}

static int yw_author_fd=-1;
static void yw_author_close(void)
{
    if (yw_author_fd>=0) close(yw_author_fd);
    yw_author_fd=-1;
}
static int yw_author_live(void)
{
    return yw_author_fd>=0 && flock(yw_author_fd,LOCK_EX|LOCK_NB)==-1 && errno==EWOULDBLOCK;
}

static int yw_take(char *buf,size_t cap)
{
    struct stat st;
    int dir=open(YW_PERMIT_DIR,O_RDONLY|O_DIRECTORY|O_NOFOLLOW|O_CLOEXEC);
    if (dir<0) return 0;
    int ok=0;
    if (!fstat(dir,&st) && st.st_uid==YW_PERMIT_UID && st.st_gid==YW_PERMIT_GID &&
        (st.st_mode&07777)==0700 &&
        !renameat(dir,"allow-once",dir,".allow-reading")) {
        int fd=openat(dir,".allow-reading",O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
        ok=fd>=0 && !fstat(fd,&st) && S_ISREG(st.st_mode) &&
            st.st_uid==YW_PERMIT_UID && st.st_gid==YW_PERMIT_GID &&
            (st.st_mode&07777)==0600 && st.st_nlink==1 && st.st_size>0 &&
            st.st_size<(off_t)cap && yw_line(fd,buf,cap);
        if (unlinkat(dir,".allow-reading",0)) ok=0;
        if (ok) {
            yw_author_fd=fd;
            ok=yw_author_live();
        } else if (fd>=0) close(fd);
    }
    close(dir);
    return ok;
}

static int yw_decimal(const char *s,uint64_t *value)
{
    if (!*s || strlen(s)>10 || (*s=='0' && s[1])) return 0;
    *value=0;
    for (;*s;s++) {
        if (*s<'0' || *s>'9') return 0;
        *value=*value*10+(*s-'0');
    }
    return 1;
}

static int yw_lower(const char *s,size_t n,uint8_t *out)
{
    return strlen(s)==2*n && strspn(s,"0123456789abcdef")==2*n &&
           !octets(s,out,n,0);
}

static int yw_ifindex(unsigned idx)
{
    char buf[24];
    uint64_t n;
    return yw_system_line(YW_PERMIT_IFINDEX,buf,sizeof buf) && yw_decimal(buf,&n) && n==idx;
}

static int yw_take_selection(const struct yw_station *station)
{
    char line[192],uuid[40],*tail=line,*v[8];
    uint64_t issued,expiry,index,now=yw_seconds();
    struct yw_target ap={0};
    uint8_t mac[6];
    if (!yw_take(line,sizeof line)) return 0;
    for (unsigned i=0;i<8;i++) if (!(v[i]=strsep(&tail," ")) || !*v[i]) return 0;
    if (tail || strcmp(v[0],"YWA1") || strlen(v[1])!=36 ||
        !yw_system_line(YW_PERMIT_BOOT,uuid,sizeof uuid) || strcmp(uuid,v[1]) ||
        !yw_decimal(v[2],&issued) || !yw_decimal(v[3],&expiry) || !now ||
        issued>now || expiry<=now || expiry-issued>300 ||
        !yw_decimal(v[4],&index) || !index || index>INT_MAX || !yw_ifindex((unsigned)index) ||
        !yw_lower(v[5],6,mac) || memcmp(mac,station->addr,6) ||
        !yw_lower(v[6],6,ap.addr) || !memcmp(mac,ap.addr,6) || strlen(v[7])>64) return 0;
    ap.len=strlen(v[7])/2;
    if (!yw_lower(v[7],ap.len,ap.name) || !yw_target_ok(&ap)) return 0;
    yw_once.ap=ap;
    yw_once.station=*station;
    yw_once.index=index;
    yw_once.issued=issued;
    yw_once.expires=expiry;
    return 1;
}

static struct wpa_ssid *yw_dedicated(struct wpa_supplicant *sta)
{
    if (!yw_once.profile || !sta || !sta->conf) return NULL;
    struct wpa_ssid *p=wpa_config_get_network(sta->conf,yw_once.id);
    return p && p->temporary && yw_profile(p,&yw_once.ap) ? p : NULL;
}

static void yw_lose_selection(struct wpa_supplicant *sta)
{
    yw_author_close();
    yw_once.pending=0;
    yw_once.scan=0;
    if (!yw_once.profile) return;
    yw_once.retire=1;
    // A radio event may be reentrant. Prevent a reconnect immediately and
    // free the object only on the next outer eloop turn.
    struct wpa_ssid *p=yw_dedicated(sta);
    if (p && sta->current_ssid!=p) p->disabled=1;
}

static void yw_reap_selection(struct wpa_supplicant *sta)
{
    if (!yw_once.profile || !yw_once.retire || !sta || !sta->conf) return;
    struct wpa_ssid *p=yw_dedicated(sta);
    if (p) {
        if (!p->disabled) wpa_supplicant_disable_network(sta,p);
        if (yw_dedicated(sta) && wpa_supplicant_remove_network(sta,yw_once.id)<0) return;
    }
    yw_once.profile=yw_once.admitted=yw_once.retire=0;
}

static void yw_permit_radio(struct wpa_supplicant *sta)
{
    if (!yw_station_valid(&reported) || !sta || sta->interface_removed) {
        yw_lose_selection(sta);
        return;
    }
    if (yw_once.boot!=reported.generation.boot) {
        yw_lose_selection(sta);
        if (yw_once.profile) return;
        yw_once.boot=reported.generation.boot;
        yw_once.pending=yw_take_selection(&reported);
        if (!yw_once.pending) yw_author_close();
        return;
    }
    if ((yw_once.pending && !yw_author_live()) || !yw_same_station(&reported,&yw_once.station) ||
        (yw_once.admitted && !yw_current_owner(sta))) yw_lose_selection(sta);
}

static int yw_open_record(const struct yw_bss *b)
{
    if (!yw_valid(b) || (b->capabilities&0x13)!=1 ||
        b->name_len!=yw_once.ap.len || memcmp(b->name,yw_once.ap.name,b->name_len)) return 0;
    int ssid=0;
    for (unsigned off=0;off<b->ie_len;) {
        if (b->ie_len-off<2) return 0;
        unsigned type=b->ie[off++],n=b->ie[off++];
        const unsigned char *v=b->ie+off;
        if (n>b->ie_len-off || type==48 || type==68 || type==244) return 0;
        if (type==221 && n>=4 && (!memcmp(v,"\x00\x50\xf2\x01",4) ||
                !memcmp(v,"\x00\x50\xf2\x04",4) || !memcmp(v,"\x50\x6f\x9a\x1c",4))) return 0;
        if (!type && (++ssid!=1 || n!=b->name_len || memcmp(v,b->name,n))) return 0;
        off+=n;
    }
    return ssid==1;
}

static void yw_permit_scan(const struct yw_snapshot *s)
{
    yw_once.scan=0;
    if (!yw_once.pending || s->status!=YW_READY || s->key.boot!=yw_once.boot ||
        !s->key.serial || s->count>YW_SCAN_MAX || operation.skipped) return;
    const struct yw_bss *hit=NULL;
    for (unsigned i=0;i<s->count;i++) {
        const struct yw_bss *b=&s->records[i];
        if (memcmp(b->addr,yw_once.ap.addr,6)) continue;
        if (hit || !yw_open_record(b)) return;
        hit=b;
    }
    if (hit && hit->update) {
        yw_once.update=hit->update;
        yw_once.scan=s->key.serial;
        yw_once.seen=yw_seconds();
    }
}

static void yw_permit_join(struct wpa_supplicant *sta,const struct yw_job *job)
{
    if (!yw_once.pending) return;
    // An unrelated WCL request is not evidence of a change in user intent.
    // Do not spend a *different* AP's permission. Retire this scan anyway:
    // the kernel advances the serial on every JOIN, including a denial.
    uint64_t now=yw_seconds();
    if (!yw_author_live() || !sta || !sta->conf || !sta->drv_priv || sta->interface_removed || sta->current_ssid ||
        !yw_once.scan || job->operation!=YW_JOIN || !job->key.serial ||
        job->key.boot!=yw_once.boot || job->key.serial!=yw_once.scan+1 ||
        !yw_same_station(&reported,&yw_once.station) || memcmp(sta->own_addr,reported.addr,6) ||
        !yw_ifindex(yw_once.index) || !yw_once.seen || now<yw_once.seen ||
        now-yw_once.seen>30 || now>=yw_once.expires || now<yw_once.issued ||
        sta->bss_update_idx!=yw_once.update || !yw_target_ok(&job->target)) {
        yw_lose_selection(sta);
        return;
    }
    if (memcmp(job->target.addr,yw_once.ap.addr,6)) {
        yw_once.scan=0;
        return;
    }
    // This BSSID spends the permission even on a name change or later error.
    yw_lose_selection(sta);
    if (job->target.len!=yw_once.ap.len ||
        memcmp(job->target.name,yw_once.ap.name,job->target.len)) return;
    // Never replace, disable or remove an independently managed profile.
    for (struct wpa_ssid *s=sta->conf->ssid;s;s=s->next)
        if (!s->disabled || yw_profile(s,&job->target)) return;
    struct wpa_ssid *p=wpa_supplicant_add_network(sta);
    if (!p) return;
    p->temporary=1;
    char ap[18],name[65];
    for (unsigned i=0;i<6;i++)
        snprintf(ap+3*i,sizeof ap-3*i,"%02x%s",job->target.addr[i],i==5?"":":");
    for (unsigned i=0;i<job->target.len;i++)
        snprintf(name+2*i,3,"%02x",job->target.name[i]);
    if (p->disabled!=1 || wpa_config_set(p,"ssid",name,0)<0 ||
        wpa_config_set(p,"bssid",ap,0)<0 || wpa_config_set(p,"key_mgmt","NONE",0)<0 ||
        wpa_config_set(p,"id_str","\"yudi-optin\"",0)<0 || !yw_profile(p,&job->target)) {
        wpa_supplicant_remove_network(sta,p->id);
        return;
    }
    yw_once.profile=1;
    yw_once.id=p->id;
}
