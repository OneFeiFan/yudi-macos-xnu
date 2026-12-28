// SPDX-License-Identifier: MIT
// arm64e XNU. Call on the controller's workloop, with heap-owned query
// storage. A pending response is a request to return to the event loop.
// Always issue YW_END on completion, cancellation, timeout or stop.
#include <linux64/linux64.h>
#include "scan-client.h"
extern "C" unsigned yudi_wifi_radio(struct yw_radio *out)
{
    if (!out) return YW_ERROR;
    *out = {};
    if (!linux64_hook) return YW_ERROR;
    struct yw_radio_query q = {YW_RADIO_ABI, YW_ERROR, {}};
    struct linux64_buf_req req = {&q, sizeof(q), 0};
    linux64_call2(static_cast<enum linux64_call>(YUDI_LINUX64_WIFI),
                  reinterpret_cast<unsigned long>(&req), YW_SCAN_ABI);
    if (req.result != YW_RADIO_ABI || q.abi != YW_RADIO_ABI) return YW_ERROR;
    if (q.status == YW_STALE || q.status == YW_BUSY) return q.status;
    if (q.status != YW_READY || !yw_radio_valid(&q.value)) return YW_ERROR;
    *out = q.value;
    return YW_READY;
}

extern "C" unsigned yudi_wifi_station(struct yw_station *station, struct yw_radio *radio)
{
    if (station) *station = {};
    if (radio) *radio = {};
    if (!station || !radio || !linux64_hook) return YW_ERROR;
    struct yw_station_query q = {{YW_STATION_ABI, YW_ERROR, {}}, {}};
    struct linux64_buf_req req = {&q, sizeof(q), 0};
    linux64_call2(static_cast<enum linux64_call>(YUDI_LINUX64_WIFI),
                  reinterpret_cast<unsigned long>(&req), YW_SCAN_ABI);
    if (req.result != YW_STATION_ABI || q.radio.abi != YW_STATION_ABI) return YW_ERROR;
    if (q.radio.status == YW_STALE || q.radio.status == YW_BUSY) return q.radio.status;
    if (q.radio.status != YW_READY || !yw_radio_valid(&q.radio.value) ||
        !(q.radio.value.flags & YW_RADIO_ON) || !yw_station_valid(&q.station)) return YW_ERROR;
    *station = q.station;
    *radio = q.radio.value;
    return YW_READY;
}

extern "C" unsigned yudi_wifi_query(struct yw_query *query, unsigned op, unsigned index);

extern "C" unsigned yudi_wifi_query(struct yw_query *query, unsigned op, unsigned index)
{
    if (!query || !linux64_hook || op < YW_BEGIN || op > YW_JOIN || index >= YW_SCAN_MAX)
        return YW_ERROR;
    struct linux64_buf_req req = {query, sizeof(*query), 0};
    query->operation = op;
    query->index = index;
    query->status = YW_ERROR;
    query->count = 0;
    linux64_call2(static_cast<enum linux64_call>(YUDI_LINUX64_WIFI),
                  reinterpret_cast<unsigned long>(&req), YW_SCAN_ABI);
    if (req.result != YW_SCAN_ABI || query->status < YW_READY || query->status > YW_STALE)
        return YW_ERROR;
    if (op == YW_GET && query->status == YW_READY) {
        if (query->count > YW_SCAN_MAX || (query->count && (index >= query->count ||
            !yw_valid(&query->record))) || (index && !query->count)) return YW_ERROR;
    }
    return query->status;
}
