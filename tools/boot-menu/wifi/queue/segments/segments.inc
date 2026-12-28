// SPDX-License-Identifier: MIT
// WCL may split one discovery into consecutive channel sets. REC always
// returns a complete bank. Reconcile visibility only, never reuse a bank,
// permit, request ID, hidden row, or an AP's previous security parameters.
struct YwSegments {
    YwMenu batch[2];
    unsigned update[YW_SCAN_MAX];
    unsigned newest[2], active, emitted;
    bool excluded[YW_SCAN_MAX];
    __UINT64_TYPE__ previousTime;

    void clear() { __builtin_memset(this,0,sizeof(*this)); }

    void begin(__UINT64_TYPE__ when)
    {
        // Only actually published rows can survive ONE boundary.
        if (!when) { clear(); return; }
        YwMenu &old=batch[active];
        for (unsigned i=0;i<old.count;++i)
            if (excluded[i]) old.rows[i].len=0;
        previousTime=when;
        active^=1;
        batch[active].clear();
        newest[active]=emitted=0;
    }

    void record(const yw_bss &b, unsigned bytes, const yw_filter &filter, yw_message &message)
    {
        auto &menu=batch[active];
        unsigned i=menu.count;
        if (i>=YW_SCAN_MAX) return;
        update[i]=b.update;
        if (b.update>newest[active]) newest[active]=b.update;
        excluded[i]=false;
        if (bytes) ++emitted;
        const unsigned ch=yw_channel(b.mhz);
        if (!bytes && previousTime && filter.limited && ch && !filter.channels[ch]) {
            // Reuse the unsent event buffer. Test every OTHER WCL filter,
            // including SSID, directed scan address, IE bounds and syntax.
            yw_filter same=filter;
            same.limited=0;
            if (yw_beacon(&same,&b,&message)) {
                yw_target t{};
                __builtin_memcpy(t.addr,b.addr,6);
                t.len=b.name_len;
                __builtin_memcpy(t.name,b.name,t.len);
                auto &old=batch[active^1];
                if (old.permits(t,old.count)) excluded[i]=true;
            }
        }
        menu.record(b,bytes || excluded[i]);
    }

    __UINT64_TYPE__ visible(const yw_target &t,unsigned total,__UINT64_TYPE__ when) const
    {
        auto &menu=batch[active];
        if (!when || !menu.permits(t,total)) return 0;
        for (unsigned i=0;i<menu.count;++i) {
            if (__builtin_memcmp(t.addr,menu.rows[i].addr,6)) continue;
            if (!excluded[i]) return when;
            // The same open AP must have advanced in the most recent
            // supplicant update, not merely remained in its cache.
            const unsigned stamp=update[i];
            return previousTime && previousTime<=when &&
                   stamp==newest[active] && stamp>newest[active^1] ? previousTime : 0;
        }
        return 0;
    }
};
static_assert(sizeof(YwSegments)<12*1024,"bounded station scan cache");
