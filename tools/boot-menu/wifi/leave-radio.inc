// SPDX-License-Identifier: MIT
// Called only by the supplicant eloop. No borrowed pointer survives a
// callback. Only a previously disabled, explicitly opted-in open profile
// can become guest-owned. Never disable a preexisting host connection.
#include "leave-slot.h"
static struct {
    struct yw_depart grant;
    struct yw_target target;
    int id, owned, sent;
} yw_owner;

static int yw_profile(const struct wpa_ssid *p,const struct yw_target *t)
{
    return p && p->id_str && !strcmp(p->id_str,"yudi-optin") &&
           p->key_mgmt==WPA_KEY_MGMT_NONE && p->bssid_set &&
           p->ssid && p->ssid_len==t->len && !memcmp(p->ssid,t->name,t->len) &&
           !memcmp(p->bssid,t->addr,6);
}

static void yw_prepare_owner(struct wpa_supplicant *sta,const struct yw_job *job)
{
    const struct wpa_ssid *candidate = NULL;
    memset(&yw_owner,0,sizeof yw_owner);
    if (!sta || !sta->conf || !yw_target_ok(&job->target) ||
        !yw_station_valid(&reported) || reported.generation.boot!=job->key.boot) return;
    for (const struct wpa_ssid *s=sta->conf->ssid; s; s=s->next) {
        if (!yw_profile(s,&job->target)) continue;
        if (candidate || s->disabled!=1 || s==sta->current_ssid) return;
        candidate=s;
    }
    if (!candidate || !memcmp(sta->bssid,job->target.addr,6)) return;
    yw_owner.id=candidate->id;
    yw_owner.target=job->target;
    yw_owner.grant.join=job->key;
    yw_owner.grant.station=reported;
    yw_owner.grant.abi=YW_DEPART_ABI;
}

static int yw_current_owner(const struct wpa_supplicant *sta)
{
    return sta && sta->drv_priv && !sta->interface_removed &&
           !memcmp(sta->ifname,"wlan0",sizeof("wlan0")) &&
           yw_same_station(&reported,&yw_owner.grant.station) &&
           !memcmp(sta->own_addr,reported.addr,6) && !sta->disconnected &&
           sta->wpa_state==WPA_COMPLETED && sta->current_ssid &&
           sta->current_ssid->id==yw_owner.id && !sta->current_ssid->disabled &&
           yw_profile(sta->current_ssid,&yw_owner.target) &&
           !memcmp(sta->bssid,yw_owner.target.addr,6);
}

static void yw_owner_event(struct wpa_supplicant *sta)
{
    // An external loss or switch revokes the right even when the same AP
    // later returns using the same station address and profile number.
    if (yw_owner.owned && !yw_owner.sent && !yw_current_owner(sta))
        yw_owner.owned=0;
}

static void yw_confirm_owner(struct wpa_supplicant *sta,const struct yw_receipt *ack,int accepted)
{
    if (accepted && ack->status==YW_READY && yw_same(ack->key,yw_owner.grant.join) &&
        yw_current_owner(sta)) yw_owner.owned=1;
    else memset(&yw_owner,0,sizeof yw_owner);
}

static unsigned yw_disconnect_once(struct wpa_supplicant *sta,const struct yw_depart *q)
{
    if (!yw_owner.owned || !yw_depart_same(q,&yw_owner.grant) ||
        !yw_same_station(&q->station,&reported) || !sta || !sta->drv_priv ||
        sta->interface_removed || memcmp(sta->own_addr,reported.addr,6) ||
        memcmp(sta->ifname,"wlan0",sizeof("wlan0"))) return YW_ERROR;
    if (!yw_owner.sent) {
        if (!yw_current_owner(sta)) return YW_ERROR;
        // Set before calling into a potentially reentrant state notification.
        yw_owner.sent=1;
        wpa_supplicant_disable_network(sta,sta->current_ssid);
        return YW_PENDING;
    }
    if (sta->current_ssid && sta->current_ssid->id!=yw_owner.id) return YW_ERROR;
    if (sta->wpa_state!=WPA_DISCONNECTED && sta->wpa_state!=WPA_INACTIVE)
        return YW_PENDING;
    return YW_READY;
}
