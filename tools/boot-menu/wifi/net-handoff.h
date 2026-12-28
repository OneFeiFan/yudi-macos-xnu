// SPDX-License-Identifier: MIT
#pragma once
// Only the paired disposable KC may provide this entry point. The token
// names one lease on this XnuEthernet instance, not the wlan0 epoch.
enum class yw_route { borrow, renew, giveBack, send, receive };
OSObject *yw_copy_route();
IOReturn yw_wifi_route(OSObject *service, yw_route op, UInt64 &token,
                       unsigned char *frame = nullptr, unsigned *bytes = nullptr);
