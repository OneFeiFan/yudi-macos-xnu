// SPDX-License-Identifier: MIT
// The existing JOIN child execs foreground udhcpc. The wpa eloop owns
// that child; the on-disk DHCP pid file is never a target for a signal.
#include <sys/syscall.h>
#include <signal.h>
#define YW_LEASE_READY "/tmp/yudi-wifi/lease.ready"
#define YW_LEASE_HOOK "/tmp/yudi-wifi/run/lease.sh"
static struct {
    char key[33];
    pid_t pid, cleanup;
    int handle, active, closing, retries;
    unsigned long long limit;
} yw_dhcp;

static unsigned long long yw_seconds(void)
{
    struct timespec now;
    return clock_gettime(CLOCK_BOOTTIME, &now) ? 0 : now.tv_sec;
}

static int yw_lease_valid(unsigned long long now)
{
    struct stat st;
    int fd=open(YW_LEASE_READY, O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
    if (fd<0) return 0;
    char row[80]={0}, id[33], tail;
    unsigned long long end=0;
    int valid = !fstat(fd,&st) && S_ISREG(st.st_mode) && !st.st_uid &&
        (st.st_mode & 0777)==0600 && st.st_size>0 && st.st_size<(off_t)sizeof row &&
        read(fd,row,sizeof(row)-1)==st.st_size &&
        sscanf(row,"%32[0-9a-f] %llu %c",id,&end,&tail)==2 &&
        !strcmp(id,yw_dhcp.key) && now && now<end && end-now<=UINT32_MAX;
    close(fd);
    return valid;
}

static int yw_child_done(pid_t *pid,int *status)
{
    if (*pid<=0) return 1;
    pid_t r=waitpid(*pid,status,WNOHANG);
    if (r==0 || (r<0 && errno==EINTR)) return 0;
    if (r<0) *status=-1;
    *pid=0;
    return 1;
}

static void yw_cleanup_start(void)
{
    if (!yw_dhcp.key[0]) return;
    if (yw_dhcp.cleanup>0 || yw_dhcp.retries>=3) return;
    ++yw_dhcp.retries;
    pid_t child=fork();
    if (!child) {
        for (int fd=3;fd<1024;++fd) close(fd);
        execl("/system/bin/sh","sh",YW_LEASE_HOOK,"release",yw_dhcp.key,(char *)0);
        _exit(127);
    }
    if (child>0) yw_dhcp.cleanup=child;
}

static void yw_lease_release(void)
{
    if (!yw_dhcp.key[0]) return;
    yw_dhcp.active=0;
    yw_dhcp.closing=1;
    if (yw_dhcp.handle>=0) {
        syscall(SYS_pidfd_send_signal, yw_dhcp.handle, SIGTERM, NULL, 0);
        close(yw_dhcp.handle);
        yw_dhcp.handle=-1;
    }
    // Wait for the direct child to finish before normal cleanup. At
    // eloop shutdown run one last serialized cleanup independently.
    if (!yw_dhcp.pid) yw_cleanup_start();
}

static int yw_lease_start(const struct yw_job *job)
{
    unsigned long long now=yw_seconds();
    if (!now || yw_dhcp.key[0] || !yw_same(job->key,yw_owner.grant.join)) return 0;
    snprintf(yw_dhcp.key,sizeof yw_dhcp.key,"%016llx%016llx",
             (unsigned long long)job->key.boot,(unsigned long long)job->key.serial);
    yw_dhcp.limit=now+28; // before the guest's 32 s association deadline
    yw_dhcp.handle=-1;
    yw_dhcp.pid=yw_join_open(&job->target,"/tmp/yudi-wifi/run/link.sh",yw_dhcp.key,&yw_dhcp.handle);
    if (yw_dhcp.pid>0 && yw_dhcp.handle>=0) return 1;
    yw_lease_release();
    return 0;
}

// Pending means no DHCP completion, not permission to send a WCL success.
static unsigned yw_lease_turn(struct wpa_supplicant *sta)
{
    if (!yw_dhcp.key[0]) return YW_ERROR;
    int code=0;
    int done=yw_child_done(&yw_dhcp.pid,&code);
    if (yw_dhcp.closing) {
        if (!done) return YW_ERROR;
        if (yw_dhcp.cleanup>0 && yw_child_done(&yw_dhcp.cleanup,&code) && !code)
            memset(&yw_dhcp,0,sizeof yw_dhcp);
        else yw_cleanup_start();
        return YW_ERROR;
    }
    unsigned long long now=yw_seconds();
    if (!done && now && sta && !sta->interface_removed &&
        yw_same_station(&reported,&yw_owner.grant.station) && !yw_owner.sent &&
        access("/dev/xnu-wifi",F_OK)==0) {
        if (!yw_dhcp.active && now<yw_dhcp.limit) {
            if (!yw_lease_valid(now)) return YW_PENDING;
            if (yw_current_owner(sta)) yw_dhcp.active=1;
        }
        if (yw_dhcp.active && yw_current_owner(sta) && yw_lease_valid(now)) return YW_READY;
    }
    yw_lease_release();
    if (yw_owner.owned && !yw_owner.sent && yw_current_owner(sta))
        yw_disconnect_once(sta,&yw_owner.grant);
    return YW_ERROR;
}
