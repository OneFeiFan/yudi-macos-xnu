// SPDX-License-Identifier: MIT
// IO80211Family 26B123. This interface only implements infrastructure station mode.
IOReturn YudiStationProbe::getOP_MODE(apple80211_opmode_data *out)
{
    if (!out) return kIOReturnBadArgument;
    if (!session || isInactive()) return kIOReturnNotReady;
    const __UINT32_TYPE__ reply[2] = {1, 1};
    __builtin_memcpy(out, reply, sizeof reply);
    return kIOReturnSuccess;
}

IOReturn YudiStationProbe::getSUPPORTED_CHANNELS(apple80211_sup_channel_data *out)
{
    if (!out) return kIOReturnBadArgument;
    if (!session || isInactive()) return kIOReturnNotReady;
    // Refer to the yudi REC radio profile, not a nearby AP or the associated
    // channel.  Restrict WCL to the reviewed 20 MHz non-DFS subset.  The
    // supplicant still owns scan policy and regulatory enforcement.
    static constexpr unsigned char supported[] = {
        1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13,
        36, 40, 44, 48, 149, 153, 157, 161, 165
    };
    constexpr unsigned header = 8, limit = 400, entrySize = 12, record = 0x12d8;
    static_assert(header + limit * entrySize == 0x12c8 && sizeof supported <= limit,
                  "26B123 channel list and selectors");
    auto *bytes = reinterpret_cast<unsigned char *>(out);
    // The last 16 bytes are the caller's matching selectors. Never silently
    // answer a country-specific request using the default table.
    const auto *selectors = bytes + header + limit * entrySize;
    if (yw_u32(selectors) != 0 && yw_u32(selectors) != 0xffffffffu)
        return kIOReturnUnsupported;
    if (yw_u32(selectors + 4)) return kIOReturnUnsupported;
    for (unsigned i = 8; i < record - header - limit * entrySize; ++i)
        if (selectors[i]) return kIOReturnUnsupported;
    // No 4.8 KiB automatic object on the kernel stack.
    __builtin_memset(bytes, 0, header + limit * entrySize);
    for (unsigned i = 0; i < sizeof supported; ++i) {
        const unsigned ch = supported[i];
        const __UINT32_TYPE__ fields[3] = {1, ch, 0x80u | 2u | (ch <= 13 ? 8u : 16u)};
        __builtin_memcpy(bytes + header + i * entrySize, fields, sizeof fields);
    }
    const __UINT32_TYPE__ head[2] = {1, sizeof supported};
    __builtin_memcpy(bytes, head, sizeof head);
    return kIOReturnSuccess;
}
