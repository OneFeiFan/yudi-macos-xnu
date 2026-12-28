// SPDX-License-Identifier: MIT
#pragma once
// 26B123 only. Loaded by the disposable offline pair, never the boot kit.
// The queue provider owns the live Skywalk objects and all callback
// storage via holder. Do not invent the unreviewed RegistrationInfo fields.
#include "scan-client.h"
#ifndef YUDI_WIFI_LIFECYCLE_REPLAY
#include <IOKit/IOTypes.h>
#endif
class OSObject;
class IOSkywalkPacketQueue;
class IOSkywalkPacketBufferPool;
class YudiWifiAbi;
enum apple80211_wme_ac : unsigned int;
enum { YW_REG_BYTES = 0x130, YW_REG_MAC = 0x108, YW_FRAME_BYTES = 1514 };
struct yw_queues {
    OSObject *holder;
    IOSkywalkPacketQueue *submit, *txComplete, *rxComplete;
    IOSkywalkPacketBufferPool *txPool, *rxPool;
    yw_station station;
    alignas(8) unsigned char registration[YW_REG_BYTES];
};
enum class yw_io {
    bind, unbind, check, transmit, receive,
#ifdef YUDI_WIFI_HANDOFF
    borrow, renew, giveBack,
#ifdef YUDI_WIFI_SKYWALK
    match, provision, current, pump, // internal provider. Use the returned attachment for all other operations.
#endif
#endif
};
struct yw_transfer {
    yw_io op;
    const yw_queues *queues; // bind only
    OSObject *owner; // must stay retained throughout a callback
    yw_key generation;
    UInt64 serial;   // returned by bind, required thereafter
    unsigned char *bytes;
    unsigned count; // receive: capacity on entry, valid bytes on return
#ifdef YUDI_WIFI_HANDOFF
    UInt64 lease = 0; // one explicit Ethernet handoff, not a registration ID
#endif
};
// Synchronous call. Caller holds the controller and owner alive through
// return. Quiesce callbacks and unbind before terminating the provider.
// A failed unbind retains the queues, denies transfers and can be retried.
IOReturn yudi_wifi_transfer(YudiWifiAbi *, yw_transfer *);
