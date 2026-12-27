"""Offline B13 delivery. Only the optional FKI test reads local build artifacts."""

import http.client
import json
import os
import select
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
import zipfile

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
BUILD = runpy.run_path(str(TOOLS / "prepare-kit.py"))
CHANNEL = runpy.run_path(str(TOOLS / "installer/updates.py"))
sha = BUILD["sha"]
REV = "a" * 40


class Delivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.parent = Path(tmp.name)
        kit = self.kit = self.parent / "kit"
        fw = self.fw = self.parent / "firmware"
        rt = self.parent / "host"
        for folder in ("components", "guest/release", "host", "kernel", "modules", "device-launch"):
            (kit / folder).mkdir(parents=True)
        for folder in ("bin", "lib", "share"):
            (rt / folder).mkdir(parents=True)
        fw.mkdir()
        with zipfile.ZipFile(kit / "components/yudi-macos-magisk.zip", "w") as module:
            module.write(ROOT / "magisk/launch.sh", "launch.sh")
        shutil.copyfile(TOOLS / "prepare-kit.py", kit / "prepare.py")
        shutil.copyfile(TOOLS / "device-launch/bind-candidate.py", kit / "device-launch/bind-candidate.py")
        shutil.copyfile(TOOLS / "device-launch/fki-budget.sh", kit / "device-launch/fki-budget.sh")
        for name in (
            "start",
            "boot-probe",
            "bridge-runtime",
            "host-runtime",
            "capture-startup-kernel",
            "pool-watch",
            "run-startup-worker",
            "watch-iosurface-import",
        ):
            shutil.copyfile(TOOLS / f"device-launch/{name}.sh", rt / f"{name}.sh")
            if name != "run-startup-worker":
                shutil.copyfile(rt / f"{name}.sh", kit / f"device-launch/{name}.sh")
        # Simulate the pinned archive with the old timeout-only reader.
        (rt / "capture-startup-kernel.sh").write_text("timeout 3600 dmesg -w\n")
        for name in (
            "bin/xm2v-hostcall",
            "bin/display-bridge",
            "lib/libxnu_m2v.so",
            "lib/libdisplay_producer.so",
            "lib/libvulkan.so.1",
            "lib/libvulkan_freedreno.so",
            "lib/ld-linux-aarch64.so.1",
            "share/freedreno_icd.json",
        ):
            (rt / name).write_text(name)
        (rt / "GRAPHICS").write_text("b13\n")
        for folder in (rt, kit, kit / "kernel", kit / "modules"):
            (folder / "SOURCE-REVISION").write_text(REV + "\n")
        with tarfile.open(kit / "host/yudi-host-runtime-linux-arm64.tar.gz", "w:gz") as tar:
            tar.add(rt, arcname=".")
        guest = kit / "guest/release"
        (guest / "yudi-payload.img").write_text("payload")
        bundle = guest.parent / "XnuCpuMetal-arm64e.bundle.tar.gz"
        bundle.write_text("bundle")
        payload = sha(guest / "yudi-payload.img")
        metal = sha(bundle)
        members = [dict(path="Contents/MacOS/XnuCpuMetal", sha256=metal)]
        (guest / "MANIFEST.json").write_text(
            json.dumps(
                dict(
                    graphics="b13",
                    graphics_source=REV,
                    guest_code_directories=members,
                    hostdisk_payload_sha256=payload,
                    guest_metal_sha256=metal,
                    bundle_archive_sha256=metal,
                    rust_runtime_sha256="",
                    vulkan_loader_sha256=None,
                )
            )
        )
        (guest / "guest-install.sh").write_text(f"{payload} {metal}\nM2V_SHA256=\n")
        for name in ("kc.bin", "trustcache.bin"):
            (fw / name).write_text("text fixture " + name)
        (fw / "trustcache-manifest.json").write_text(
            json.dumps(dict(binaries=members, trustcache_sha256=sha(fw / "trustcache.bin")))
        )
        (kit / "kernel/kernel.json").write_text(
            json.dumps(dict(source=REV, result_sha256=sha(fw / "kc.bin"), drivers=sorted(BUILD["DRIVERS"])))
        )
        parts = kit / "modules"
        (parts / "KERNEL-REVISION").write_text("fixture\n")
        rows = "".join(f"0x00000001 {s}\n" for s in sorted(BUILD["FKI_SERVICES"]))
        (parts / "peers.versions").write_text("")
        (parts / "Module.symvers").write_text(rows)
        for name in ("xnu", "yudi_scanout", "yudi_dma16"):
            profile = "\0yudi_profile=b13\0" if name == "yudi_dma16" else ""
            (parts / (name + ".ko")).write_text(name + profile)
            (parts / (name + ".ko.versions")).write_text(rows)
        self.inventory()

    def inventory(self, kernel=REV):
        (self.kit / "REVISIONS.json").write_text(
            json.dumps(dict(modules=REV, kernel=kernel, installer=REV, components=REV, fki="fixture"))
        )
        table = self.kit / "SHA256SUMS"
        table.write_text(
            "".join(
                f"{sha(p)}  ./{p.relative_to(self.kit)}\n"
                for p in sorted(self.kit.rglob("*"))
                if p.is_file() and p != table
            )
        )

    def prepare_bound(self, updated):
        # Run the actual shipped tool from its unpacked location, without the source tree.
        out = self.parent / "prepared"
        subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                updated / "prepare.py",
                "--firmware",
                self.fw,
                "--output",
                out,
                "--disk",
                "/data/local/tmp/repro/new.img",
                "--disk-inode",
                "72",
                "--disk-bytes",
                "50000000000",
                "--root-uuid",
                "12345678-aaaa-bbbb-cccc-111122223333",
                "--boot-uuid",
                "87654321-dddd-eeee-ffff-999988887777",
            ],
            cwd=self.parent,
            check=True,
        )
        return out

    def test_extents_install_kit(self):
        marker = b"_linux64_fki_holes_v1\0"
        (self.kit / "modules/xnu.ko").write_bytes(
            marker + b"parmtype=ram_min_mb:uint\0parmtype=host_guard_mb:uint\0")
        (self.kit / "kernel/kernel-k27.macho").write_bytes(marker)
        (self.fw / "kc.bin").write_bytes(marker)
        meta = self.kit / "kernel/kernel.json"
        info = json.loads(meta.read_bytes())
        info.update(memory_profile="fki-extents-v1", result_sha256=sha(self.fw / "kc.bin"))
        meta.write_text(json.dumps(info))
        self.inventory()
        with self.assertRaisesRegex(ValueError, "Experimental FKI"):
            CHANNEL["pack"](self.kit, self.parent / "assets")
        self.assertFalse((self.parent / "assets").exists())
        out = self.prepare_bound(self.kit)
        with tarfile.open(next(out.glob("kit-*.tar.gz"))) as archive:
            probe = archive.extractfile("./boot-probe.sh").read().decode()
            self.assertIn('yudi_fki_budget "$1" /proc /sys/module/fki/parameters', probe)
            self.assertIn('set -- "ram_mb=$ram" "ram_min_mb=$ram_min" "host_guard_mb=$host_guard"', probe)
            self.assertNotIn('ram=6000', probe)
            self.assertNotIn('@MEMORY_PLAN@', probe)
            self.assertEqual(archive.extractfile("./capture-startup-kernel.sh").read(),
                             (TOOLS / "device-launch/capture-startup-kernel.sh").read_bytes())
            self.assertIn(b'capture-startup-kernel.sh" recovery "$tag"',
                          archive.extractfile("./start-main.sh").read())
            subprocess.run(["sh", "-n"], input=probe, check=True, text=True)

    @unittest.skipUnless(os.environ.get("YUDI_FKI_TEST_ARTIFACTS"), "requires local FKI build")
    def test_extents_built_artifacts(self):
        # Only kernel components are real. This temporary package must not be installed.
        built = Path(os.environ["YUDI_FKI_TEST_ARTIFACTS"]).resolve(strict=True)
        mods, guest = self.kit / "modules", self.kit / "kernel"
        loans = (built / "pair/libxnu_m2v.so").is_file()
        if loans:
            rt = self.parent / "host"
            for item in ("lib/libxnu_m2v.so", "bin/xm2v-hostcall"):
                shutil.copyfile(built / "pair" / Path(item).name, rt / item)
            with tarfile.open(self.kit / "host/yudi-host-runtime-linux-arm64.tar.gz", "w:gz",
                              compresslevel=1) as tar:
                tar.add(rt, arcname=".")
        src = built / "modules" if loans else built
        k27 = built / "guest" if loans else built
        peers = {}
        for name in ("xnu.ko", "yudi_dma16.ko", "yudi_scanout.ko"):
            module = mods / name
            shutil.copyfile(src / name, module)
            versions = subprocess.check_output(["modprobe", "--dump-modversions", module])
            (mods / (name + ".versions")).write_bytes(versions)
            if name != "xnu.ko":
                for line in subprocess.check_output(["readelf", "-sW", module], text=True).splitlines():
                    row = line.split()
                    if len(row) >= 8 and row[6] == "ABS" and row[7].startswith("__crc_"):
                        peers[row[7][6:]] = "0x" + row[1][-8:]
        (mods / "peers.versions").write_text("".join(f"{crc} {key}\n" for key, crc in peers.items()))
        abi = ROOT / ".github/abi"
        (mods / "Module.symvers").write_bytes(
            (abi / "yudi-5.10.272.symvers").read_bytes() +
            (abi / "yudi-5.10.272-extents.symvers").read_bytes())
        if loans:
            with (mods / "Module.symvers").open("ab") as out:
                out.write((abi / "yudi-5.10.272-loans.symvers").read_bytes())
        shutil.copyfile(k27 / "kc-k27.bin", self.fw / "kc.bin")
        shutil.copyfile(k27 / "kernel-k27.macho", guest / "kernel-k27.macho")
        metadata = guest / "kernel.json"
        info = json.loads(metadata.read_bytes())
        info.update(memory_profile="fki-loans-v1" if loans else "fki-extents-v1", result_sha256=sha(self.fw / "kc.bin"))
        metadata.write_text(json.dumps(info))
        self.inventory()
        output = self.prepare_bound(self.kit)
        with tarfile.open(next(output.glob("kit-*.tar.gz"))) as package:
            probe = package.extractfile("./boot-probe.sh").read().decode()
            self.assertIn("yudi_fki_budget", probe)
            self.assertIn(sha(src / "xnu.ko"), probe)
            self.assertIn(sha(k27 / "kc-k27.bin"), probe)
            self.assertEqual("fki_loan=1" in probe, loans)
            self.assertNotIn("@MEMORY_PLAN@", probe)
            subprocess.run(["sh", "-n"], input=probe, check=True, text=True)

    def test_download_bind_and_update(self):
        assets = self.parent / "assets"
        CHANNEL["pack"](self.kit, assets)
        meta = json.loads(next(assets.glob("*.json")).read_bytes())
        self.assertEqual(meta["graphics"], "b13")
        prior = self.parent / "prior"
        shutil.copytree(self.kit, prior)
        (prior / "guest/release/MANIFEST.json").write_text('{"graphics":"legacy"}')
        (prior / "host/yudi-host-runtime-linux-arm64.tar.gz").write_text("legacy")
        fetched = []

        def download(name, path):
            fetched.append(name)
            return assets / name

        updated = self.parent / "updated"
        CHANNEL["rebuild"](meta, prior, updated, download)
        self.assertCountEqual(fetched, ["yudi-host.zip", "yudi-guest.zip"])
        self.assertEqual(BUILD["verify"](updated), REV)
        self.assertEqual(CHANNEL["graphics"](prior), "legacy")
        out = self.prepare_bound(updated)
        with tarfile.open(next(out.glob("kit-*.tar.gz"))) as tar:
            self.assertIn("./bin/xm2v-hostcall", tar.getnames())
            self.assertEqual(tar.extractfile("./GRAPHICS").read(), b"b13\n")
            self.assertFalse(any("virgl" in n for n in tar.getnames()))
        # Only the prepared session and release inventory may select the helper revision.
        combo = runpy.run_path(str(TOOLS / "gpu-b13/prepare_combo.py"))
        archive = next(out.glob("kit-*.tar.gz"))
        sha_line = (out / "candidate.conf").read_text().split("launcher_sha256=")[1].strip()
        session = dict(
            launcher=sha_line,
            reuse="/data/local/tmp/repro/new.img",
            serial="fixture",
            app="com.anland.consumer",
            tag="zero-diag-installer-" + "a" * 16,
            archive=sha(archive),
        )
        (self.parent / "session.json").write_text(json.dumps(session))
        self.assertEqual(combo["binding"](self.parent, require_revision=True)["REVISION"], REV)
        with self.assertRaisesRegex(ValueError, "Graphics profile mismatch"):
            CHANNEL["rebuild"](dict(meta, graphics="legacy"), updated, self.parent / "bad", download)
        self.assertFalse((self.parent / "bad").exists())

    def test_reject_legacy_dma_module_in_direct_kit(self):
        (self.kit / "modules/yudi_dma16.ko").write_bytes(b"legacy")
        self.inventory()
        result = subprocess.run(
            [sys.executable, "-I", "-B", self.kit / "prepare.py", "--check"],
            cwd=self.parent, capture_output=True, text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("DMA16 module and graphics profile", result.stdout + result.stderr)

    def test_wrong_kernel_revision(self):
        self.inventory("b" * 40)
        result = subprocess.run(
            [sys.executable, "-I", "-B", self.kit / "prepare.py", "--check"],
            cwd=self.parent,
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("B13 requires one revision", result.stdout + result.stderr)


@unittest.skipUnless(shutil.which("ruby"), "Ruby is needed to simulate the guest loopback")
class GuestReceipts(unittest.TestCase):
    def test_page_and_stop(self):
        combo = runpy.run_path(str(TOOLS / "gpu-b13/prepare_combo.py"))
        page = runpy.run_path(str(TOOLS / "gpu-b13/metrics.py"))["PAGE"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cmd = combo["workload"](dict(LOGIN="fixture", UID="502")).replace("/usr/bin/ruby", "ruby")
            subprocess.run(["sh", "-eu"], input=cmd, text=True, env=dict(os.environ, v=tmp), check=True)
            self.assertIn("asuser 502", (root / "runner.sh").read_text())
            self.assertEqual(
                (root / "browser.html").read_bytes(),
                (TOOLS / "guest-tests/safari/stress.html").read_bytes(),
            )
            self.assertEqual(
                (root / "sampler.rb").read_bytes(),
                (ROOT / "source/yudi-integration/diagnostics/sample-guest-cpu.rb").read_bytes(),
            )
            # Reserve an ephemeral local port in the test copy only.
            rb = root / "site.rb"
            rb.write_text(rb.read_text().replace("',18937)", "',0)\nputs server.addr[1]"))
            with subprocess.Popen(
                ["ruby", rb], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
            ) as worker:
                try:

                    def line(stream):
                        self.assertTrue(select.select([stream], [], [], 5)[0], "no loopback receipt")
                        return stream.readline().strip()

                    port = int(line(worker.stdout))

                    def request(method, path, payload=None):
                        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                        try:
                            conn.request(method, path, body=payload)
                            resp = conn.getresponse()
                            return resp.status, resp.read()
                        finally:
                            conn.close()

                    self.assertIn(b"/watch-stop", request("GET", "/stress.html")[1])
                    row = dict(
                        version=1,
                        duration=240,
                        seed=20261202,
                        intensity=150,
                        event="sample",
                        state="running",
                        gl="ready",
                        frames=17,
                        gl_frames=8,
                        elapsed_s=1.5,
                        hidden_s=0,
                        viewport=[900, 500],
                        errors=0,
                        max_ms=85,
                    )
                    self.assertEqual(request("POST", "/metrics", json.dumps(row))[0], 204)
                    result = line(worker.stderr)
                    self.assertRegex(result, page)
                    self.assertEqual(result, "YD_MET 240 sample running 1.5 17 8 ready 0 0 85 900 500")
                    watcher = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
                    self.addCleanup(watcher.close)
                    watcher.request("GET", "/watch-stop")
                    self.assertEqual(line(worker.stderr), "YUDI_STOP_ARMED")
                    self.assertEqual(request("POST", "/stop-run", "")[0], 204)
                    self.assertEqual(watcher.getresponse().read(), b"stop")
                finally:
                    worker.terminate()
                    worker.wait(timeout=5)


@unittest.skipUnless(
    sys.platform.startswith("linux") and all(shutil.which(x) for x in ("cc", "ldd", "readelf", "curl")),
    "Linux host toolchain required",
)
class NativePackage(unittest.TestCase):
    def test_b13_resolves_libraries_already_in_bundle(self):
        """Link tiny ELF fixtures so ldd sees the same directory as the packager."""
        import re

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            host = folder / "host"
            host.mkdir()
            for name in (
                "libxnu_m2v.so",
                "libdisplay_producer.so",
                "libvulkan.so.1",
                "libvulkan_freedreno.so",
            ):
                subprocess.run(
                    ["cc", "-x", "c", "-", "-fPIC", "-shared", "-o", host / name, "-Wl,-soname," + name],
                    input=b"int fixture(void){return 0;}",
                    check=True,
                )
            for exe, libs in (
                ("xm2v-hostcall", ["libxnu_m2v.so"]),
                ("display-bridge", ["libdisplay_producer.so", "libvulkan.so.1"]),
            ):
                subprocess.run(
                    [
                        "cc",
                        "-x",
                        "c",
                        "-",
                        "-o",
                        host / exe,
                        "-Wl,--no-as-needed",
                        "-Wl,-rpath," + str(host),
                        "-L" + str(host),
                        *["-l:" + lib for lib in libs],
                    ],
                    input=b"int main(void){return 0;}",
                    check=True,
                )
            local = folder / "fixture.tar.gz"
            driver = "libvulkan_freedreno.so"
            with tarfile.open(local, "w:gz") as tar:
                tar.add(host / driver, arcname="usr/lib/aarch64-linux-gnu/" + driver)
            # Only substitute the pinned Mesa fixture in this private copy. Never access the network.
            script = (TOOLS / "package-runtime-bundle.sh").read_text()
            script = re.sub(r"^lfdevs_url=.*$", "lfdevs_url=" + local.as_uri(), script, flags=re.M)
            script = re.sub(r"^lfdevs_sha=.*$", "lfdevs_sha=" + sha(local), script, flags=re.M)
            self.assertNotIn("https://", script)
            out = folder / "out"
            subprocess.run(
                ["bash", "-s", "--", host, out, REV, TOOLS / "device-launch"],
                input=script,
                text=True,
                check=True,
                env=dict(os.environ, YUDI_GRAPHICS="b13"),
            )
            with tarfile.open(out / "yudi-host-runtime-linux-arm64.tar.gz") as tar:
                self.assertEqual(tar.extractfile("./GRAPHICS").read(), b"b13\n")
                for name in ("libxnu_m2v.so", "libdisplay_producer.so", "libvulkan.so.1", driver):
                    self.assertEqual(tar.extractfile("./lib/" + name).read(), (host / name).read_bytes())
