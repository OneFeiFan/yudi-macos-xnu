// SPDX-License-Identifier: GPL-2.0-or-later
#pragma once
// Optional claim, never an allocation. A successful empty reply has token
// zero and no ranges. All malformed requests and actual failures keep errno.
#define XR_SURFACE_MAP 0x594d325800000000ULL
