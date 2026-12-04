# SPDX-License-Identifier: MIT
import os, plistlib, sys

D = sys.argv[1]
DISABLE = ("com.apple.watchdogd com.apple.iomfb_bics_daemon com.apple.audiomxd "
           "com.apple.audio.coreaudiod com.apple.PerfPowerServices "
           "com.apple.PerfPowerServicesExtended com.apple.oahd com.apple.oahd-root-helper").split()

shell = {"Label": "xnulinux.shell", "ProgramArguments": ["/bin/bash", "-i"], "RunAtLoad": True,
         "StandardInPath": "/dev/console", "StandardOutPath": "/dev/console",
         "StandardErrorPath": "/dev/console",
         "EnvironmentVariables": {"HOME": "/var/root", "LOGNAME": "root", "USER": "root",
                                  "SHELL": "/bin/bash", "TERM": "dumb",
                                  "PATH": "/bin:/usr/bin:/sbin:/usr/sbin", "PS1": "xnulinux# "}}
p = D + "/Library/LaunchDaemons/xnulinux.shell.plist"
with open(p, "wb") as f:
    plistlib.dump(shell, f)
os.chown(p, 0, 0); os.chmod(p, 0o644)

awake = {"Label": "xnulinux.awake", "RunAtLoad": True,
         "ProgramArguments": ["/usr/bin/pmset", "-a", "displaysleep", "0", "sleep", "0", "disksleep", "0"]}
p = D + "/Library/LaunchDaemons/xnulinux.awake.plist"
with open(p, "wb") as f:
    plistlib.dump(awake, f)
os.chown(p, 0, 0); os.chmod(p, 0o644)

nosaver = {"Label": "xnulinux.nosaver", "RunAtLoad": True, "LimitLoadToSessionType": "Aqua",
           "ProgramArguments": ["/usr/bin/defaults", "-currentHost", "write",
                                "com.apple.screensaver", "idleTime", "-int", "0"]}
os.makedirs(D + "/Library/LaunchAgents", exist_ok=True)
p = D + "/Library/LaunchAgents/xnulinux.nosaver.plist"
with open(p, "wb") as f:
    plistlib.dump(nosaver, f)
os.chown(p, 0, 0); os.chmod(p, 0o644)

p = D + "/private/var/db/com.apple.xpc.launchd/disabled.plist"
os.makedirs(os.path.dirname(p), exist_ok=True)
if os.path.exists(p):
    with open(p, "rb") as f:
        disabled = plistlib.load(f)
else:
    disabled = {}
disabled.update({label: True for label in DISABLE})
with open(p, "wb") as f:
    plistlib.dump(disabled, f)
os.chown(p, 0, 0); os.chmod(p, 0o644)

p = D + "/private/etc/sysctl.conf"
with open(p, "w") as f:
    f.write("kern.memorystatus_highwater_enabled=0\n")
os.chown(p, 0, 0); os.chmod(p, 0o644)

p = D + "/Library/Preferences/com.apple.keyboardtype.plist"
with open(p, "wb") as f:
    plistlib.dump({"keyboardtype": {"22529-4617-0": 40}}, f)
os.chown(p, 0, 0); os.chmod(p, 0o644)

print("prep done: %d daemons disabled" % len(disabled))
