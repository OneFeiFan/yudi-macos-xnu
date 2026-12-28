// SPDX-License-Identifier: MIT
// In-memory Ethernet for the shipped ARM64 libslirp. stdin is a connected
// AF_UNIX datagram socket. Never invoke open_link(), send to a NIC or mount.
#define YUDI_REC_RESOLVER
#define main unused_production_main
#include "../tools/installer/network/xnu_net.c"
#undef main
#include "../tools/installer/network/rec-files.h"

static bool registered;
static ssize_t private_output(const void *data, size_t n, void *ctx) {
    if (!rec_files_reply(data,n,registered)) {
        // A one-byte signal to the harness, never an Ethernet payload.
        output("D",1,NULL);
        return (ssize_t)n;
    }
    return output(data,n,ctx);
}

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    link_fd = STDIN_FILENO;
    SlirpConfig cfg = { .version=3, .in_enabled=true, .restricted=1,
        .disable_host_loopback=true, .disable_dns=true, .vhostname="yudi" };
    inet_pton(AF_INET, "192.168.77.0", &cfg.vnetwork);
    inet_pton(AF_INET, "255.255.255.0", &cfg.vnetmask);
    inet_pton(AF_INET, "192.168.77.1", &cfg.vhost);
    inet_pton(AF_INET, "192.168.77.2", &cfg.vdhcp_start);
    inet_pton(AF_INET, "192.168.77.3", &cfg.vnameserver);
    SlirpCb cb = {.send_packet=private_output, .guest_error=error, .clock_get_ns=now,
        .register_poll_fd=ignore_fd, .unregister_poll_fd=ignore_fd, .notify=notify};
    Slirp *g = slirp_new(&cfg, &cb, NULL);
    if (!g) return 3;
    struct in_addr alias;
    inet_pton(AF_INET, REC_FILES_ALIAS, &alias);
    int rc = 0;
    for (;;) {
        len=0;
        add(link_fd, SLIRP_POLL_IN, NULL);
        uint32_t timeout=3000;
        slirp_pollfds_fill(g, &timeout, add, NULL);
        int r=poll(fds,len,(int)timeout);
        if (r<0 && errno==EINTR) continue;
        if (r<0 || (fds[0].revents & (POLLHUP|POLLERR))) {rc=4;break;}
        slirp_pollfds_poll(g,0,ready,NULL);
        if (!(fds[0].revents & POLLIN)) continue;
        uint8_t f[ETH_FRAME_LEN];
        ssize_t n=recv(link_fd,f,sizeof f,0);
        if (n<=0) {rc=5;break;}
        // Control messages are exclusive to this test, never Ethernet frames.
        if (n==1) {
            if (*f=='q') break;
            if (*f=='+' && !registered)
                registered=slirp_add_unix(g,argv[1],&alias,REC_FILES_PORT)==0;
            else if (*f=='-' && registered) {
                registered=false;
                if (slirp_remove_guestfwd(g,alias,REC_FILES_PORT)) {rc=6;break;}
            } else {rc=7;break;}
            output(registered?"+":"-",1,NULL);
            continue;
        }
        bool bootstrap=rec_bootstrap(f,(size_t)n);
        if (!rec_files_packet(f,n,false,registered,bootstrap)) {
            output(rec_files_packet(f,n,true,registered,bootstrap)?"N":"X",1,NULL);
            continue;
        }
        slirp_input(g,f,(int)n);
    }
    slirp_cleanup(g);
    free(fds);
    return rc;
}
