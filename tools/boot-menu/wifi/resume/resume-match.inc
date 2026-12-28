// SPDX-License-Identifier: MIT
// Runs only on XnuEthernet's existing RX thread, after endPoll. No driver
// locks held across IOResources, termination, or a call to the radio owner.
void YwMatchWatch::close(IOService *ethernet)
{
    auto *hub = IOService::getResourceService();
    if (hub && hub->getProperty("YudiXnu0Gate") == ethernet)
        hub->removeProperty("YudiXnu0Gate");
}

void YwMatchWatch::poll(IOService *ethernet)
{
    UInt64 now = mach_continuous_time();
    if (now < next || ethernet->isInactive()) return;
    if (!second) clock_interval_to_absolutetime_interval(1, kSecondScale, &second);
    if (second < 4) return;
    next = now + second/4;
    yw_station station{};
    yw_radio radio{};
    unsigned rc = yudi_wifi_station(&station, &radio);
    if (rc != YW_READY || !(radio.flags & YW_RADIO_ON) || !yw_station_valid(&station)) {
        // A producer may briefly return BUSY between issuing and committing
        // one status. It never proves that a prior client should be removed.
        confirmed = false;
        if (rc != YW_BUSY) next = now + second;
        return;
    }
    if (!yw_same_station(&observed, &station)) {
        confirmed = false;
        attempts = 0;
        observed = station;
    }
    auto *hub = IOService::getResourceService();
    if (!hub || hub->isInactive()) return;
    // A retained category lookup, not a cached station or an untyped cast.
    // Another driver in the category, or a manually started instance, owns
    // its own lifetime. Neither may be terminated by the Ethernet worker.
    auto *category = OSSymbol::withCString("YudiWifiAbi");
    if (!category) return;
    IOService *client = hub->copyClientWithCategory(category);
    category->release();
    if (client) {
        auto *radioClient = OSDynamicCast(YudiWifiAbi,client);
        bool ready = false;
        bool current = radioClient && !client->isInactive() &&
                       radioClient->matchesRadio(station, ready);
        if (current) {
            attempts = 0;
            next = now + second*2;
        } else if (ready && confirmed && attempts < 4 && !ethernet->isInactive() &&
                   hub->getProperty("YudiXnu0Gate")==ethernet) {
            // A station is immutable. A fresh R2 generation must not pick
            // up the previous WCL request, queue owner, grant or lease.
            next = now + (second/4 << attempts++);
            if (client->terminate()) attempts = 0;
        }
        client->release();
    } else if (attempts < 4 && !ethernet->isInactive()) {
        OSObject *existing = hub->getProperty("YudiXnu0Gate");
        if (!existing || existing == ethernet) {
            next = now + (second/4 << attempts++);
            IOService::publishResource("YudiXnu0Gate", ethernet);
        }
    } else {
        next = now + second*2;
    }
    confirmed = true;
}
