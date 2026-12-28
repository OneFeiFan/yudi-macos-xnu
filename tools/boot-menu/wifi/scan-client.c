// SPDX-License-Identifier: MIT
#include "scan-client.h"

unsigned yudi_wifi_begin(struct yw_client *s)
{
    if (s->active) return YW_BUSY;
    unsigned r = yudi_wifi_query(&s->request, YW_BEGIN, 0);
    s->active = r == YW_PENDING;
    s->next = s->total = 0;
    return r;
}

unsigned yudi_wifi_join(struct yw_client *s, const struct yw_target *t)
{
    if (!yw_target_ok(t)) return YW_ERROR;
    if (s->active) return YW_BUSY;
    __builtin_memset(&s->request.record, 0, sizeof s->request.record);
    s->request.record.name_len = t->len;
    __builtin_memcpy(s->request.record.name, t->name, t->len);
    __builtin_memcpy(s->request.record.addr, t->addr, 6);
    unsigned r = yudi_wifi_query(&s->request, YW_JOIN, 0);
    s->active = r == YW_PENDING;
    s->next = s->total = 0;
    return r;
}

unsigned yudi_wifi_next(struct yw_client *s)
{
    if (!s->active) return YW_STALE;
    if (s->next && s->next >= s->total) return YW_STALE;
    unsigned r = yudi_wifi_query(&s->request, YW_GET, s->next);
    if (r == YW_READY) {
        if (s->next && s->total != s->request.count) return YW_ERROR;
        s->total = s->request.count;
        if (s->total) s->next++;
    }
    return r;
}

unsigned yudi_wifi_stop(struct yw_client *s)
{
    if (!s->active) return YW_STALE;
    unsigned r = yudi_wifi_query(&s->request, YW_END, 0);
    if (r != YW_BUSY) s->active = 0;
    return r;
}
