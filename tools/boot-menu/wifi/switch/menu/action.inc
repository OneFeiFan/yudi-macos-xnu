// SPDX-License-Identifier: GPL-3.0-or-later
    if (yudi_wifi_menu::in_switch() || arg.compare(0,7,"switch_")==0) {
        auto abandon=[]() {
            yudi_wifi_cancel();
            return 1;
        };
        auto &file=yudi_pick::current();
        if (simulate || !yudi_main || yudi_requested || !host.ready() ||
            !yudi_wifi_menu::local() || file.first || file.committed || file.visible())
            return abandon();
        if (arg=="switch_scan") {
            // The reboot overlay has already dismissed itself.
            if (yudi_wifi_page() || !yudi_wifi_menu::begin(true))
                return abandon();
            gui_changePage("yudi_switch_review");
            if (!yudi_wifi_menu::in_switch()) return abandon();
            return 0;
        }
        if (!yudi_wifi_menu::in_switch()) return abandon();
        bool launch=false;
        if (!yudi_wifi_menu::choose_switch(arg,launch)) return 1;
        if (!launch) return 0;
        gr_color(0,0,0,255);
        gr_fill(0,0,gr_fb_width(),gr_fb_height());
        gr_flip();
        yudi_requested=true;
        DataManager::SetValue("tw_gui_done",1);
        return 0;
    }
