// SPDX-License-Identifier: MIT
#pragma once
#include "sys.h"
typedef u32 port;
port io_main(void);
int io_service_get_matching_service_bin(port, const char *, u32, port *);
int io_registry_entry_set_properties(port, const char *, u32, int *);
int io_registry_entry_get_path(port, const char *, char *);
int io_registry_entry_get_property_bytes(port, char *, char *, u32 *);
int io_object_get_class(port, char *);
static int io_err;
static port io_find(const char *cls, const char *extra) {
    static char q[512]; int k = 0; const char *p[] = {"<dict><key>IOProviderClass</key><string>", cls, "</string>", extra, "</dict>"};
    for (int i = 0; i < 5; i++) for (const char *s = p[i]; *s; s++) q[k++] = *s; q[k] = 0;
    port r = 0; int e = io_service_get_matching_service_bin(io_main(), q, k + 1, &r); io_err = e; return e ? 0 : r; }
static int io_set(port s, const char *xml) { int r = -1; int e = io_registry_entry_set_properties(s, xml, len(xml) + 1, &r); return e ? e : r; }
