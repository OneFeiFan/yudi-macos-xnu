// SPDX-License-Identifier: GPL-3.0-or-later
// Called under yudi_wifi_menu::guard. Names stay in this GUI instance.
struct Ordered {
    bool active=false,unmatched=false;
    std::string first,address;
};
static Ordered ordered;
// If a committed handoff is subsequently cancelled, do not silently launch
// an ordinary session. Reset only after YudiRecoveryHost returns to the GUI.
static bool require_switch=false;
static bool in_switch() {
    return PageManager::GetCurrentPage()=="yudi_switch_review";
}
static bool desktop_ready() {
    return yudi::run_command("/system/bin/yudi-recovery.sh","switch-check",nullptr);
}
static bool switch_command(bool check,int *code) {
    if (!require_switch) return yudi::recovery_command(check,code);
    return check ? yudi::recovery_command(true,code) :
        yudi::run_command("/system/bin/yudi-recovery.sh","switch-run",nullptr,code);
}
