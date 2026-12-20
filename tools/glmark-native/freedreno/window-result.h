// SPDX-License-Identifier: GPL-3.0-or-later
#pragma once
#include <string_view>

// A successfully created hardware context can still switch to software on one draw.
inline bool fallbackReported(std::string_view log) {
    return log.find("Fallback to SW ") != std::string_view::npos ||
           log.find("FALLBACK (") != std::string_view::npos ||
           log.find("Apple Software Renderer") != std::string_view::npos;
}
