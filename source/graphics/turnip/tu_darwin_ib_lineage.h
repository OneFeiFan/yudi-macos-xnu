/* SPDX-License-Identifier: MIT */
#ifndef TU_DARWIN_IB_LINEAGE_H
#define TU_DARWIN_IB_LINEAGE_H

struct tu_bo;
struct tu_cs_entry;

enum class dwc_ib_source { grow, substream };

#ifdef TU_HAS_DARWIN
void tu_darwin_ib_note_record(const struct tu_cs_entry &entry, dwc_ib_source source);
void tu_darwin_ib_note_reset(const struct tu_bo *bo);
#else
static inline void tu_darwin_ib_note_record(const struct tu_cs_entry &, dwc_ib_source) {}
static inline void tu_darwin_ib_note_reset(const struct tu_bo *) {}
#endif

#endif
