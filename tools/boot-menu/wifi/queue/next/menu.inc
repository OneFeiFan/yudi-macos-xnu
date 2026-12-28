// SPDX-License-Identifier: MIT
// Private, zero-initialized part of the station's Session. Only the existing
// station workloop reads or updates it. Nothing here grants REC permission.
struct YwMenu {
    yw_target rows[YW_SCAN_MAX];
    unsigned count;

    void clear() { __builtin_memset(this,0,sizeof(*this)); }

    void record(const yw_bss &b, unsigned bytes)
    {
        if (count>=YW_SCAN_MAX) return;
        yw_target &row=rows[count++];
        // Even a filtered record counts for duplicate BSSID rejection. Do
        // not save its name, elements, signal data, or the raw WCL request.
        __builtin_memcpy(row.addr,b.addr,sizeof row.addr);
        if (!bytes || !b.update || !b.name_len || b.name_len>sizeof row.name ||
            !yw_menu_open(&b)) return;
        row.len=b.name_len;
        __builtin_memcpy(row.name,b.name,b.name_len);
    }

    bool permits(const yw_target &target, unsigned expected) const
    {
        if (!yw_target_ok(&target) || !count || count!=expected || count>YW_SCAN_MAX)
            return false;
        bool found=false;
        for (unsigned i=0;i<count;++i) {
            const yw_target &row=rows[i];
            if (__builtin_memcmp(row.addr,target.addr,sizeof row.addr)) continue;
            if (found || row.len!=target.len ||
                __builtin_memcmp(row.name,target.name,target.len)) return false;
            found=true;
        }
        return found;
    }
};
static_assert(sizeof(YwMenu)==4996, "bounded station state");
