// SPDX-License-Identifier: GPL-3.0-or-later
std::string yudi_switch_text(const std::string &field) {
    using namespace yudi_wifi_menu;
    const bool safe=in_switch() && local();
    Lock lock(guard);
    if (!safe || expired()) discard();
    if (!ordered.active) return {};
    if (phase==Phase::empty && field=="YUDI_SWITCH_FIRST")
        return ordered.unmatched ? "需要配套的桌面确认版，不能授权" : "需要两个不同的开放热点";
    if (phase!=Phase::ready) return {};
    const bool first=ordered.first.empty();
    if (field=="YUDI_SWITCH_FIRST") {
        painted|=32u;
        return first ? "先选择第一个热点 A" : "已选 A  "+ordered.first;
    }
    if (field=="YUDI_SWITCH_ADDRESS") {
        painted|=64u;
        return first ? "两个热点都需在桌面单独确认" : ordered.address;
    }
    if (field=="YUDI_SWITCH_DECISION") {
        painted|=128u;
        if (first) return "滑动确认 A，下一步选 B";
        if (ordered.address==yudi_approve::current().detail()) return "请翻页选择地址不同的 B";
        return "滑动确认 B 并启动 macOS";
    }
    return {};
}
