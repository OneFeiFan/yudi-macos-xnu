"""Exercise both helper contracts without a tablet, a system disk or network access."""

import hashlib
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools/gpu-b13"
SRC = TOOLS / "helpers"
PACKAGE = runpy.run_path(str(SRC / "package.py"))
COMBO = runpy.run_path(str(TOOLS / "prepare_combo.py"))
METRICS = runpy.run_path(str(TOOLS / "metrics.py"))
REV = "e" * 40


class Helpers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def build(self, name, *args):
        exe = self.root / name
        subprocess.run(
            [
                "cc",
                "-std=c11",
                "-O2",
                "-Wall",
                "-Wextra",
                "-Werror",
                ROOT / f"tests/b13-{name}-contract.c",
                *args,
                "-o",
                exe,
            ],
            check=True,
        )
        return exe

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux DMA-BUF UAPI")
    def test_reader_bytes_and_synchronization_failures(self):
        for flags in ([], ["-DYUDI_RECOVERY_SCANOUT"]):
            exe = self.build("reader", "-Wl,--wrap=ioctl", *flags)
            for fail in ("0", "1", "2"):
                data = subprocess.check_output([exe, fail])
                self.assertEqual(data, b"" if fail != "0" else bytes(range(256)) * 256)

    def test_observation_receipts(self):
        exe = self.build("playback")
        for scenario in range(11):
            log = subprocess.check_output([exe, str(scenario)], text=True)
            events = [(i, "YUDI_COMBO_PLAYBACK before " + line) for i, line in enumerate(log.splitlines())]
            row = METRICS["video_records"](events, "before")
            self.assertEqual(row["completion_count"], 1)
            self.assertEqual(row["observed_frames"], 2)
            self.assertEqual("ok=1 reason=ended" in row["receipt"], scenario == 0)
            if scenario == 0:
                self.assertTrue(row["witnessed_4k_x420_two_planes"])
                self.assertEqual(row["x420_frames"], 2)

    def artifacts(self):
        android, macos = self.root / "android", self.root / "macos"
        android.mkdir()
        (android / "ANDROID-REVISION").write_text(REV)
        (macos / PACKAGE["PLAYER"]).parent.mkdir(parents=True)
        (macos / PACKAGE["SEAL"]).parent.mkdir()
        (macos / "PLAYER-REVISION").write_text(REV)
        # Header-shaped fixtures only. Never execute their contents.
        elf = b"\x7fELF\x02\x01".ljust(16, b"\0") + struct.pack("<HH", 3, 183) + b"/system/bin/linker64\0"
        (android / PACKAGE["READER"]).write_bytes(elf.ljust(100, b"\0"))
        (macos / PACKAGE["PLAYER"]).write_bytes(
            struct.pack("<IIII", 0xFEEDFACF, 0x0100000C, 0, 2) + bytes(40)
        )
        (macos / PACKAGE["SEAL"]).write_bytes(b"fixture")
        shutil.copyfile(SRC / "Info.plist", macos / PACKAGE["PLIST"])
        return android, macos

    def test_rejects_mixed_revisions_architectures_and_edits(self):
        android, macos = self.artifacts()
        dest = self.root / "mixed"
        with self.assertRaisesRegex(ValueError, "Mixed"):
            PACKAGE["package"](android, macos, "b" * 40, dest)
        exe = macos / PACKAGE["PLAYER"]
        old = exe.read_bytes()
        exe.write_bytes(old[:8] + struct.pack("<I", 2) + old[12:])
        with self.assertRaisesRegex(ValueError, "arm64 Mach-O"):
            PACKAGE["package"](android, macos, REV, dest)
        exe.write_bytes(old)
        PACKAGE["package"](android, macos, REV, dest)
        with self.assertRaisesRegex(ValueError, "revision"):
            PACKAGE["load"](dest, "b" * 40)
        (dest / PACKAGE["PLAYER"]).write_bytes(old + b"changed")
        with self.assertRaisesRegex(ValueError, "checksum"):
            PACKAGE["load"](dest, REV)

    def test_render_carries_both_tools(self):
        android, macos = self.artifacts()
        helpers = self.root / "helpers"
        PACKAGE["package"](android, macos, REV, helpers)
        dest = self.root / "controller"
        values = dict(
            TAG="trial",
            LOGIN="user",
            UID="501",
            FIXTURE="clip",
            REVISION=REV,
            DISK="/data/local/tmp/example/work.img",
            RELEASE="/data/adb/yudi-macos/releases/kit-fixture",
            SESSION="zero-diag-installer-" + REV[:16],
            CONSUMER="com.anland.consumer",
            SERIAL="fixture",
            HOST="1" * 64,
            LIB="2" * 64,
            BRIDGE="3" * 64,
            MODULE="4" * 64,
            PLUGIN="5" * 64,
        )
        COMBO["render"](values, dest, helpers)
        with tarfile.open(dest / "abc/diag.tar.gz") as tar:
            self.assertEqual(
                tar.extractfile("helpers.json").read(), (helpers / "helpers.json").read_bytes()
            )
            reader = PACKAGE["READER"]
            self.assertEqual(tar.getmember(reader).mode, 0o700)
            self.assertEqual(tar.extractfile(reader).read(), (android / reader).read_bytes())
            self.assertIn(
                hashlib.sha256((android / reader).read_bytes()).hexdigest().encode(),
                tar.extractfile("manifest").read(),
            )
            self.assertIn(
                b"/data/local/tmp/yudi-combo-ring-trial/diag/read-display-dmabuf",
                tar.extractfile("session.sh").read(),
            )
            guest = tar.extractfile("guest-prepare.sh").read().decode()
        self.assertIn("codesign --verify --deep --strict", guest)
        self.assertNotIn("$p/YudiPlayback.app", guest)
        for name in ("PLAYER", "SEAL", "PLIST"):
            self.assertIn(hashlib.sha256((macos / PACKAGE[name]).read_bytes()).hexdigest(), guest)
        if shutil.which("ruby"):
            # Test only the fixture transfer. Signing and native execution run on macOS.
            target = self.root / "payload"
            target.mkdir()
            sent = guest[guest.index("mkdir -p ") : guest.index("/usr/bin/codesign")]
            subprocess.run(
                ["sh", "-eu"],
                input=sent.replace("/usr/bin/ruby", "ruby"),
                env=dict(os.environ, v=str(target)),
                text=True,
                check=True,
            )
            for name in ("PLAYER", "SEAL", "PLIST"):
                self.assertEqual(
                    (target / PACKAGE[name]).read_bytes(), (macos / PACKAGE[name]).read_bytes()
                )
            self.assertTrue(os.access(target / PACKAGE["PLAYER"], os.X_OK))
