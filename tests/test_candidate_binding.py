"""Release binding checks with text fixtures and the shipped shell templates."""
import hashlib
import importlib.util
import json
from pathlib import Path
import runpy
import tarfile
import subprocess
import tempfile
import unittest

LAUNCH = Path(__file__).resolve().parents[1] / "tools" / "device-launch"
spec = importlib.util.spec_from_file_location("binder", LAUNCH / "bind-candidate.py")
binder = importlib.util.module_from_spec(spec)
spec.loader.exec_module(binder)


class Binding(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = self.root = Path(tmp.name)

        def write(name, data):
            path = root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(data)
            return hashlib.sha256(path.read_bytes()).hexdigest()

        for script in LAUNCH.glob("*.sh"):
            write(script.name, script.read_text())
        write("SOURCE-REVISION", "fixture\n")
        modules = {name: write("modules/" + name, name)
                   for name in ("xnu.ko", "yudi_dma16.ko", "yudi_scanout.ko")}
        host = {name: write(name, name) for name in (
            "bin/display-bridge", "bin/vgpu-daemon-m2v-fence",
            "lib/libvirglrenderer.so.1", "lib/ld-linux-aarch64.so.1")}
        payload = write("guest/yudi-payload.img", "payload")
        members = [{"sha256": "unit-test-member"}]
        host["guest/MANIFEST.json"] = write("guest/MANIFEST.json", json.dumps({
            "hostdisk_payload_sha256": payload, "guest_code_directories": members,
            "guest_metal_sha256": "fixture-metal", "rust_runtime_sha256": "fixture-m2v"}))
        host["guest/guest-install.sh"] = write("guest/guest-install.sh",
                                               payload + " fixture-metal fixture-m2v")
        cache = write("firmware/trustcache.bin", "fixture")
        write("firmware/trustcache-manifest.json", json.dumps({
            "trustcache_sha256": cache, "binaries": members}))
        self.args = {"kc": {"kc_sha256": write("firmware/kc.bin", "kernel")},
                     "paired_runtime_sha256": host, "android_module_sha256": modules,
                     "graphics_source": "fixture"}

    def bind(self, size=50000000000, **kwargs):
        params = dict(disk='/data/local/tmp/repro/new.img',
                      root_uuid='12345678-aaaa-bbbb-cccc-111122223333',
                      boot_uuid='87654321-dddd-eeee-ffff-999988887777')
        params.update(kwargs)
        binder.bind(self.root, self.args, 167, size, **params)

    def direct(self, revision="fixture"):
        host = self.args["paired_runtime_sha256"]
        for old in ("bin/vgpu-daemon-m2v-fence", "lib/libvirglrenderer.so.1"):
            (self.root / old).unlink()
            host.pop(old)
        for name in ("GRAPHICS", "bin/xm2v-hostcall", "lib/libxnu_m2v.so", "lib/libdisplay_producer.so",
                     "lib/libvulkan.so.1", "lib/libvulkan_freedreno.so", "share/freedreno_icd.json"):
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("b13\n" if name == "GRAPHICS" else name)
            host[name] = binder.digest(path)
        metal = hashlib.sha256(b"metal").hexdigest()
        meta = self.root / "guest/MANIFEST.json"
        value = json.loads(meta.read_bytes())
        members = [dict(path="Contents/MacOS/XnuCpuMetal", sha256=metal)]
        value.update(graphics="b13", graphics_source=revision, guest_code_directories=members,
                     guest_metal_sha256=metal, rust_runtime_sha256="", vulkan_loader_sha256=None)
        meta.write_text(json.dumps(value))
        host["guest/MANIFEST.json"] = binder.digest(meta)
        script = self.root / "guest/guest-install.sh"
        script.write_text(value["hostdisk_payload_sha256"] + " " + metal + "\nM2V_SHA256=\n")
        host["guest/guest-install.sh"] = binder.digest(script)
        paired = self.root / "firmware/trustcache-manifest.json"
        paired.write_text(json.dumps(dict(json.loads(paired.read_bytes()), binaries=members)))

    def test_direct_rejects_legacy_leftover(self):
        self.direct()
        (self.root / "lib/libvirglrenderer.so.1").touch()
        with self.assertRaisesRegex(ValueError, "Mixed"):
            self.bind()

    def test_direct_rejects_other_revision(self):
        self.direct("other")
        with self.assertRaisesRegex(ValueError, "Mixed"):
            self.bind()

    def test_direct_kit_and_upgrade_controllers(self):
        self.direct()
        self.bind()
        launcher = self.root / "start.sh"
        subprocess.run(["sh", launcher, "--check"], check=True, capture_output=True)
        lib = self.root / "lib/libxnu_m2v.so"
        original = lib.read_bytes()
        lib.write_bytes(b"changed")
        self.assertNotEqual(subprocess.run(["sh", launcher, "--check"], capture_output=True).returncode, 0)
        lib.write_bytes(original)
        combo = runpy.run_path(str(LAUNCH.parent / "gpu-b13/prepare_combo.py"))
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp)
            (state / "prepared").mkdir()
            sha = binder.digest(launcher)
            session = dict(launcher=sha, reuse="/data/local/tmp/repro/new.img", serial="fixture",
                           app="com.anland.consumer", tag="zero-diag-installer-" + "a"*16)
            for upgrade in (False, True):
                name = "full.tar.gz" if upgrade else "kit-" + sha[:16] + ".tar.gz"
                archive = state / "prepared" / name
                with tarfile.open(archive, "w:gz") as tar:
                    tar.add(self.root, arcname=".")
                session.update(upgrade=upgrade)
                session["full_sha" if upgrade else "archive"] = binder.digest(archive)
                (state / "session.json").write_text(json.dumps(session))
                values = combo["binding"](state)
                self.assertEqual(values["LIB"], binder.digest(lib))
                self.assertEqual(values["DISK"], session["reuse"])
                dest = state / ("update" if upgrade else "first")
                combo["render"](dict(values, TAG="fixture", UID="501", LOGIN="test",
                                     FIXTURE="sample", READER="/data/local/tmp/reader"), dest)
                scripts = list(dest.rglob("*.sh"))
                self.assertEqual(len(scripts), 28)
                for path in scripts:
                    self.assertNotRegex(path.read_text(), r"@[A-Z]+@")
                with tarfile.open(dest / "abc/diag.tar.gz") as tar:
                    self.assertEqual(len(tar.getnames()), 20)
                archive.write_bytes(b"changed")
                with self.assertRaisesRegex(ValueError, "archive changed"):
                    combo["binding"](state)

    def test_invalid_binding(self):
        for disk in ('/data/local/tmp/xnu/mac2.img', '/data/local/tmp/a/../x.img',
                     '/data/local/tmp/repro/x;id.img', '/sdcard/work.img'):
            with self.assertRaises(ValueError):
                self.bind(disk=disk)
        with self.assertRaises(ValueError):
            self.bind(root_uuid='not-a-uuid')
        with self.assertRaises(ValueError):
            self.bind(consumer='com.example')
        self.assertFalse((self.root / "start-main.sh").exists())

    def test_launch(self):
        self.bind()
        launcher = self.root / "start.sh"
        probe = (self.root / "boot-probe.sh").read_text()
        self.assertIn("167 50000000000", probe)
        self.assertIn('disk=/data/local/tmp/repro/new.img', probe)
        self.assertIn('root_uuid=12345678-AAAA-BBBB-CCCC-111122223333', probe)
        self.assertIn('preboot_uuid=87654321-DDDD-EEEE-FFFF-999988887777', probe)
        self.assertNotIn('yudi-redeploy-', probe)
        self.assertIn('YUDI_CONSUMER=com.anland.consumer\n', launcher.read_text())
        self.assertIn('YUDI_STATE_DIR=/data/local/tmp/repro/new.img.yudi', launcher.read_text())
        self.assertEqual((self.root / 'WORK-DISK').read_text().strip(), '/data/local/tmp/repro/new.img')
        self.assertIn('input_in="$s/input"', probe)
        self.assertIn('"$E/input"', (self.root / 'bridge-runtime.sh').read_text())
        self.assertIn('"$repair/pool-watch.sh"', (self.root / 'start-main.sh').read_text())
        self.assertFalse((self.root / 'start-network.sh').exists())
        for script in ('start-main.sh', 'bridge-runtime.sh', 'watch-iosurface-import.sh'):
            text = (self.root / script).read_text()
            for private in ('/data/local/chroots', 'xnu-native-e2e-test', 'yudi-redeploy-',
                            'stop-iosurface-import.sh', 'start-network.sh'):
                self.assertNotIn(private, text)
        self.assertIn('WATCH_EXIT_CAPTURED', (self.root / 'watch-iosurface-import.sh').read_text())
        self.assertIn('hostdisk="$s/yudi-payload.img" hostdisk_rw=0', probe)
        self.assertIn("yudi-shared-copy-only=1", probe)
        self.assertIn("export VIRGL_FKI_VIDEO_GROUP_FIRST=0", launcher.read_text())
        for name in ("host-runtime.sh", "bin/display-bridge", "lib/ld-linux-aarch64.so.1"):
            self.assertTrue((self.root / name).stat().st_mode & 0o100)
        check = ["sh", str(launcher), "--check"]
        self.assertIn(b"YUDI_RELEASE_VERIFIED", subprocess.check_output(check))
        with self.assertRaisesRegex(ValueError, "unpacked"):
            self.bind()
        (self.root / "modules/xnu.ko").write_text("different")
        self.assertNotEqual(subprocess.run(check, capture_output=True).returncode, 0)

    def test_inconsistent_release(self):
        for name in ("bin/display-bridge", "firmware/kc.bin", "guest/yudi-payload.img"):
            path = self.root / name
            original = path.read_bytes()
            path.write_text("wrong release")
            with self.assertRaisesRegex(ValueError, "Mismatched"):
                self.bind()
            self.assertFalse((self.root / "start-main.sh").exists())
            path.write_bytes(original)
        with self.assertRaisesRegex(ValueError, "disk identity"):
            self.bind(size=123)
        (self.root / "foreign").symlink_to(self.root / "start.sh")
        with self.assertRaisesRegex(ValueError, "regular files"):
            self.bind()
