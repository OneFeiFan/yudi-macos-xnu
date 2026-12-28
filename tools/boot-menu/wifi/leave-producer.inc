// SPDX-License-Identifier: MIT
// Use the REC control file only during one eloop turn. A write can be
// retried; a disconnect never is. A different JOIN revokes our grant.
static int yw_depart_turn(struct wpa_global *global)
{
    struct yw_depart q;
    int fd=yw_device(O_RDWR);
    if (fd<0) return 0;
    if (read(fd,&q,sizeof q)!=sizeof q || q.abi!=YW_DEPART_ABI || q.status!=YW_PENDING) {
        close(fd);
        return 0;
    }
    struct wpa_supplicant *sta=wpa_supplicant_get_iface(global,"wlan0");
    q.status=yw_disconnect_once(sta,&q);
    if (q.status!=YW_PENDING) {
        int done=write(fd,&q,sizeof q)==sizeof q;
        if (done && yw_depart_same(&q,&yw_owner.grant)) memset(&yw_owner,0,sizeof yw_owner);
    }
    close(fd);
    return 1;
}
