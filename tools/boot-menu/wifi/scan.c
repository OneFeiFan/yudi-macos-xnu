// SPDX-License-Identifier: MIT
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include "scan.h"
#include <errno.h>
#include <limits.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

static int64_t now_ms(void)
{
    struct timespec ts;
    if (clock_gettime(CLOCK_MONOTONIC, &ts)) return INT64_MAX;
    return (int64_t)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static int hex(char c)
{
    if (c >= '0' && c <= '9') return c - '0';
    if (c >= 'a' && c <= 'f') return c - 'a' + 10;
    if (c >= 'A' && c <= 'F') return c - 'A' + 10;
    return -1;
}

static int octets(const char *s, uint8_t *out, size_t n, int separated)
{
    for (size_t i = 0; i < n; i++) {
        if (separated && i && *s++ != ':') return -1;
        int a = hex(*s++);
        if (a < 0) return -1;
        int b = hex(*s++);
        if (b < 0) return -1;
        out[i] = (uint8_t)((a << 4) | b);
    }
    return *s ? -1 : 0;
}

// Use the raw SSID from the IE. A NUL, tab, quote or backslash is data.
// A malformed beacon must not discard all the other stations in this scan.
static int info(struct yw_bss *b, const char *s)
{
    size_t bytes = strlen(s);
    if (bytes % 2 || bytes / 2 > sizeof b->ie) return -1;
    b->ie_len = (uint16_t)(bytes / 2);
    if (octets(s, b->ie, b->ie_len, 0)) return -1;
    int seen = 0;
    for (size_t pos = 0; pos < b->ie_len;) {
        if (b->ie_len - pos < 2) return -1;
        unsigned tag = b->ie[pos++], len = b->ie[pos++];
        if (len > b->ie_len - pos) return -1;
        if (!tag) {
            if (seen++ || len > sizeof b->name) return -1;
            b->name_len = (uint8_t)len;
            memcpy(b->name, b->ie + pos, len);
        }
        pos += len;
    }
    return seen ? 0 : -1;
}

static int record(struct yw_bss *b, char *line)
{
    static const char *const keys[] = {
        "id", "bssid", "freq", "beacon_int", "capabilities", "level", "ie", "update_idx"
    };
    unsigned fields = 0;
    int bad = 0;
    memset(b, 0, sizeof *b);
    while (line && *line) {
        char *key = strsep(&line, "\n"), *val = strchr(key, '=');
        if (!val) return -EPROTO;
        *val++ = 0;
        unsigned k = 0;
        while (k < 8 && strcmp(keys[k], key)) k++;
        if (k == 8 || (fields & (1u << k))) return -EPROTO;
        fields |= 1u << k;
        if (k == 1) {
            bad |= octets(val, b->addr, 6, 1) || (b->addr[0] & 1) ||
                   !memcmp(b->addr, "\0\0\0\0\0", 6);
        } else if (k == 6) {
            bad |= info(b, val) != 0;
        } else {
            char *end;
            errno = 0;
            long v = strtol(val, &end, k == 4 ? 16 : 10);
            if (errno || !*val || *end) return -EPROTO;
            if (k == 0 || k == 7) {
                if (v < 0 || v > (k == 0 ? INT_MAX - 1 : (long)UINT32_MAX)) return -ERANGE;
                if (!k) b->id = (uint32_t)v;
                else b->update = (uint32_t)v;
            } else if (k == 5) {
                if (v < -127 || v > 0) bad = 1;
                else b->dbm = (int16_t)v;
            } else {
                if (v < 0 || v > UINT16_MAX) bad = 1;
                else if (k == 2) {
                    if (v < 2300 || v > 7125) bad = 1;
                    b->mhz = (uint16_t)v;
                } else if (k == 3) b->beacon = (uint16_t)v;
                else b->capabilities = (uint16_t)v;
            }
        }
    }
    return fields == 255 ? bad : -EPROTO;
}

static int page(struct yw_scan *s, char *text)
{
    // wpa_supplicant 2.10 only appends #### to the final complete row.
    // A short datagram is not an end marker. Move by BSS ID, not row count.
    if (++s->pages > YW_SCAN_MAX) return -EOVERFLOW;
    if (!*text) return s->pages == 1 ? 1 : -ENODATA;
    while (*text) {
        char *end = strstr(text, "\n====\n");
        char *last = strstr(text, "\n####\n");
        int final = last && (!end || last < end);
        if (final) end = last;
        if (!end || (final && end[6])) return -EPROTO;
        if (s->count + s->skipped >= YW_SCAN_MAX) return -EOVERFLOW;
        *end = 0;
        struct yw_bss *b = &s->records[s->count];
        int r = record(b, text);
        if (r < 0) return r;
        if (b->id < s->next) return -ESTALE;
        s->next = b->id + 1;
        if (r) s->skipped++;
        else s->count++;
        if (final) return 1;
        text = end + 6;
    }
    return 0;
}

static int request(struct yw_scan *s, const char *command, enum yw_state state)
{
    size_t len = strlen(command);
    ssize_t n = send(s->fd, command, len, MSG_NOSIGNAL);
    if (n < 0) return -errno;
    if ((size_t)n != len) return -EIO;
    s->phase = state;
    return 0;
}

static int fetch(struct yw_scan *s)
{
    // ID, BSSID, frequency, beacon interval, capabilities, RSSI, original
    // information elements, page delimiters and last scan generation.
    char cmd[56];
    snprintf(cmd, sizeof cmd, "BSS RANGE=%u- MASK=42049f", s->next);
    return request(s, cmd, YW_PAGE);
}

static int receive(struct yw_scan *s)
{
    char buf[8193];
    if (now_ms() >= s->until_ms) return -ETIMEDOUT;
    ssize_t n = recv(s->fd, buf, sizeof buf - 1, MSG_TRUNC);
    if (n < 0) return errno == EAGAIN || errno == EINTR ? 0 : -errno;
    if ((size_t)n >= sizeof buf || memchr(buf, 0, (size_t)n)) return -EBADMSG;
    buf[n] = 0;
    if (*buf == '<') {
        const char *msg = strchr(buf, '>');
        if (!msg) return -EPROTO;
        msg++;
        if (!strncmp(msg, "CTRL-EVENT-TERMINATING", 22)) return -ENETDOWN;
        if (s->phase == YW_WAIT) {
            if (!strncmp(msg, "CTRL-EVENT-SCAN-FAILED", 22)) return -EIO;
            if (!strncmp(msg, "CTRL-EVENT-SCAN-RESULTS", 23)) return fetch(s);
        }
        return 0;
    }
    if (s->phase == YW_PAGE) {
        int r = page(s, buf);
        return r ? r : fetch(s);
    }
    if (!strcmp(buf, "FAIL-BUSY\n")) return -EBUSY;
    if (strcmp(buf, "OK\n")) return -EPROTO;
    if (s->phase == YW_ATTACH) return request(s, "SCAN", YW_START);
    if (s->phase != YW_START) return -EPROTO;
    s->phase = YW_WAIT;
    return 0;
}

int yw_scan_step(struct yw_scan *s)
{
    if (s->fd < 0 || s->phase >= YW_DONE) return -EINVAL;
    int r = receive(s);
    if (r < 0) s->phase = YW_FAIL;
    if (r > 0) s->phase = YW_DONE;
    return r;
}

void yw_scan_close(struct yw_scan *s)
{
    if (s->fd < 0) return;
    (void)send(s->fd, "DETACH", 6, MSG_NOSIGNAL);
    close(s->fd);
    s->fd = -1;
}

int yw_scan_open(struct yw_scan *s, struct yw_bss *out)
{
    if (!s || !out) return -EINVAL;
    *s = (struct yw_scan){ .fd = -1, .records = out };
    int64_t start = now_ms();
    if (start == INT64_MAX) return -EIO;
    s->until_ms = start + 18000;
    struct sockaddr_un local = { .sun_family = AF_UNIX };
    const struct sockaddr_un remote = { .sun_family = AF_UNIX,
                                       .sun_path = "/tmp/yudi-wifi/ctrl/wlan0" };
    s->fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
    if (s->fd < 0) return -errno;
    // Linux autobind: independent endpoint, no pathname to leak or unlink.
    if (bind(s->fd, (void *)&local, offsetof(struct sockaddr_un, sun_path)) ||
        connect(s->fd, (const void *)&remote, sizeof remote)) {
        int e = errno;
        close(s->fd);
        s->fd = -1;
        return -e;
    }
    int r = request(s, "ATTACH", YW_ATTACH);
    if (r) yw_scan_close(s);
    return r;
}

#ifdef YUDI_SCAN_CHECK
// One-shot tablet check. Do not print or export identifiers.
int main(void)
{
    static struct yw_bss snapshot[YW_SCAN_MAX];
    struct yw_scan s;
    int r = yw_scan_open(&s, snapshot);
    while (!r) {
        struct pollfd p = { .fd = s.fd, .events = POLLIN };
        int64_t remaining = s.until_ms - now_ms();
        if (remaining <= 0) { r = -ETIMEDOUT; break; }
        int n = poll(&p, 1, (int)remaining);
        if (n < 0 && errno == EINTR) continue;
        if (n < 0 || (p.revents & (POLLERR | POLLHUP | POLLNVAL))) { r = -EIO; break; }
        r = yw_scan_step(&s);
    }
    yw_scan_close(&s);
    printf("YUDI_WIFI_SCAN status=%d pages=%u valid=%u skipped=%u\n",
           r, s.pages, s.count, s.skipped);
    return r != 1;
}
#endif

// One request, one existing REC link action. Arguments are canonical hex.
// The radio, whitelist and lease stay with the owner, never with the guest.
pid_t yw_join_open(const struct yw_target *t, const char *script)
{
    if (!yw_target_ok(t) || !script || script[0] != '/') return -1;
    char addr[18], hex[65];
    for (unsigned i = 0; i < 6; i++)
        snprintf(addr + i * 3, 4, i == 5 ? "%02x" : "%02x:", t->addr[i]);
    for (unsigned i = 0; i < t->len; i++)
        snprintf(hex + i * 2, 3, "%02x", t->name[i]);
    pid_t pid = fork();
    if (pid == 0) {
        // wpa_supplicant owns its own event loop and must not be blocked
        // while wpa_cli issues requests back to it.
        for (int fd = 3; fd < 1024; ++fd) close(fd);
        execl("/system/bin/sh", "sh", script, "select-open", addr, hex, (char *)0);
        _exit(127);
    }
    return pid;
}
