// SPDX-License-Identifier: MIT
// A click in the macOS Wi-Fi menu is the user's decision. It becomes one
// temporary profile, pinned to the chosen access point, that is gone again
// when the link ends. Nothing is saved here: macOS keeps its own keychain.
// Keys stay in this process. Names and keys never enter a log or a script.
#include "common/ieee802_11_defs.h"
#include "common/wpa_common.h"
#include "../bss.h"
static struct {
    int profile,id,retire,admitted;
    struct yw_target ap;
    struct yw_station station;
} yw_once;

static struct wpa_ssid *yw_dedicated(struct wpa_supplicant *sta)
{
    if (!yw_once.profile || !sta || !sta->conf) return NULL;
    struct wpa_ssid *p=wpa_config_get_network(sta->conf,yw_once.id);
    return p && yw_profile(p,&yw_once.ap) ? p : NULL;
}

static void yw_lose_selection(struct wpa_supplicant *sta)
{
    if (!yw_once.profile) return;
    yw_once.retire=1;
    // A radio event may be reentrant. Prevent a reconnect immediately and
    // free the object only on the next outer eloop turn.
    struct wpa_ssid *p=yw_dedicated(sta);
    if (p && sta->current_ssid!=p) p->disabled=1;
}

static void yw_reap_selection(struct wpa_supplicant *sta)
{
    if (!yw_once.profile || !yw_once.retire || !sta || !sta->conf) return;
    struct wpa_ssid *p=yw_dedicated(sta);
    if (p) {
        if (!p->disabled) wpa_supplicant_disable_network(sta,p);
        if (yw_dedicated(sta) && wpa_supplicant_remove_network(sta,yw_once.id)<0) return;
    }
    yw_once.profile=yw_once.admitted=yw_once.retire=0;
}

static void yw_native_radio(struct wpa_supplicant *sta)
{
    if (yw_once.profile && (!yw_station_valid(&reported) || !sta || sta->interface_removed ||
        !yw_same_station(&reported,&yw_once.station) ||
        (yw_once.admitted && !yw_current_owner(sta)))) yw_lose_selection(sta);
}

// The access point has already said no. Report it now instead of retrying
// the same key until the deadline.
static int yw_native_rejected(struct wpa_supplicant *sta)
{
    const struct wpa_ssid *p=yw_dedicated(sta);
    return p && !yw_once.admitted && p->auth_failures;
}

// At most six turns of 500 ms for one request.
static int yw_native_wait(const struct yw_key *key)
{
    static struct yw_key last;
    static unsigned turns;
    if (!yw_same(last,*key)) { last=*key; turns=0; }
    return turns++<6;
}

// READY with a key, STALE for an open network, ERROR if the job has gone.
static unsigned yw_native_secret(const struct yw_job *job,struct yw_secret *out)
{
    for (int i=0;i<20;i++) {
        memset(out,0,sizeof *out);
        int fd=yw_device(O_RDONLY);
        if (fd<0) return YW_ERROR;
        ssize_t n=read(fd,out,sizeof *out);
        int e=errno;
        close(fd);
        if (n==sizeof *out && out->abi==YW_SECRET_ABI && yw_same(out->key,job->key) &&
            out->value.kind!=YW_SEC_OPEN && yw_credential_ok(&out->value)) return YW_READY;
        if (n<0 && e==ENODATA) return YW_STALE;
        if (n>=0 || e!=EAGAIN) return YW_ERROR;
        os_sleep(0,200);
    }
    return YW_ERROR;
}

