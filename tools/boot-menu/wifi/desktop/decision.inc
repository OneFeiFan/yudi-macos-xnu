// SPDX-License-Identifier: MIT
// The station's workloop is the only writer of pending state. Returning
// kIOReturnSuccess to WCL accepts a pending operation, not an association.
#ifndef YUDI_WIFI_LIFECYCLE_REPLAY
IOReturn YudiStationProbe::setProperties(OSObject *properties)
{
    auto *dict=OSDynamicCast(OSDictionary,properties);
    auto *object=dict ? dict->getObject(YD_WRITE) : nullptr;
    if (!object) return IO80211InfraProtocol::setProperties(properties);
    auto *data=OSDynamicCast(OSData,object);
    if (dict->getCount()!=1 || !data || data->getLength()!=sizeof(yd_reply))
        return kIOReturnBadArgument;
    // K27's "foreground" only tests task_is_gpu_denied. It is not proof
    // of a click. Keep REC's separate approval mandatory; never mint one.
    task_t client=current_task();
    if (!client || IOUserClient::clientHasPrivilege(client,"console") ||
        IOUserClient::clientHasPrivilege(client,"consolesession") ||
        IOUserClient::clientHasPrivilege(client,kIOClientPrivilegeForeground))
        return kIOReturnNotPrivileged;
    yd_reply reply{};
    __builtin_memcpy(&reply,data->getBytesNoCopy(),sizeof reply);
    return perform(Action::decision,&reply);
}
#endif

IOReturn YudiStationProbe::offer()
{
    // No AP already owned. Never replace an existing link as a side
    // effect of an unexpected association or a confirmation popup.
    if (!matched || requested || path!=Path::idle || observedLink || netService || !session->cursor.request.key.serial ||
        session->cursor.request.key.boot!=session->identity.generation.boot ||
        !session->scanned || !yw_same(session->lastScan,session->cursor.request.key))
        return kIOReturnNotReady;
    UInt64 second=0;
    clock_interval_to_absolutetime_interval(1,kSecondScale,&second);
    const UInt64 now=mach_continuous_time();
    if (!second || !now || now<session->scanned ||
        now-session->scanned>=30*second || !++session->counter)
        return kIOReturnNotReady;
    session->prompt={now,session->counter,YD_ABI,0};
    session->window=second*YD_SECONDS;
    session->accepted=session->joining=true;
    if (timer->setTimeoutMS(250) || !setProperty(YD_WAIT,&session->prompt,sizeof(yd_ticket))) {
        timer->cancelTimeout();
        session->prompt={};
        session->accepted=session->joining=false;
        watchInterface();
        return kIOReturnError;
    }
    return kIOReturnSuccess;
}

void YudiStationProbe::closePrompt()
{
    session->prompt={};
    timer->cancelTimeout();
    removeProperty(YD_WAIT);
}

IOReturn YudiStationProbe::decide(const yd_reply *reply)
{
    const auto ticket=session->prompt;
    if (!yd_live(ticket) || (reply && !yd_same(reply->ticket,ticket)))
        return kIOReturnNotReady;
    const UInt64 now=mach_continuous_time();
    const UInt64 second=session->window/YD_SECONDS;
    IOReturn rc=kIOReturnNotReady;
    yw_radio r{};
    unsigned state=yw_bound_radio(&session->identity,&r);
    if (!second || now<ticket.issued || now-ticket.issued>=session->window ||
        now<session->scanned || now-session->scanned>=30*second)
        rc=kIOReturnTimeout;
    else if (state!=YW_READY && state!=YW_BUSY) rc=kIOReturnNotReady;
    else if (state==YW_READY && (!(r.flags&YW_RADIO_ON) || r.flags&YW_RADIO_ASSOC))
        rc=kIOReturnNotReady;
    else if (!reply) {
        if (!timer->setTimeoutMS(250)) return kIOReturnSuccess;
        rc=kIOReturnError;
    } else if (reply->action==YD_CANCEL) rc=kIOReturnAborted;
    else if (state==YW_READY && reply->action==YD_CONFIRM &&
             yw_same(session->lastScan,session->cursor.request.key) &&
             reply->length==session->target.len && yw_target_ok(&session->target) &&
             !__builtin_memcmp(reply->name,session->target.name,sizeof reply->name) &&
             !__builtin_memcmp(reply->address,session->target.addr,6)) {
        closePrompt();
        // No target supplied by the caller is used as a new association.
        // Continue the parked WCL request only. The first step rechecks
        // queue, BSD and data ownership. The host makes the final decision.
        rc=submitChoice(true);
        if (rc==kIOReturnSuccess) return rc;
        session->accepted=session->joining=true;
        publishResult(rc);
        return rc;
    }
    closePrompt();
    publishResult(rc);
    return rc==kIOReturnAborted ? kIOReturnSuccess : rc;
}
