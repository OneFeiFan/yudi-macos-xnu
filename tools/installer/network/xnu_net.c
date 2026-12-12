// SPDX-License-Identifier: MIT
// IPv4 user-mode networking for one hosted XNU guest. No host routes, host
// port forwarding or system DNS changes. Never attach to the Android uplink.
#include <errno.h>
#include <grp.h>
#include <linux/if_ether.h>
#include <linux/if_packet.h>
#include <net/if.h>
#include <poll.h>
#include <signal.h>
#include <slirp/libslirp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <time.h>
#include <unistd.h>

static int link_fd = -1;
static volatile sig_atomic_t done;
static struct pollfd *fds;
static size_t len, capacity;

static void stop(int sig) { (void)sig; done = 1; }
static int64_t now(void *ctx) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * 1000000000 + t.tv_nsec;
}

static ssize_t output(const void *data, size_t size, void *ctx) {
    if (link_fd == -1) return fwrite(data, 1, size, stdout); // offline fixture
    return send(link_fd, data, size, MSG_DONTWAIT | MSG_NOSIGNAL);
}

static int add(int fd, int events, void *ctx) {
    if (len == capacity) {
        capacity = capacity ? capacity * 2 : 64;
        fds = reallocarray(fds, capacity, sizeof(*fds));
        if (!fds) exit(3);
    }
    short e = 0;
    if (events & SLIRP_POLL_IN) e |= POLLIN;
    if (events & SLIRP_POLL_OUT) e |= POLLOUT;
    if (events & SLIRP_POLL_PRI) e |= POLLPRI;
    fds[len] = (struct pollfd){ .fd = fd, .events = e };
    return (int)len++;
}

static int ready(int idx, void *ctx) {
    short e = fds[idx].revents;
    int flags = 0;
    if (e & POLLIN) flags |= SLIRP_POLL_IN;
    if (e & POLLOUT) flags |= SLIRP_POLL_OUT;
    if (e & POLLPRI) flags |= SLIRP_POLL_PRI;
    if (e & (POLLERR | POLLNVAL)) flags |= SLIRP_POLL_ERR;
    if (e & POLLHUP) flags |= SLIRP_POLL_HUP;
    return flags;
}

static void ignore_fd(int fd, void *ctx) {}
static void notify(void *ctx) {}
static void error(const char *msg, void *ctx) { fprintf(stderr, "xnu0: %s\n", msg); }

static int open_link(void) {
    struct sockaddr_ll addr = {
        .sll_family = AF_PACKET, .sll_protocol = htons(ETH_P_ALL),
        .sll_ifindex = (int)if_nametoindex("xnu0"),
    };
    if (addr.sll_ifindex <= 0) return -1;
    int one = 1;
    // Protocol zero receives nothing until bound to the guest interface.
    link_fd = socket(AF_PACKET, SOCK_RAW | SOCK_CLOEXEC, 0);
    if (link_fd < 0 || setsockopt(link_fd, SOL_PACKET, PACKET_IGNORE_OUTGOING, &one, sizeof(one))
        || bind(link_fd, (struct sockaddr *)&addr, sizeof(addr))) return -1;
    gid_t internet = 3003;
    if (prctl(PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) || setgroups(1, &internet)
        || setgid(2000) || setuid(2000) || getuid() == 0) return -1;
    return 0;
}

int main(int argc, char **argv) {
    uint8_t frame[2048];
    bool fixture = argc == 3 && !strcmp(argv[2], "--dhcp-fixture");
    SlirpConfig cfg = {
        .version = 3, .in_enabled = true, .disable_host_loopback = true,
        .disable_dns = true, .vhostname = "yudi",
    };
    if ((argc != 2 && !fixture) || inet_pton(AF_INET, argv[1], &cfg.vnameserver) != 1) return 2;
    inet_pton(AF_INET, "192.168.77.0", &cfg.vnetwork);
    inet_pton(AF_INET, "255.255.255.0", &cfg.vnetmask);
    inet_pton(AF_INET, "192.168.77.1", &cfg.vhost);
    inet_pton(AF_INET, "192.168.77.2", &cfg.vdhcp_start);
    if (!fixture && open_link()) { perror("xnu0 setup"); return 1; }
    // IPv4 only. The poll timeout handles TCP timers. No IPv6 RA timer.
    SlirpCb cb = {
        .send_packet = output, .guest_error = error, .clock_get_ns = now,
        .register_poll_fd = ignore_fd, .unregister_poll_fd = ignore_fd, .notify = notify,
    };
    Slirp *guest = slirp_new(&cfg, &cb, NULL);
    if (!guest) return 1;
    if (fixture) {
        size_t count = fread(frame, 1, sizeof(frame), stdin);
        if (count < 282 || frame[23] != 17 || frame[36] || frame[37] != 67) return 2;
        slirp_input(guest, frame, (int)count);
        slirp_cleanup(guest);
        return 0;
    }
    signal(SIGTERM, stop);
    signal(SIGINT, stop);
    fprintf(stderr, "YUDI_NET_READY xnu0\n");
    while (!done && !access("/sys/module/xnu", F_OK)) {
        len = 0;
        uint32_t timeout = 1000;
        add(link_fd, SLIRP_POLL_IN, NULL);
        slirp_pollfds_fill(guest, &timeout, add, NULL);
        int n = poll(fds, len, (int)timeout);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 || fds[0].revents & (POLLERR | POLLHUP | POLLNVAL)) break;
        slirp_pollfds_poll(guest, 0, ready, NULL);
        if (fds[0].revents & POLLIN) {
            ssize_t size = recv(link_fd, frame, sizeof(frame), MSG_DONTWAIT);
            if (size >= ETH_HLEN && size <= ETH_FRAME_LEN) slirp_input(guest, frame, (int)size);
        }
    }
    slirp_cleanup(guest);
    free(fds);
    close(link_fd);
    return 0;
}
