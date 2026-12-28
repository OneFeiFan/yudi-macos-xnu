// SPDX-License-Identifier: MIT
// The kernel's YW_BEGIN read is non-consuming. Keep only the request
// identity and timing, never an AP, queue or job to replay on our own.
static unsigned ys_scan_gate(const struct yw_job *job)
{
    const int draining=yw_pair.phase==YS_DRAIN ||
        (yw_pair.phase==YS_LINKED && yw_pair.explicit_leave && yw_owner.sent);
    const int again=yw_pair.waiting.serial && yw_same(yw_pair.waiting,job->key);
    if (!draining && yw_pair.phase!=YS_SECOND) {
        // Revoked while waiting. Refuse this request once. Ordinary
        // discovery after the two choices have ended remains available.
        return again ? YW_ERROR : YW_READY;
    }
    if (job->key.boot!=yw_pair.first.boot || job->key.serial<=yw_pair.first.serial)
        return YW_ERROR;
    int64_t now=now_ms();
    if (now<0 || now>INT64_MAX-18000) return YW_ERROR;
    if (!again) {
        yw_pair.waiting=job->key;
        yw_pair.scan_until=now+18000;
        yw_pair.busy=0;
    }
    if (now>=yw_pair.scan_until || now+18000<yw_pair.scan_until)
        return YW_ERROR;
    if (!draining) return YW_READY;
    // At most six further 500 ms turns; cancellation does not replenish
    // the transition budget. No extra wait on a clean first turn.
    if (yw_pair.drain_polls>=6 || now>=yw_pair.scan_until-15000) {
        ys_end();
        return YW_ERROR;
    }
    ++yw_pair.drain_polls;
    return YW_PENDING;
}
