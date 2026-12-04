#!/system/bin/sh
# SPDX-License-Identifier: GPL-3.0
# kill stale Anland/Plasma session processes from the old mount namespace
pkill -9 -f 'kwin_wayland|vkmark|plasmashell|startplasma|kdeinit' 2>/dev/null
sleep 1
echo STALE_SESSION_KILLED
