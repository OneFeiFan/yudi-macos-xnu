// SPDX-License-Identifier: MIT
// One optional, strictly ordered second approval. Keep only the menu's
// live fd and exact target, never a second supplicant profile. The eloop
// owns all state. The legacy single-target path does not enter this state.
enum yw_phase {YS_NONE,YS_FIRST,YS_TRYING,YS_LINKED,YS_DRAIN,YS_SECOND,YS_SPENT};
static struct {
    enum yw_phase phase;
    int held,explicit_leave;
    struct yw_target second;
    struct yw_key first,scan;
} yw_pair={.held=-1};

static void ys_end(void)
{
    if (yw_pair.held>=0) close(yw_pair.held);
    yw_pair.held=-1;
    if (yw_pair.phase==YS_FIRST || yw_pair.phase==YS_SECOND) {
        yw_author_close();
        yw_once.pending=0;
        yw_once.scan=0;
    }
    // Never allow fallback to an unrelated profile after a pair attempt.
    if (yw_pair.phase!=YS_NONE) yw_pair.phase=YS_SPENT;
    memset(&yw_pair.second,0,sizeof yw_pair.second);
}

static void ys_reset(void)
{
    ys_end();
    yw_pair=(__typeof__(yw_pair)){.held=-1};
}

static int ys_second(char *extra,const struct yw_target *a,const uint8_t *mac)
{
    char *b=strsep(&extra," ");
    struct yw_target t={0};
    if (!extra || !*extra || strlen(extra)>64 || !yw_lower(b,6,t.addr) ||
        !memcmp(t.addr,mac,6) || !memcmp(t.addr,a->addr,6)) return 0;
    t.len=strlen(extra)/2;
    if (!yw_lower(extra,t.len,t.name) || !yw_target_ok(&t)) return 0;
    yw_pair.second=t;
    yw_pair.phase=YS_FIRST;
    return 1;
}

static void ys_spend(const struct yw_job *job)
{
    if (yw_pair.phase==YS_FIRST) {
        // Move the same open descriptor. Do not reopen, copy, or extend it.
        yw_pair.held=yw_author_fd;
        yw_author_fd=-1;
        yw_pair.first=job->key;
        yw_pair.phase=YS_TRYING;
    } else if (yw_pair.phase==YS_SECOND) ys_end();
}

static void ys_admitted(void)
{
    if (yw_pair.phase!=YS_TRYING) return;
    if (yw_owner.owned && yw_once.admitted &&
        yw_same(yw_owner.grant.join,yw_pair.first) &&
        yw_same_station(&yw_owner.grant.station,&yw_once.station))
        yw_pair.phase=YS_LINKED;
    else ys_end();
}

// The DHCP supervisor may also disconnect on renewal failure. Only a
// pending kernel LEAVE that was the cause of the disconnect can advance.
static void ys_request(const struct yw_depart *q,const struct wpa_supplicant *sta)
{
    if (yw_pair.phase==YS_LINKED && !yw_owner.sent && yw_owner.owned &&
        yw_depart_same(q,&yw_owner.grant) && q->status==YW_PENDING &&
        yw_dhcp.active && !yw_dhcp.closing && yw_current_owner(sta))
        yw_pair.explicit_leave=1;
}

// Called only after writing the actual LEAVE receipt. The kernel accepts
// READY only after a matching unassociated R2 report. An ioctl attempt,
// unsolicited station loss, local DHCP cleanup or timeout is insufficient.
static void ys_depart(const struct yw_depart *q,int accepted)
{
    if (yw_pair.phase!=YS_LINKED || !yw_depart_same(q,&yw_owner.grant)) return;
    if (!yw_pair.explicit_leave || q->status!=YW_READY || !yw_owner.owned || !yw_owner.sent ||
        !yw_same(q->join,yw_pair.first) ||
        !yw_same_station(&q->station,&yw_once.station)) {
        ys_end();
        return;
    }
    if (accepted) yw_pair.phase=YS_DRAIN;
}

static void ys_turn(struct wpa_supplicant *sta,int device)
{
    if (yw_pair.phase==YS_NONE || yw_pair.phase==YS_SPENT) return;
    uint64_t now=yw_seconds();
    if (!device || !sta || !sta->conf || !sta->drv_priv || sta->interface_removed ||
        memcmp(sta->own_addr,yw_once.station.addr,6) ||
        !yw_same_station(&reported,&yw_once.station) || !yw_ifindex(yw_once.index) ||
        !now || now<yw_once.issued || now>=yw_once.expires) {
        ys_end();
        return;
    }
    if (yw_pair.phase==YS_FIRST || yw_pair.phase==YS_SECOND) {
        if (!yw_once.pending || !yw_author_live()) ys_end();
        return;
    }
    if (yw_pair.held<0 || flock(yw_pair.held,LOCK_EX|LOCK_NB)!=-1 ||
        errno!=EWOULDBLOCK) {
        ys_end();
        return;
    }
    if (yw_pair.phase==YS_TRYING) {
        if (!yw_once.profile || yw_once.retire) ys_end();
        return;
    }
    if (yw_pair.phase==YS_LINKED) {
        if (!yw_owner.owned || (yw_owner.sent && !yw_pair.explicit_leave) ||
            !yw_same(yw_pair.first,yw_owner.grant.join) ||
            (!yw_owner.sent && (!yw_once.admitted || !yw_current_owner(sta) ||
                                !yw_dhcp.active || yw_dhcp.closing))) ys_end();
        return;
    }
    if (yw_pair.phase!=YS_DRAIN || yw_owner.owned || yw_dhcp.key[0] ||
        yw_dhcp.closing || yw_dhcp.active || yw_once.profile || yw_once.retire) return;
    if (sta->current_ssid || (sta->wpa_state!=WPA_DISCONNECTED &&
                             sta->wpa_state!=WPA_INACTIVE)) {
        ys_end();
        return;
    }
    for (struct wpa_ssid *s=sta->conf->ssid;s;s=s->next) {
        if (!s->disabled || yw_profile(s,&yw_once.ap) || yw_profile(s,&yw_pair.second)) {
            ys_end();
            return;
        }
    }
    yw_once.ap=yw_pair.second;
    yw_author_fd=yw_pair.held;
    yw_pair.held=-1;
    yw_pair.phase=YS_SECOND;
    yw_once.pending=1;
    yw_once.scan=yw_once.seen=yw_once.update=0;
    yw_pair.scan=(struct yw_key){0};
}

static void ys_begin(const struct yw_job *job)
{
    if (yw_pair.phase!=YS_SECOND) return;
    yw_pair.scan=(struct yw_key){0};
    if (job->operation==YW_BEGIN && job->key.boot==yw_pair.first.boot &&
        job->key.serial>yw_pair.first.serial) yw_pair.scan=job->key;
}

static int ys_scan_match(const struct yw_snapshot *s)
{
    if (yw_pair.phase!=YS_SECOND) return 1;
    if (!yw_pair.scan.serial || !yw_same(yw_pair.scan,s->key)) return 0;
    yw_pair.scan=(struct yw_key){0};
    return 1;
}
