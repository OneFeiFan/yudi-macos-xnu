// SPDX-License-Identifier: MIT
// Optional REC extension compiled into xnu.ko. No wireless control on xnu0.
#include "scan-slot.h"
static bool rec_wifi;
module_param(rec_wifi, bool, 0400);
static struct yw_slot yw_host;
static struct yw_radio_slot yw_air;
static unsigned int yw_busy;
static bool yw_registered;

static bool yw_enter(void)
{
    return cmpxchg_acquire(&yw_busy, 0, 1) == 0;
}

static void yw_leave(void)
{
    smp_store_release(&yw_busy, 0);
}

static void yw_host_query(struct linux64_buf_req *req)
{
    struct yw_query *q = req->buf;
    req->result = 0;
    if (!yw_registered || !q) return;
    if (req->len == sizeof(struct yw_station_query)) {
        struct yw_station_query *r = req->buf;
        if (r->radio.abi != YW_STATION_ABI) return;
        __builtin_memset(r, 0, sizeof *r);
        r->radio.abi = YW_STATION_ABI;
        r->radio.status = YW_BUSY;
        if (yw_enter()) {
            yw_station_readback(&yw_air, r, fki_counter());
            yw_leave();
        }
        req->result = YW_STATION_ABI;
        return;
    }
    if (req->len == sizeof(struct yw_radio_query)) {
        struct yw_radio_query *r = req->buf;
        if (r->abi != YW_RADIO_ABI) return;
        __builtin_memset(&r->value, 0, sizeof(r->value));
        r->status = YW_BUSY;
        if (yw_enter()) {
            yw_radio_readback(&yw_air, r, fki_counter());
            yw_leave();
        }
        req->result = YW_RADIO_ABI;
        return;
    }
    if (req->len != sizeof(*q)) return;
    q->status = YW_BUSY;
    if (yw_enter()) {
        yw_query_slot(&yw_host, q);
        yw_leave();
    }
    req->result = YW_SCAN_ABI;
}

static ssize_t yw_read(struct file *file, char __user *buf, size_t count, loff_t *off)
{
    struct yw_job job = {0};
    bool pending;
    if (!capable(CAP_NET_ADMIN)) return -EPERM;
    if (count == sizeof(struct yw_station_packet)) {
        struct yw_station_packet p;
        if (!yw_enter()) return -EAGAIN;
        yw_station_issue(&yw_air, &p, fki_counter());
        yw_leave();
        if (copy_to_user(buf, &p, count)) return -EFAULT;
        return count;
    }
    if (count == sizeof(struct yw_radio_packet)) {
        struct yw_radio_packet p;
        if (!yw_enter()) return -EAGAIN;
        yw_radio_issue(&yw_air, &p, fki_counter());
        yw_leave();
        if (copy_to_user(buf, &p, count)) return -EFAULT;
        return count;
    }
    if (count != sizeof(job)) return -EINVAL;
    if (!yw_enter()) return -EAGAIN;
    job.key = yw_host.key;
    job.operation = yw_host.active;
    job.target = yw_host.target;
    pending = yw_host.active && !yw_is_ready(&yw_host);
    yw_leave();
    if (!pending) return -EAGAIN;
    if (copy_to_user(buf, &job, sizeof(job))) return -EFAULT;
    return sizeof(job);
}

static ssize_t yw_write(struct file *file, const char __user *buf, size_t count, loff_t *off)
{
    struct yw_snapshot *bank, *retired;
    int err = -EFAULT;
    if (!capable(CAP_NET_ADMIN)) return -EPERM;
    if (count == sizeof(struct yw_station_packet)) {
        struct yw_station_packet p;
        if (copy_from_user(&p, buf, count)) return -EFAULT;
        if (!yw_enter()) return -EAGAIN;
        err = yw_station_publish(&yw_air, &p, fki_counter()) ? 0 : -ESTALE;
        yw_leave();
        if (err) return err;
        return count;
    }
    if (count == sizeof(struct yw_radio_packet)) {
        struct yw_radio_packet p;
        if (copy_from_user(&p, buf, count)) return -EFAULT;
        if (!yw_enter()) return -EAGAIN;
        err = yw_radio_publish(&yw_air, &p, fki_counter()) ? 0 : -ESTALE;
        yw_leave();
        if (err) return err;
        return count;
    }
    if (count == sizeof(struct yw_receipt)) {
        struct yw_receipt receipt;
        if (copy_from_user(&receipt, buf, count)) return -EFAULT;
        if (!yw_enter()) return -EAGAIN;
        err = yw_complete(&yw_host, &receipt) ? 0 : -ESTALE;
        yw_leave();
        if (err) return err;
        return count;
    }
    if (count != sizeof(*bank)) return -EINVAL;
    bank = vmalloc(sizeof(*bank));
    if (!bank) return -ENOMEM;
    if (copy_from_user(bank, buf, sizeof(*bank))) goto fail;
    err = -EINVAL;
    if (!yw_bank_ok(bank)) goto fail;
    err = -EAGAIN;
    if (!yw_enter()) goto fail;
    if (!yw_can_publish(&yw_host, bank)) {
        yw_leave();
        err = -ESTALE;
        goto fail;
    }
    retired = yw_host.bank;
    yw_host.bank = bank;
    yw_leave();
    vfree(retired);
    return count;
fail:
    vfree(bank);
    return err;
}

static const struct file_operations yw_fops = {
    .owner = THIS_MODULE, .read = yw_read, .write = yw_write, .llseek = no_llseek,
};
static struct miscdevice yw_dev = {
    .minor = MISC_DYNAMIC_MINOR, .name = "xnu-wifi", .mode = 0600, .fops = &yw_fops,
};

static int yw_init(void)
{
    int err;
    if (!rec_wifi) return 0;
    fki_random(&yw_host.key.boot, sizeof(yw_host.key.boot));
    yw_air.ticket.boot = yw_host.key.boot;
    // Three missed 500 ms heartbeats. Reuse the existing FKI clock.
    yw_air.lifetime = fki_counter_frequency() * 3 / 2;
    err = misc_register(&yw_dev);
    if (!err) yw_registered = true;
    return err;
}

static void yw_release(void)
{
    if (!yw_registered) return;
    misc_deregister(&yw_dev);
    yw_registered = false;
    vfree(yw_host.bank);
    yw_host.bank = NULL;
}
