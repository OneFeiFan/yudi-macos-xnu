// SPDX-License-Identifier: GPL-3.0-or-later
static bool choose_switch(const std::string &arg,bool &launch) {
    Lock lock(guard);
    launch=false;
    if (!ordered.active || phase!=Phase::ready || expired() || motion.linked ||
        require_both || require_switch) { discard();return false; }
    if (!shown) return false;
    auto &item=yudi_approve::current();
    if (arg=="switch_previous" || arg=="switch_next") {
        if (!(arg=="switch_next" ? item.next() : item.previous())) {
            discard();return false;
        }
    } else if (arg=="switch_confirm") {
        if (ordered.first.empty()) {
            ordered.first=item.label();
            ordered.address=item.detail();
            if (ordered.first.empty() || ordered.address.empty() ||
                !item.confirmFirst() || item.committed) { discard();return false; }
            // Never advance the cursor or grant B on a repeated gesture.
        } else {
            if (ordered.address==item.detail()) return false;
            if (!item.confirmSecond() || !item.committed) { discard();return false; }
            phase=Phase::confirmed;
            launch=require_switch=true;
        }
    } else { discard();return false; }
    reset_frame();
    return true;
}