// What this access point offers decides, not what the guest claims. WPA2 is
// preferred on mixed networks because it needs no SAE support in the driver.
static const char *yw_native_akm(const struct wpa_bss *bss,const struct yw_credential *c,const char **pmf)
{
    const u8 *rsn=wpa_bss_get_ie(bss,WLAN_EID_RSN);
    struct wpa_ie_data d;
    if (c->kind==YW_SEC_OPEN)
        return rsn || wpa_bss_get_vendor_ie(bss,WPA_IE_VENDOR_TYPE) || bss->caps&IEEE80211_CAP_PRIVACY ? NULL : "NONE";
    if (!rsn || wpa_parse_wpa_ie_rsn(rsn,2+rsn[1],&d)) return NULL;
    if (d.key_mgmt&(WPA_KEY_MGMT_PSK|WPA_KEY_MGMT_PSK_SHA256) && (c->kind==YW_SEC_PMK || c->len<64)) {
        *pmf="1";
        return "WPA-PSK WPA-PSK-SHA256";
    }
    if (d.key_mgmt&WPA_KEY_MGMT_SAE && c->kind==YW_SEC_PASS) {
        *pmf="2";
        return "SAE";
    }
    return NULL;
}

static int yw_native_fill(struct wpa_ssid *p,const struct yw_target *t,const struct yw_credential *c,
                          const char *akm,const char *pmf)
{
    char ap[18],name[2*32+1],key[2*YW_SEC_MAX+3];
    snprintf(ap,sizeof ap,MACSTR,MAC2STR(t->addr));
    wpa_snprintf_hex(name,sizeof name,t->name,t->len);
    if (p->disabled!=1 || wpa_config_set(p,"ssid",name,0)<0 || wpa_config_set(p,"bssid",ap,0)<0 ||
        wpa_config_set(p,"key_mgmt",akm,0)<0 || wpa_config_set(p,"id_str","\"yudi-native\"",0)<0) return 0;
    if (c->kind==YW_SEC_OPEN) return 1;
    if (c->kind==YW_SEC_PMK) wpa_snprintf_hex(key,sizeof key,c->data,c->len);
    else snprintf(key,sizeof key,"\"%.*s\"",(int)c->len,(const char *)c->data);
    int ok=wpa_config_set(p,"proto","RSN",0)>=0 && wpa_config_set(p,"ieee80211w",pmf,0)>=0 &&
           wpa_config_set(p,!strcmp(akm,"SAE") ? "sae_password" : "psk",key,0)>=0;
    forced_memzero(key,sizeof key);
    if (ok && p->passphrase) wpa_config_update_psk(p);
    return ok;
}

static int yw_native_join(struct wpa_supplicant *sta,const struct yw_job *job)
{
    struct yw_secret secret;
    const char *akm=NULL,*pmf="0";
    struct wpa_ssid *p=NULL;
    int ok=0;
    if (yw_native_secret(job,&secret)==YW_ERROR) goto out;
    if (!sta || !sta->conf || !sta->drv_priv || sta->interface_removed || sta->current_ssid ||
        !yw_target_ok(&job->target) || !yw_station_valid(&reported) ||
        reported.generation.boot!=job->key.boot || memcmp(sta->own_addr,reported.addr,6)) goto out;
    // Never replace, disable or remove an independently managed profile.
    for (struct wpa_ssid *s=sta->conf->ssid;s;s=s->next) if (!s->disabled) goto out;
    const struct wpa_bss *bss=wpa_bss_get(sta,job->target.addr,job->target.name,job->target.len);
    if (!bss || !(akm=yw_native_akm(bss,&secret.value,&pmf))) {
        wpa_printf(MSG_INFO,"yudi: join refused, %s",bss ? "unsupported security" : "access point is gone");
        goto out;
    }
    if (!(p=wpa_supplicant_add_network(sta))) goto out;
    p->temporary=1;
    if (!yw_native_fill(p,&job->target,&secret.value,akm,pmf) || !yw_profile(p,&job->target)) {
        wpa_supplicant_remove_network(sta,p->id);
        goto out;
    }
    yw_once.profile=1;
    yw_once.id=p->id;
    yw_once.ap=job->target;
    yw_once.station=reported;
    ok=1;
out:
    forced_memzero(&secret,sizeof secret);
    return ok;
}
