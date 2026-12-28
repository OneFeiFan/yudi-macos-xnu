// SPDX-License-Identifier: MIT
// Only used by the ordered REC station. No probes sent, no new event source.
#include <arpa/inet.h>
#include <net/if.h>
#include <net/route.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#define YW_PATH "/tmp/yudi-wifi/"
#define YW_ROUTES "/proc/net/route"
#define YW_RDONLY (O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC)

static int yw_line(int, char *, size_t);  // defined by the same approval projection

static int yr_regular(int fd, mode_t mode, struct stat *st)
{
    return !fstat(fd,st) && S_ISREG(st->st_mode) && !st->st_uid && !st->st_gid &&
           st->st_nlink==1 && (st->st_mode&07777)==mode;
}

static int yr_read(const char *name, mode_t mode, char *text, size_t size, struct stat *st)
{
    int fd=open(name,YW_RDONLY);
    if (fd<0) return 0;
    int ok=yr_regular(fd,mode,st) && st->st_size>0 && st->st_size<(off_t)size &&
           yw_line(fd,text,size);
    close(fd);
    return ok;
}

// The same main table and unique default as the lease hook. Linux prints
// IPv4 addresses as the native integer containing the network-order bytes.
static int yr_gateway(in_addr_t expected)
{
    FILE *f=fopen(YW_ROUTES,"re");
    if (!f) return 0;
    char row[256], iface[IFNAMSIZ];
    int match=0, ok=fgets(row,sizeof row,f) && !strncmp(row,"Iface\tDestination\t",18);
    for (int i=0; ok && fgets(row,sizeof row,f); ++i) {
        unsigned dest,gate,flags,metric,mask;
        if (i>=256 || !strchr(row,'\n') ||
            sscanf(row,"%15s %8x %8x %4x %*u %*u %u %8x",
                   iface,&dest,&gate,&flags,&metric,&mask)!=6) {
            ok=0;
            break;
        }
        if (!dest && !mask)
            ok=!match++ && !strcmp(iface,"wlan0") && gate==expected && metric==23771 &&
               (flags&(RTF_UP|RTF_GATEWAY|RTF_REJECT))==(RTF_UP|RTF_GATEWAY);
    }
    ok=ok && match==1 && feof(f) && !ferror(f);
    fclose(f);
    return ok;
}

static int yr_interfaces(in_addr_t address, unsigned prefix)
{
    // A shared lock must conflict with the exclusive owner held by guest.sh.
    struct stat st;
    int lock=open(YW_PATH "guest.lock",YW_RDONLY);
    if (lock<0) return 0;
    int held=yr_regular(lock,0600,&st) && flock(lock,LOCK_SH|LOCK_NB)<0 && errno==EWOULDBLOCK;
    close(lock);
    if (!held) return 0;
    int fd=socket(AF_INET,SOCK_DGRAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
    if (fd<0) return 0;
    struct ifreq dev={.ifr_name="xnu0"}, ip={0}, mask={0};
    struct sockaddr_in a,m;
    // lease.sh creates this exact 15-byte label. Read only its own address.
    int ok=snprintf(ip.ifr_name,IFNAMSIZ,"wlan0:y%.8s",yw_dhcp.key+24)==15;
    mask=ip;
    ok=ok && !ioctl(fd,SIOCGIFFLAGS,&dev) && (dev.ifr_flags&IFF_UP) &&
       !ioctl(fd,SIOCGIFADDR,&ip) && !ioctl(fd,SIOCGIFNETMASK,&mask);
    close(fd);
    if (!ok) return 0;
    memcpy(&a,&ip.ifr_addr,sizeof a);
    memcpy(&m,&mask.ifr_netmask,sizeof m);
    return a.sin_family==AF_INET && m.sin_family==AF_INET &&
           a.sin_addr.s_addr==address && m.sin_addr.s_addr==htonl(UINT32_MAX<<(32-prefix));
}

static int yr_path(void)
{
    char record[192], published[80], dns[40], label[16], gw[16], ns[16];
    struct in_addr ip,gate,server;
    struct stat st;
    if (!yr_read(YW_PATH "lease.record",0600,record,sizeof record,&st) ||
        !yr_read(YW_PATH "lease",0600,published,sizeof published,&st) ||
        !yr_read(YW_PATH "resolver/resolv.conf",0644,dns,sizeof dns,&st)) return 0;
    unsigned prefix;
    char extra, expected[192];
    if (sscanf(published,"%15[0-9.]/%2u %15[0-9.] %15[0-9.]%c",
               label,&prefix,gw,ns,&extra)!=4 || prefix<1 || prefix>30 ||
        inet_pton(AF_INET,label,&ip)!=1 || inet_pton(AF_INET,gw,&gate)!=1 ||
        inet_pton(AF_INET,ns,&server)!=1) return 0;
    snprintf(expected,sizeof expected,"%s %s %llu:%llu",yw_dhcp.key,published,
             (unsigned long long)st.st_dev,(unsigned long long)st.st_ino);
    return !strcmp(record,expected) && !strncmp(dns,"nameserver ",11) && !strcmp(dns+11,ns) &&
           yr_interfaces(ip.s_addr,prefix) && yr_gateway(gate.s_addr);
}

// The shell writer can call wpa_cli while holding the lock. Never wait for
// it in the WPA eloop. Missing or stale material after unlock is definitive.
static unsigned yr_state(unsigned long long now)
{
    struct stat st;
    int lock=open(YW_PATH "lease.lock",YW_RDONLY);
    if (lock<0)
        return errno==ENOENT && !yw_dhcp.active ? YW_PENDING : YW_ERROR;
    unsigned result=YW_ERROR;
    if (yr_regular(lock,0600,&st)) {
        if (!flock(lock,LOCK_SH|LOCK_NB)) {
            yw_dhcp.busy_until=0;
            if (yw_lease_valid(now)) result=yr_path() ? YW_READY : YW_ERROR;
            else if (!yw_dhcp.active) result=YW_PENDING;
        } else if (errno==EWOULDBLOCK) {
            if (!yw_dhcp.busy_until) yw_dhcp.busy_until=now+2;
            if (now<yw_dhcp.busy_until && (!yw_dhcp.active || now<yw_dhcp.expires))
                result=YW_PENDING;
        }
    }
    close(lock);
    return result;
}
