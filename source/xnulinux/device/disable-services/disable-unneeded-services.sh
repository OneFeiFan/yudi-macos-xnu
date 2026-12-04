#!/bin/sh
# Disable services that hang or churn in the xnulinux VM:
#  - no audio device: AirPlayXPCHelper exits 1, ControlCenter's sync query then hangs
#  - no hardware accent color: AppKit's MobileGestalt query stalls app launches
#  - validation VM does not need photo analysis, Spotlight indexing or asset downloads
# Idempotent. launchctl disable persists across reboots.
UID_A=$(id -u admin 2>/dev/null || echo 501)

# AirPlay: helper exits 1 (CoreAudio 4099), ControlCenter hangs on its XPC reply.
launchctl disable system/com.apple.AirPlayXPCHelper
launchctl bootout system/com.apple.AirPlayXPCHelper 2>/dev/null
launchctl disable gui/$UID_A/com.apple.AirPlayUIAgent 2>/dev/null
launchctl bootout gui/$UID_A/com.apple.AirPlayUIAgent 2>/dev/null

# ControlCenter: hangs in the MobileGestalt hardware-accent query, watchdog kills it every ~6-20 s.
launchctl disable gui/$UID_A/com.apple.controlcenter 2>/dev/null
launchctl bootout gui/$UID_A/com.apple.controlcenter 2>/dev/null

# Photo / media analysis daemons: crash loops and background CPU.
for s in com.apple.mediaanalysisd com.apple.photoanalysisd com.apple.photolibraryd; do
  launchctl disable gui/$UID_A/$s 2>/dev/null
  launchctl bootout gui/$UID_A/$s 2>/dev/null
done

# Spotlight indexing churn, including the crashing updater.
mdutil -a -i off >/dev/null 2>&1
for s in com.apple.spotlightknowledged com.apple.spotlightknowledged.updater com.apple.spotlightknowledged.importer; do
  launchctl disable gui/$UID_A/$s 2>/dev/null
  launchctl bootout gui/$UID_A/$s 2>/dev/null
done

# Mobile asset downloads (no OS asset fetches wanted in the validation VM).
launchctl disable system/com.apple.mobileassetd 2>/dev/null
launchctl bootout system/com.apple.mobileassetd 2>/dev/null

# Siri knowledge (crash loop seen in the guest log).
launchctl disable system/com.apple.siriknowledged 2>/dev/null
launchctl disable gui/$UID_A/com.apple.siriknowledged 2>/dev/null

killall ControlCenter mediaanalysisd photoanalysisd mobileassetd AirPlayUIAgent 2>/dev/null
echo DISABLE_APPLIED
