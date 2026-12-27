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

    def extents(self):
        self.direct()
        self.args["kc"]["memory_profile"] = "fki-extents-v1"
        marker = b"_linux64_fki_holes_v1\0"
        writer = self.root / "modules/xnu.ko"
        writer.write_bytes(marker + b"parmtype=ram_min_mb:uint\0parmtype=host_guard_mb:uint\0")
        self.args["android_module_sha256"]["xnu.ko"] = binder.digest(writer)
        kernel = self.root / "firmware/kc.bin"
        kernel.write_bytes(marker)
        self.args["kc"]["kc_sha256"] = binder.digest(kernel)

    def memory_probe(self):
        # Exercise just the bound policy and its argv. Never run insmod or the disk setup.
        text = (self.root / "boot-probe.sh").read_text()
        self.assertLess(text.index("phase=memory"), text.index("phase=prepare-input"))
        self.assertIn('cpu_first=4 "$@" image=kc.bin', text)
        subprocess.run(["sh", "-n", str(self.root / "boot-probe.sh")], check=True)
        mode = text[text.index('case "${1:-}"'):text.index('check_memory=0')]
        block = text.split("phase=memory\n")[1].split('if [ "$check_memory"')[0]
        block = block.replace('/proc /sys/module/fki/parameters', '"$fixture" "$fixture"')
        return ('set -eu\nfail() { exit 27; }\nfixture=$2\n' + mode + block +
                'printf "arg=%s\\n" "$@"\n')

    def test_paired_loan_components_and_desktop_only(self):
        self.extents()
        profile = self.args["kc"]["memory_profile"] = "fki-loans-v1"
        module, dma, kernel, renderer = parts = [self.root / name for name in
            ("modules/xnu.ko", "modules/yudi_dma16.ko", "firmware/kc.bin", "lib/libxnu_m2v.so")]
        tokens = [b"parmtype=fki_loan:bool\0", b"yudi_export_guest_loan\0",
                  b"_yudi_guest_loan_kick\0", b"fki-fence"]
        for part, token in zip(parts, tokens):
            part.write_bytes(part.read_bytes() + token)
        check = lambda name: binder.check_memory_profile(name, True, module, kernel,
                                                          dma=dma, renderer=renderer)
        self.assertTrue(check(profile))
        with self.assertRaises(ValueError):
            check("fki-extents-v1")
        with self.assertRaises(ValueError):
            binder.check_memory_profile(profile, True, module, kernel)
        for part, token in zip(parts, tokens):
            data = part.read_bytes()
            part.write_bytes(data[:-len(token)])
            with self.assertRaises(ValueError, msg=part.name):
                check(profile)
            part.write_bytes(data)
        for part in (module, dma):
            self.args["android_module_sha256"][part.name] = binder.digest(part)
        self.args["kc"]["kc_sha256"] = binder.digest(kernel)
        self.args["paired_runtime_sha256"]["lib/libxnu_m2v.so"] = binder.digest(renderer)
        self.bind()
        code = self.memory_probe()
        with tempfile.TemporaryDirectory() as temp:
            proc = Path(temp)
            (proc / "cmdline").write_text("androidboot.slot_suffix=_a\n")
            (proc / "stat").write_text("".join(f"cpu{i} 0 1 2 3\n" for i in range(8)))
            for key in ("reserve_mb", "carve_mb", "mapped_carve_size"):
                (proc / key).write_text("0\n")
            (proc / "meminfo").write_text("MemTotal: 8388608 kB\nMemFree: 6291456 kB\n")
            for mode in ("install", "restore", "desktop"):
                result = subprocess.check_output(["sh", "-c", code, "probe", mode, temp], text=True)
                self.assertEqual(result.splitlines().count("arg=fki_loan=1"), int(mode == "desktop"))

    def test_early_memory_preflight(self):
        self.extents()
        self.bind()
        with tempfile.TemporaryDirectory() as temp:
            proc = Path(temp)
            # Rebind the proc/sys fixture and both hashes. Run the real wrapper
            # without a disk, modules, state dir or Android services.
            probe = self.root / "boot-probe.sh"
            launcher = self.root / "start.sh"
            sums = self.root / "sha256.installed"
            old_probe, old_sums = binder.digest(probe), binder.digest(sums)
            probe.write_text(probe.read_text().replace("/proc /sys/module/fki/parameters",
                                                       f'"{temp}" "{temp}"'))
            sums.write_text(sums.read_text().replace(old_probe, binder.digest(probe)))
            launcher.write_text(launcher.read_text().replace(old_sums, binder.digest(sums)))

            def check(*args, ok=True):
                result = subprocess.run(["sh", launcher, *args], capture_output=True, text=True)
                self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
                return result.stdout + result.stderr

            self.assertNotIn("FKI_BUDGET", check("--check"))
            (proc / "cmdline").write_text("androidboot.slot_suffix=_a\n")
            (proc / "stat").write_text("".join(f"cpu{i} 0 1 2 3\n" for i in range(8)))
            for key in ("reserve_mb", "carve_mb", "mapped_carve_size"):
                (proc / key).write_text("0\n")
            (proc / "meminfo").write_text("MemTotal: 8388608 kB\nMemFree: 4194304 kB\n")
            self.assertIn("ram_min_mb=2048", check("--check", "install"))
            self.assertIn("insufficient free RAM", check("--check", "desktop", ok=False))
            self.assertIn("insufficient free RAM", check("zero-diag-test", ok=False))
            (proc / "meminfo").write_text("MemTotal: 8388608 kB\nMemFree: 6291456 kB\n")
            self.assertIn("ram_min_mb=3072", check("--check", "desktop"))
            # Keep 7 online with a hole in each cluster. FKI counts both.
            for offline in (2, 4, 7):
                (proc / "stat").write_text("".join(f"cpu{i} 0 1 2 3\n" for i in range(8) if i != offline))
                self.assertIn("needs online CPUs", check("--check", "desktop", ok=False))
            (proc / "stat").write_text("cpu 0 1 2 3\ncpu7 1\n" * 8)
            self.assertIn("needs online CPUs", check("--check", "install", ok=False))
            (proc / "cmdline").write_text("mem=8G\n")
            self.assertIn("limited Linux RAM", check("--check", "restore", ok=False))

    def test_extents_budget(self):
        self.extents()
        self.bind()
        code = self.memory_probe()
        with tempfile.TemporaryDirectory() as temp:
            proc = Path(temp)
            (proc / "cmdline").write_text("androidboot.slot_suffix=_a\n")
            (proc / "stat").write_text("".join(f"cpu{i} 0 1 2 3\n" for i in range(8)))
            for key in ("reserve_mb", "carve_mb", "mapped_carve_size"):
                (proc / key).write_text("0\n")

            def simulate(total, free, mode="desktop", ok=True):
                (proc / "meminfo").write_text(
                    f"MemTotal: {total * 1024} kB\nMemAvailable: {total * 1024} kB\n"
                    f"MemFree: {free * 1024} kB\n")
                result = subprocess.run(["sh", "-c", code, "probe", mode, temp],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0 if ok else 27, result.stderr)
                return [line[4:] for line in result.stdout.splitlines() if line.startswith("arg=")]

            for total, guard, target in ((8192, 1024, 4608), (12288, 1536, 8192),
                                         (16384, 2048, 11776)):
                self.assertEqual(simulate(total, total - 2048),
                                 [f"ram_mb={target}", "ram_min_mb=3072", f"host_guard_mb={guard}"])
            for mode in ("install", "restore"):
                self.assertEqual(simulate(8192, 3611, mode),
                                 ["ram_mb=2112", "ram_min_mb=2048", "host_guard_mb=1024"])
            for total, guard in ((8192, 1024), (12288, 1536), (16384, 2048)):
                for mode, minimum in (("desktop", 3072), ("install", 2048), ("restore", 2048)):
                    threshold = minimum + guard + 512
                    self.assertEqual(simulate(total, threshold - 1, mode, ok=False), [])
                    target = int(simulate(total, threshold, mode)[0].split("=")[1])
                    self.assertEqual(target, minimum + 64)
                    for boot in (1, 4096, 65535, 65536, 65537, 448 * 1024):
                        goal = (target * 1024 + boot) // 65536 * 65536
                        self.assertGreaterEqual(goal, minimum * 1024 + boot)
                        self.assertLessEqual(goal, (threshold - guard) * 1024)
            self.assertEqual(simulate(8192, 4607, ok=False), [])
            self.assertEqual(simulate(8192, 9000, ok=False), [])
            self.assertEqual(simulate(8192, 0, ok=False), [])
            for key in ("reserve_mb", "carve_mb", "mapped_carve_size"):
                (proc / key).write_text("7424\n")
                self.assertEqual(simulate(8192, 6144, ok=False), [])
                (proc / key).write_text("0\n")
            for line in ("mem=8G fki.carve_mb=7424", "foo fki_mapped_carve=512M@0x123"):
                (proc / "cmdline").write_text(line + "\n")
                self.assertEqual(simulate(8192, 6144, ok=False), [])
            (proc / "cmdline").write_text("test\n")
            (proc / "reserve_mb").unlink()
            self.assertEqual(simulate(8192, 6144, ok=False), [])

    def test_reject_mixed_memory_components(self):
        self.extents()
        self.args["kc"]["memory_profile"] = "contiguous"
        with self.assertRaisesRegex(ValueError, "xnu.ko"):
            self.bind()
        self.args["kc"]["memory_profile"] = "fki-extents-v1"
        kernel = self.root / "firmware/kc.bin"
        kernel.write_bytes(b"standard")
        self.args["kc"]["kc_sha256"] = binder.digest(kernel)
        with self.assertRaisesRegex(ValueError, "guest kernel"):
            self.bind()
        self.assertFalse((self.root / "start-main.sh").exists())

    def test_standard_budget_stays_fixed(self):
        self.bind()
        code = self.memory_probe()
        self.assertNotIn("fki_budget", code)
        for mode, target in (("desktop", 6000), ("install", 4200), ("restore", 4200)):
            result = subprocess.check_output(["sh", "-c", code, "probe", mode, "unused"], text=True)
            self.assertEqual(result, f"arg=ram_mb={target}\n")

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
