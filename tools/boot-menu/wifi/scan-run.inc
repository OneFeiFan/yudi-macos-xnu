// SPDX-License-Identifier: MIT
// Optional module of the REC supplicant event loop. No helper daemon,
// long-lived kernel reference, or forwarding of guest text commands.
#include "utils/eloop.h"
#include <sys/stat.h>
#include <sys/wait.h>
#include "scan.c"
static struct yw_snapshot *answer;
static struct yw_scan operation;
static int publishing;
static void yw_tick(void *, void *);

static int yw_device(int mode)
{
    struct stat st;
    int fd = open("/dev/xnu-wifi", mode | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
    if (fd < 0) return -1;
    if (fstat(fd, &st) || !S_ISCHR(st.st_mode) || st.st_uid != 0 || (st.st_mode & 077)) {
        close(fd);
        return -1;
    }
    return fd;
}

// Only sample the existing nl80211 station's state on the eloop thread.
// A cached BSS level may predate association. Do not advertise that as
// current RSSI, and do not issue a blocking driver poll on this path.
static void yw_radio_sample(const struct wpa_supplicant *sta, struct yw_radio_query *r)
{
    struct yw_radio *v = &r->value;
    memset(v, 0, sizeof(*v));
    r->status = YW_STALE;
    if (!sta || !sta->drv_priv || sta->interface_removed ||
        sta->wpa_state < WPA_DISCONNECTED || sta->wpa_state > WPA_COMPLETED)
        return;
    r->status = YW_READY;
    if (sta->wpa_state == WPA_INTERFACE_DISABLED) return;
    v->flags = YW_RADIO_ON;
    if (sta->disconnected || sta->wpa_state != WPA_COMPLETED) return;
    v->flags |= YW_RADIO_ASSOC;
    if (sta->assoc_freq >= 2300 && sta->assoc_freq <= 7125) {
        v->flags |= YW_RADIO_FREQ;
        v->mhz = sta->assoc_freq;
    }
}

static struct yw_station reported;
static void yw_station_sample(const struct wpa_supplicant *sta, struct yw_station_packet *p)
{
    struct yw_station *current = &p->report.station;
    struct yw_key previous = current->generation;
    memset(current, 0, sizeof *current);
    yw_radio_sample(sta, &p->report.radio);
    if (!sta || p->report.radio.status != YW_READY ||
        !(p->report.radio.value.flags & YW_RADIO_ON) ||
        memcmp(sta->ifname, "wlan0", sizeof("wlan0")) ||
        !memcmp(sta->own_addr, sta->bssid, sizeof current->addr)) return;
    current->generation = p->ticket;
    memcpy(current->addr, sta->own_addr, sizeof current->addr);
    if (!yw_station_valid(current)) {
        memset(current, 0, sizeof *current);
    } else if (yw_same(reported.generation, previous) &&
               !memcmp(reported.addr, current->addr, sizeof current->addr)) {
        current->generation = previous;
    }
}

static void yw_report_radio(struct wpa_global *global)
{
    struct yw_station_packet p;
    struct wpa_supplicant *sta = global ? wpa_supplicant_get_iface(global, "wlan0") : NULL;
    int fd = yw_device(O_RDWR);
    if (fd < 0) return;
    ssize_t n = read(fd, &p, sizeof p);
    if (n == sizeof p && p.report.radio.abi == YW_STATION_ABI &&
        p.report.radio.status == YW_STALE) {
        yw_station_sample(sta, &p);
        if (write(fd, &p, sizeof p) == sizeof p) reported = p.report.station;
    } else if (n < 0 && errno == EINVAL) {
        // Only old kernels rejecting the new packet size need an R1 read.
        // Never downgrade on contention, a short read or a malformed reply.
        struct yw_radio_packet old;
        if (read(fd, &old, sizeof old) == sizeof old && old.report.abi == YW_RADIO_ABI &&
            old.report.status == YW_STALE) {
            yw_radio_sample(sta, &old.report);
            if (write(fd, &old, sizeof old) != sizeof old) { close(fd); return; }
        }
    }
    close(fd);
}

static void yw_drop(void)
{
    if (!answer) return;
    if (operation.fd >= 0) {
        eloop_unregister_read_sock(operation.fd);
        yw_scan_close(&operation);
    }
    os_free(answer);
    answer = NULL;
    publishing = 0;
}

static void yw_publish(void)
{
    int fd = yw_device(O_WRONLY);
    if (fd < 0) { yw_drop(); return; }
    ssize_t n = write(fd, answer, sizeof(*answer));
    int e = errno;
    close(fd);
    if (n >= 0 || (e != EAGAIN && e != EINTR)) yw_drop();
}

static void yw_input(int fd, void *ctx, void *unused)
{
    int r = yw_scan_step(&operation);
    if (!r) return;
    eloop_unregister_read_sock(fd);
    yw_scan_close(&operation);
    answer->status = r == 1 ? YW_READY : YW_ERROR;
    answer->count = r == 1 ? operation.count : 0;
    publishing = 1;
    yw_publish();
}

static pid_t joining;
static struct yw_receipt ack;

static void yw_publish_link(void)
{
    int code;
    if (joining > 0) {
        pid_t p = waitpid(joining, &code, WNOHANG);
        if (!p || (p < 0 && errno == EINTR)) return;
        joining = 0;
        ack.status = p > 0 && WIFEXITED(code) && !WEXITSTATUS(code) ? YW_READY : YW_ERROR;
    }
    int fd = yw_device(O_WRONLY);
    if (fd >= 0) {
        ssize_t r = write(fd, &ack, sizeof(ack));
        int e = errno;
        close(fd);
        if (r < 0 && (e == EAGAIN || e == EINTR)) return;
    }
    ack.status = 0;
}

static void yw_tick(void *ctx, void *unused)
{
    // No persistent descriptor pinning xnu.ko. A cancelled generation can
    // never acknowledge a later request, including after a guest restart.
    struct yw_job job;
    int fd;
    ssize_t n;
    if (eloop_register_timeout(0, 500000, yw_tick, ctx, NULL)) {
        yw_report_radio(NULL);
        yw_drop();
        return;
    }
    yw_report_radio(ctx);
    if (ack.status) { yw_publish_link(); return; }
    if (answer && publishing) { yw_publish(); return; }
    if (answer && now_ms() >= operation.until_ms) {
        yw_input(operation.fd, NULL, NULL);
        return;
    }
    fd = yw_device(O_RDONLY);
    if (fd < 0) { yw_drop(); return; }
    n = read(fd, &job, sizeof(job));
    close(fd);
    if (n != sizeof(job)) return;
    if (answer && yw_same(answer->key, job.key)) return;
    yw_drop();
    if (job.operation == YW_JOIN) {
        ack.key = job.key;
        joining = yw_join_open(&job.target, "/tmp/yudi-wifi/run/link.sh");
        ack.status = joining > 0 ? YW_PENDING : YW_ERROR;
        return;
    }
    if (job.operation != YW_BEGIN) return;
    answer = os_zalloc(sizeof(*answer));
    if (!answer) return;
    answer->key = job.key;
    if (yw_scan_open(&operation, answer->records) ||
        eloop_register_read_sock(operation.fd, yw_input, NULL, NULL)) {
        yw_scan_close(&operation);
        answer->status = YW_ERROR;
        publishing = 1;
        yw_publish();
    }
}

static void yw_start(struct wpa_global *global)
{
    memset(&reported, 0, sizeof reported);
    if (!eloop_register_timeout(0, 0, yw_tick, global, NULL))
        global->yw_radio_changed = yw_report_radio;
}

static void yw_stop(struct wpa_global *global)
{
    if (!global->yw_radio_changed) return;
    global->yw_radio_changed = NULL;
    eloop_cancel_timeout(yw_tick, global, NULL);
    yw_report_radio(NULL);
    yw_drop();
}
