# SPDX-License-Identifier: MIT
"""Exercise read-accessories.sh offline with synthetic sysfs and mount commands."""
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "tools/boot-menu/read-accessories.sh"


class Accessories(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.env = dict(PATH=str(self.root / "bin") + ":/usr/bin:/bin", FIX=temp.name)
        self.script = SCRIPT.read_text()
        for tree in ("sys", "proc", "dev"):
            self.script = self.script.replace(f"/{tree}/", f"{self.root}/{tree}/")
        self.script = self.script.replace(str(self.root / "dev/null"), "/dev/null")
        self.script = self.script.replace("/tmp/rec-kbd.", f"{self.root}/rec-kbd.")
        self.put("proc/device-tree/soc/i2c@a94000/nanosic@4c/compatible", "nanosic,803\0")
        self.put("proc/self/mountinfo", "private\n")
        self.put("sys/bus/i2c/devices/7-004c/name", "803\n")
        self.fake("getprop", """
case "$1" in
ro.product.device) echo yudi ;;
init.svc.recovery) echo "${REC:-running}" ;;
ro.boot.slot_suffix) echo "${SLOT:-_a}" ;;
*) exit 1 ;;
esac""")
        self.fake("getevent", """
echo "$*" >> "$FIX/queries"
test "$#" = 2 && test "$1" = -lp || exit 1
cat <<'CAPS'
name: PRIVATE
    KEY (0001): KEY_A KEY_B BTN_TOUCH
    ABS (0003): ABS_X : value 17711, min 0, max 28799, fuzz 0, flat 0, resolution 0
                ABS_PRESSURE : value 4321, min 0, max 8191, fuzz 0
                ABS_TILT_X : value -12, min -60, max 60, fuzz 0
                ABS_MISC : value 1, min 0, max 9999, fuzz 0
                ABS_Y : value 120, min 0, max PRIVATE, fuzz 0
CAPS""")
        self.fake("unshare", """
test "$1" = -m && test "$2" = /system/bin/sh && test "$3" = -eu || exit 1
export IN_FAKE_NS=1
exec /bin/sh -eu""")
        self.fake("readlink", """
case "$1" in
*/proc/self/ns/mnt) echo "${IN_FAKE_NS:-0}" ;;
*) exec /usr/bin/readlink "$@" ;;
esac""")
        self.fake("mount", """
echo "$*" >> "$FIX/mounts"
if [ "$2" = rprivate ]; then exit 0; fi
test "$1 $2 $3 $4 $5" = "-r -t erofs -o noexec,nodev,nosuid"
test "$6" = "$FIX/dev/block/mapper/vendor_dlkm_a"
mkdir -p "$7/lib/modules"
printf 'KO\\000\\012\\015' > "$7/lib/modules/nanosic_driver.ko"
echo "mount diagnostics"
""")
        self.fake("umount", """
test "${1%/rec-kbd.*}" = "$FIX"
unlink "$1/lib/modules/nanosic_driver.ko"
rmdir "$1/lib/modules" "$1/lib"
""")
        self.fake("modinfo", 'test "$1 $2" = "-F name"; echo "${NAME:-nanosic_driver}"')

    def put(self, name, content):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    def fake(self, name, body):
        self.put("bin/" + name, "#!/bin/sh\nset -eu\n" + body + "\n").chmod(0o755)

    def read(self, *args, **env):
        return subprocess.run(["sh", "-s", "--", *args], input=self.script.encode(),
                              env=dict(self.env, **env), capture_output=True, timeout=5)

    def device(self, i, bus, name, keys="200000050000000"):
        dev = f"sys/class/input/event{i}/device/"
        self.put(dev+"id/bustype", bus + "\n")
        self.put(dev+"name", name + "\n")
        self.put(dev+"capabilities/key", keys + "\n")

    def test_metadata(self):
        self.device(1, "0006", "OrangeFox Virtual Touch", "ffffffffffffffff")
        self.device(2, "0003", "PRIVATE USB")
        self.device(3, "0005", "PRIVATE BT 01:23:45:67:89:ab")
        self.device(4, "0018", "PRIVATE I2C")
        self.device(5, "0019", "Volume buttons", "c0000000000000 0")
        self.device(6, "001c", "NVTCapacitiveTouchScreen")
        self.device(7, "001c", "NVTCapacitivePenM80p")
        self.device(8, "001c", "NVTCapacitivePenP81c")
        self.device(9, "0006", "NVTCapacitivePenM80p")
        self.put("sys/class/bluetooth/hci0/address", "PRIVATE")
        result = self.read()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(result.stderr, b"")
        lines = result.stdout.decode().splitlines()
        self.assertEqual(lines[:3], ["keyboard nanosic=1 i2c=1 bound=0 module=0",
                                    "stylus nt36532=0 mipp_pen=0 pen_node=0",
                                    "bluetooth module=0 hci=1 hidp=0 uhid=0"])
        self.assertCountEqual(lines[3:], ["keyboard evdev=1 bus=usb", "keyboard evdev=1 bus=bluetooth",
                                        "keyboard evdev=1 bus=i2c", "pen model=NVTCapacitivePenM80p",
                                        "pen model=NVTCapacitivePenP81c"] +
                              2*["axis=ABS_X min=0 max=28799", "axis=ABS_PRESSURE min=0 max=8191",
                                 "axis=ABS_TILT_X min=-60 max=60"])
        self.assertCountEqual((self.root / "queries").read_text().splitlines(),
                              [f"-lp {self.root}/dev/input/event{i}" for i in (7, 8)])
        self.assertFalse((self.root / "mounts").exists())

    def test_binary(self):
        result = self.read("--keyboard-module")
        self.assertEqual((result.returncode, result.stdout, result.stderr), (0, b"KO\x00\n\r", b""))
        self.assertEqual(len((self.root / "mounts").read_text().splitlines()), 2)
        self.assertFalse((self.root / "queries").exists())
        self.assertFalse(list(self.root.glob("rec-kbd.*")))

    def test_reject(self):
        for args, env in [(("--keyboard-module", "extra"), {}), (("--bad",), {}),
                          (("--keyboard-module",), {"SLOT": "_c"}),
                          (("--keyboard-module",), {"REC": "stopped"})]:
            result = self.read(*args, **env)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(result.stdout)
        self.assertFalse((self.root / "mounts").exists())
        result = self.read("--keyboard-module", NAME="unexpected")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout)
        self.assertFalse(list(self.root.glob("rec-kbd.*")))
        self.put("proc/self/mountinfo", "root shared:2\n")
        result = self.read("--keyboard-module")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout)
        self.assertEqual(len((self.root / "mounts").read_text().splitlines()), 3)


if __name__ == "__main__":
    unittest.main()
