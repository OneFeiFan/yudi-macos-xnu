// SPDX-License-Identifier: MIT
// IPv4 user-mode networking for one hosted XNU guest. No host routes, host
// port forwarding or system DNS changes. Never attach to the Android uplink.
#ifdef YUDI_REC_RESOLVER
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <sched.h>
#include <sys/mount.h>
#include <sys/inotify.h>
#include <sys/stat.h>
#endif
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

#ifdef YUDI_REC_RESOLVER
// REC has no /etc/resolv.conf. Isolate this process before binding the
// lease directory. No mount, DNS setting or extra daemon on the parent.
static int private_resolver(void) {
    struct stat st;
    const char *dir = "/tmp/yudi-wifi/resolver";
    if (lstat(dir, &st) || !S_ISDIR(st.st_mode) || st.st_uid || (st.st_mode & 0777) != 0755)
        return -1;
    if (unshare(CLONE_NEWNS) || mount(NULL, "/", NULL, MS_REC | MS_PRIVATE, NULL) ||
        mount(dir, "/system/etc", NULL, MS_BIND, NULL) ||
        mount(NULL, "/system/etc", NULL,
              MS_BIND | MS_REMOUNT | MS_RDONLY | MS_NOEXEC | MS_NOSUID | MS_NODEV, NULL))
        return -1;
    struct stat active;
    if (stat("/etc", &active) || active.st_ino != st.st_ino || active.st_dev != st.st_dev)
        return -1;
    return 0;
}

// No uplink selected: only ARP and local DHCP bootstrap can reach libslirp.
// The lease hook atomically creates the resolver file after route setup.
static bool rec_online(void) {
    struct stat st;
    if (!lstat("/etc/resolv.conf", &st) && S_ISREG(st.st_mode) && st.st_uid == 0 &&
        (st.st_mode & 0777) == 0644 && st.st_size > 0)
        return true;
    return false;
}

static bool rec_bootstrap(const uint8_t *f, size_t n) {
    if (n < ETH_HLEN) return false;
    if (f[12] == 8 && f[13] == 6) return true;
    return n >= 282 && f[12] == 8 && f[13] == 0 && f[14] == 0x45 &&
           !(f[20] & 0x3f) && !f[21] && f[23] == 17 &&
           (!memcmp(f + 30, "\xff\xff\xff\xff", 4) || !memcmp(f + 30, "\xc0\xa8\x4d\x01", 4)) &&
           !f[34] && f[35] == 68 && !f[36] && f[37] == 67;
}
#endif

int main(int argc, char **argv) {
    uint8_t frame[2048];
    bool fixture = argc == 3 && !strcmp(argv[2], "--dhcp-fixture");
    bool follow = false;
#ifdef YUDI_REC_RESOLVER
    int watcher = -1;
    bool online = false;
    follow = (argc == 3 || (argc == 4 && !strcmp(argv[3], "--dhcp-fixture"))) &&
             !strcmp(argv[1], "192.168.77.3") && !strcmp(argv[2], "--rec-dns");
    if (follow) {
        if (private_resolver()) { perror("REC resolver"); return 1; }
        fixture = argc == 4;
        // Observe the stable directory, not a per-lease inode. No stat on
        // each packet, no background poller. A change prompts a fresh check.
        watcher = inotify_init1(IN_CLOEXEC | IN_NONBLOCK);
        if (watcher < 0 || inotify_add_watch(watcher, "/etc", IN_MOVED_TO | IN_MOVED_FROM |
                IN_DELETE | IN_ATTRIB | IN_CLOSE_WRITE) < 0) return 1;
        online = rec_online();
    }
#endif
    SlirpConfig cfg = {
        .version = 3, .in_enabled = true, .disable_host_loopback = true,
        .disable_dns = !follow, .vhostname = "yudi",
    };
    if ((argc != 2 && !fixture && !follow) || inet_pton(AF_INET, argv[1], &cfg.vnameserver) != 1) return 2;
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
#ifdef YUDI_REC_RESOLVER
        if (follow && !online && !rec_bootstrap(frame, count)) return 2;
#endif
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
#ifdef YUDI_REC_RESOLVER
        if (follow) add(watcher, SLIRP_POLL_IN, NULL);
#endif
        slirp_pollfds_fill(guest, &timeout, add, NULL);
        int n = poll(fds, len, (int)timeout);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 || fds[0].revents & (POLLERR | POLLHUP | POLLNVAL)) break;
#ifdef YUDI_REC_RESOLVER
        if (follow && fds[1].revents) {
            char batch[4096];
            if (read(watcher, batch, sizeof(batch)) <= 0) break;
            online = rec_online();
        }
#endif
        slirp_pollfds_poll(guest, 0, ready, NULL);
        if (fds[0].revents & POLLIN) {
            ssize_t size = recv(link_fd, frame, sizeof(frame), MSG_DONTWAIT);
            if (size < ETH_HLEN || size > ETH_FRAME_LEN) continue;
#ifdef YUDI_REC_RESOLVER
            if (follow && !online && !rec_bootstrap(frame, (size_t)size)) continue;
#endif
            slirp_input(guest, frame, (int)size);
        }
    }
    slirp_cleanup(guest);
    free(fds);
#ifdef YUDI_REC_RESOLVER
    if (watcher >= 0) close(watcher);
#endif
    close(link_fd);
    return 0;
}
