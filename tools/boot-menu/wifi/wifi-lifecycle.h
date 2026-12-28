// SPDX-License-Identifier: MIT
#pragma once

class IOService;
class YudiWifiAbi;

// Offline probe only. No automatic matching. The only identity source is
// the live wlan0 station via the optional R2 extension of host call 832.
// Start and terminate on the provider's control thread, not a timer callback.
// The return is an owned handle, not evidence that CoreWLAN matched.
YudiWifiAbi *yudi_wifi_start_radio(IOService *provider);
// Asynchronous IOService termination. A rejected request retains ownership.
bool yudi_wifi_terminate_radio(YudiWifiAbi *&controller);
