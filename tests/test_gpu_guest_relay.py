"""Exercise the Android guest-event relay without a tablet or a live collector."""
import subprocess
import tempfile
import unittest
from pathlib import Path

RELAY = (Path(__file__).resolve().parents[1] /
         "source/yudi-integration/diagnostics/forward-gpu-guest-log.sh")


class GuestRelay(unittest.TestCase):
    def consume(self, *lines):
        data = "".join(f"[ 12.5] fki: darwin console: {line}\n"
                       if line.startswith("YUDI_SCANOUT_READ ") else
                       f"[ 12.5] fki: darwin console: YUDI_GUEST_LIVE combo {line}\n"
                       for line in lines)
        with tempfile.TemporaryDirectory() as tmp:
            collector = Path(tmp) / "capture.sh"
            collector.write_text("printf '%s %s %s\\n' \"$1\" \"$2\" \"$3\"\n")
            result = subprocess.run(["sh", str(RELAY), "consume", "combo", str(collector)],
                                    input=data, text=True, capture_output=True, check=True)
        return result.stdout.splitlines()

    anchor = "anchor guest_epoch_s=1797147835 guest_tz=+0000"
    ready = "stream_ready source=logger_probe"

    @staticmethod
    def event(seq, what, process="WindowServer"):
        return (f"event guest_seq={seq} guest_wall=2026-12-13T08:00:06.676 "
                f"guest_process={process}[205:38c] guest_event={what}")

    write = ("scanout_write YUDI_SCANOUT_WRITE sid=3 seed=1968 t=101/112 "
             "fp=b7b6262b lit=64 w=1280 h=800 pitch=5120 ok=1")
    read = ("YUDI_SCANOUT_READ sid=3 seed=1968/1968 serial=3931 t=117/144 "
            "fp=6011ea19 lit=64 w=1280 h=800 pitch=5120")

    def test_window_events_must_come_from_windowserver(self):
        for suffix in ("root", "sample"):
            msg = f"window_{suffix} YUDI_WINDOW_{suffix.upper()} count=1 sid=44 seed=0 bytes=2048"
            rows = self.consume(self.anchor, self.ready,
                                self.event(9, msg, "com.apple.WebKit.GPU"),
                                self.event(8, msg.replace("sid=44", "sid=0")),
                                self.event(7, msg + " trailing"), self.event(1, msg))
            events = [row for row in rows if "guest_event=window_" in row]
            self.assertEqual(len(events), 1, rows)
            self.assertIn("guest_seq=1 ", events[0])

    def test_first_changed_sample_wins_in_either_arrival_order(self):
        write = self.event(1, self.write)
        for pair in [(self.read, write), (write, self.read)]:
            rows = self.consume(self.anchor, self.ready, *pair, self.read,
                                self.event(2, "ca_fence_timeout fence=123"))
            faults = [row for row in rows if row.startswith("guest-fault ")]
            self.assertEqual(len(faults), 1)
            self.assertIn("guest_event=scanout_sample_changed sid=3 seed=1968", faults[0])
            self.assertIn("serial=3931 write_fp=b7b6262b read_fp=6011ea19", faults[0])

    def test_identifies_first_changed_boundary(self):
        for sample, expected in [
            ("6011ea19/6011ea19", "before_copy"),
            ("b7b6262b/6011ea19", "source_changed"),
            ("b7b6262b/b7b6262b", "slot_differs"),
        ]:
            with self.subTest(sample=sample):
                read = self.read + " src=" + sample
                rows = self.consume(self.anchor, self.ready, read, self.event(1, self.write))
                faults = [row for row in rows if row.startswith("guest-fault ")]
                self.assertEqual(len(faults), 1)
                self.assertIn("boundary=" + expected, faults[0])
        read = self.read.replace("1968/1968", "1968/1969") + " src=6011ea19/6011ea19"
        rows = self.consume(self.anchor, self.ready, read)
        self.assertIn("boundary=seed_changed", rows[-1])

    def test_stable_and_incomplete_source_samples(self):
        for suffix in ["b7b6262b/b7b6262b", "6011ea19/123"]:
            read = self.read.replace("6011ea19", "b7b6262b") + " src=" + suffix
            rows = self.consume(self.anchor, self.ready, self.event(1, self.write), read)
            self.assertFalse(any(row.startswith("guest-fault ") for row in rows))

    def test_matching_or_incomparable_frames_do_not_trigger(self):
        for old, new in [("6011ea19", "b7b6262b"), ("1968/1968", "1968/1969"),
                         ("1968/1968", "1969/1969"), ("sid=3", "sid=67"),
                         ("w=1280", "w=1200"), ("117/144", "110/144"),
                         ("117/144", "150/144"), ("6011ea19", "abc")]:
            with self.subTest(new=new):
                rows = self.consume(self.anchor, self.ready, self.event(1, self.write),
                                    self.read.replace(old, new))
                self.assertFalse(any(row.startswith("guest-fault ") for row in rows))

    def forward(self, *lines):
        script = subprocess.check_output(
            ["sh", str(RELAY), "guest-script", "combo", "10"], text=True)
        self.assertIn('process == "Dock" OR process == "WindowManager"', script)
        self.assertIn('eventMessage BEGINSWITH "fence tx observer "', script)
        awk = script.split(' -v probe="$probe" \'', 1)[1].split("' < \"$tmp/stream\"", 1)[0]
        result = subprocess.run(["awk", "-v", "run=combo", awk], input="\n".join(lines) + "\n",
                                check=True, capture_output=True, text=True)
        return [row.removeprefix("YUDI_GUEST_LIVE combo ") for row in result.stdout.splitlines()]

    def test_skylight_can_precede_ca_or_arrive_alone(self):
        ws = ("2026-12-17 04:19:21.986 E  WindowServer[199:2e3] "
              "[com.apple.SkyLight:default] transaction 648 timed out")
        app = ("2026-12-17 04:20:33.445 E  Finder[365:775] "
               "[com.apple.SkyLight:default] SLSTransaction decode timed out error 268451843")
        ca = ("2026-12-17 04:20:36.676 E  WindowServer[199:3a4] "
              "[com.apple.coreanimation:Render] timed out fence 854698492432")
        for lines, expected in [([ws, app, ca], "sl_transaction_timeout transaction=648"),
                                ([app, ca], "sl_decode_timeout error=268451843"),
                                ([ws], "sl_transaction_timeout transaction=648")]:
            rows = self.consume(self.anchor, *self.forward(*lines))[2:]
            self.assertEqual([r.split()[0] for r in rows], ["note"] * len(lines))
            self.assertTrue(rows[0].endswith(expected))
        noise = [ws.replace("648", "pending"), ws.replace("default", "other"), app+" extra",
                 app.replace("Finder", "WindowServer"), ws.replace("WindowServer", "Finder"),
                 app.replace("268451843", "01234567890")]
        self.assertEqual(self.forward(*noise), [])
        rows = self.consume(self.anchor, self.ready, self.event(4, "recovery_failed", "Finder"),
                            self.event(5, "sl_decode_timeout error=2"),
                            self.event(6, "sl_transaction_timeout transaction=45", "Finder"),
                            self.event(7, "sl_decode_timeout error=3 extra=0", "Finder"),
                            self.event(8, "sl_transaction_timeout transaction=abc"),
                            self.event(1, "sl_decode_timeout error=2", "Finder"))
        self.assertEqual(len(rows), 3)
        self.assertTrue(rows[-1].startswith("note "))
        program = subprocess.check_output(["sh", str(RELAY.with_name("collect-gpu-guest-incident.sh")),
                                           "guest-command", "combo", "sample"], text=True)
        awk = program.split(' -v mark="$mark" \'', 1)[1].split("' " + '"$tmp/messages"', 1)[0]
        out = subprocess.run(["awk", "-v", "mark=case", awk],
                             input="\n".join([ws, app, ca, *noise])+"\n",
                             text=True, check=True, capture_output=True)
        self.assertEqual(out.stdout.splitlines(), ["case record " + e for e in (ws, app, ca)])

    def test_client_timeout_before_or_without_server_timeout(self):
        dock = "2026-12-17 00:26:39.649 E  Dock[359:4495] [com.apple.coreanimation:Render] "
        wm = "2026-12-17 00:26:39.653 E  WindowManager[358:3c6f] [com.apple.coreanimation:Render] "
        ws = "2026-12-17 00:26:39.830 E  WindowServer[172:3a5] [com.apple.coreanimation:Render] "
        first = dock + "fence tx observer 491b timed out after 0.600000"
        second = wm + "fence tx observer bd93 timed out after 0.600000"
        server = ws + "timed out fence 738734375571"
        for lines, expected in [([first, second, server], "491b"), ([second], "bd93"),
                                ([first, second], "491b")]:
            forwarded = self.forward(*lines)
            rows = self.consume(self.anchor, *forwarded)
            self.assertEqual(len(rows), 2 + len(lines))
            self.assertEqual([r.split()[0] for r in rows[2:]], ["note"] * len(lines))
            self.assertTrue(rows[2].endswith("ca_observer_timeout observer=" + expected + " seconds=0.600000"))
            if server in lines:
                self.assertTrue(rows[-1].endswith("ca_fence_timeout fence=738734375571"))

    def test_cursor_transaction_timeout_and_history(self):
        ca = "[com.apple.coreanimation:Render] "
        cur = "2026-12-17 12:26:51.131 E  CursorUIViewService[485:6ac3] " + ca
        client = cur + "fence tx observer e763 timed out after 0.600000"
        server = ("2026-12-17 12:26:51.020 E  WindowServer[191:39d] " + ca
                  + "timed out fence 820338754107")
        for pair in [(server, client), (client, server)]:
            rows = self.consume(self.anchor, *self.forward(*pair))
            self.assertEqual([r.split()[0] for r in rows], ["note"] * 4)
            self.assertIn("guest_event=ca_observer_timeout observer=e763 seconds=0.600000",
                          rows[2 if pair[0] == client else 3])
        invalid = [client + " extra", client.replace("Render", "Other"),
                   client.replace("e763", "x"), client.replace("0.600000", "0.000000")]
        unrelated = client.replace("CursorUIViewService", "OtherClient")
        self.assertFalse(self.forward(unrelated, *invalid))
        wrong = self.event(55, "recovery_failed", "CursorUIViewService")
        rows = self.consume(self.anchor, self.ready, wrong, self.forward(client)[-1])
        self.assertEqual(len(rows), 3)
        self.assertTrue(rows[-1].startswith("note "))
        script = subprocess.check_output(["sh", str(RELAY), "guest-script", "combo", "10"], text=True)
        self.assertIn('process == "CursorUIViewService"', script)
        history = subprocess.check_output(["sh", str(RELAY.with_name("collect-gpu-guest-incident.sh")),
                                          "guest-command", "combo", "sample"], text=True)
        self.assertIn('category == "Render"', history)
        awk = history.split(' -v mark="$mark" \'', 1)[1].split("' " + '"$tmp/messages"', 1)[0]
        lines = [client, unrelated, *invalid]
        out = subprocess.run(["awk", "-v", "mark=case", awk], input="\n".join(lines) + "\n",
                             text=True, capture_output=True, check=True)
        self.assertEqual(out.stdout.splitlines(), ["case record " + s for s in lines[:2]])

    def test_window_preparation_timeout_can_precede_server_failure(self):
        login = ("2026-12-17 02:54:40.866 Df loginwindow[171:26a] [com.apple.loginUI:Windows] "
                 "-[LUI2MultiWindowController prepareWindowsWithCompletion:]_block_invoke_2:722: timed out")
        ws = ("2026-12-17 02:54:42.704 E  WindowServer[187:383] [com.apple.coreanimation:Render] "
              "timed out fence 803158885284")
        self.assertEqual(self.forward(login.replace("Windows]", "Other]"), login + " extra",
                                      login.replace("loginwindow", "Finder"),
                                      login.replace("_block_invoke_2", " unrelated data")), [])
        forwarded = self.forward(login, ws)
        self.assertEqual(len(forwarded), 3)
        self.assertTrue(forwarded[1].endswith("guest_process=loginwindow[171:26a] "
                                              "guest_event=lock_prepare_timeout"))
        self.assertNotIn("prepareWindows", forwarded[1])
        for lines, first in [([login, ws], "lock_prepare_timeout"), ([ws, login], "ca_fence_timeout")]:
            rows = self.consume(self.anchor, *self.forward(*lines))
            self.assertEqual([row.split()[0] for row in rows], ["note"] * 4)
            self.assertIn("guest_event=" + first, rows[2])

    def test_irrelevant_login_event_cannot_move_sequence(self):
        event = "lock_prepare_timeout"
        rows = self.consume(self.anchor, self.ready, self.event(8, event),
                            self.event(9, "recovery_failed", "loginwindow"),
                            self.event(10, event + " extra", "loginwindow"),
                            self.event(1, event, "loginwindow"))
        self.assertEqual(len(rows), 3)
        self.assertTrue(rows[-1].startswith("note "))
        self.assertTrue(rows[-1].endswith(event))

    def test_ignore_malformed_or_unrelated_observers(self):
        line = ("2026-12-17 00:32:38.785 E  Dock[359:5e80] [com.apple.coreanimation:Render] "
                "fence tx observer 1090b timed out after 0.600000")
        self.assertEqual(self.forward(line.replace("Dock", "Finder"), line.replace("Render", "Other"),
                                      line.replace("1090b", "invalid"), line + " extra",
                                      line.replace("0.600000", "0.000000")), [])
        event = "ca_observer_timeout observer=1090b seconds=0.600000"
        rows = self.consume(self.event(5, event, "Dock"), self.anchor, self.ready,
                            self.event(8, event, "WindowServer"), self.event(9, "recovery_failed", "Dock"),
                            self.event(12, event+" extra", "WindowManager"),
                            self.event(13, event.replace("1090b", "oops"), "WindowManager"),
                            self.event(14, event.replace("0.600000", "0.0"), "Dock"),
                            self.event(1, event, "Dock"), self.event(1, event, "Dock"))
        self.assertEqual(len(rows), 3)
        self.assertTrue(rows[-1].startswith("note "))
        self.assertTrue(rows[-1].endswith(event))

    def test_upload_samples_do_not_exhaust_recovery_budget(self):
        prefix = "2026-12-17 00:32:38.785 I  WindowServer[172:3a5] "
        marker = prefix + "YUDI_COMMAND_UPLOAD bytes=4096 calls=12 unmerged=30"
        rows = self.consume(self.anchor, *self.forward(marker + " joined=5", *([marker]*69), prefix + "event=device_lost"))
        self.assertTrue(any("guest_event=command_upload " in r and r.endswith(" joined=5") for r in rows))
        self.assertTrue(any(r.endswith("guest_event=device_lost") for r in rows))
        self.assertTrue(rows[-1].endswith("dropped guest_event=command_upload count=58"))
        self.assertTrue(all(r.startswith("note ") for r in rows))

    def test_only_this_runs_logger_can_finish_relay(self):
        script = subprocess.check_output(
            ["sh", str(RELAY), "guest-script", "alpha", "60"], text=True)
        self.assertIn('eventMessage == \\"$probe.DONE\\"', script)
        awk = script.split(' -v probe="$probe" \'', 1)[1].split("' < \"$tmp/stream\"", 1)[0]
        probe = "YUDI_GPU_RELAY_PROBE_alpha"
        stamp = "2026-12-17 06:48:30.000 Df "
        lines = [stamp + "logger[4:3] " + probe,
                 stamp + "logger[4:3] " + probe + "2.DONE",
                 stamp + "Finder[4:3] " + probe + ".DONE",
                 stamp + "logger[4:3] " + probe + ".DONE2",
                 stamp + "WindowServer[4:3] [com.apple.SkyLight:default] transaction 111 timed out",
                 stamp + "logger[4:3] " + probe + ".DONE",
                 stamp + "WindowServer[4:3] [com.apple.SkyLight:default] transaction 222 timed out"]
        out = subprocess.run(["awk", "-v", "run=alpha", "-v", "probe="+probe, awk],
                             check=True, text=True, input="\n".join(lines)+"\n",
                             capture_output=True).stdout
        self.assertIn("stream_ready source=logger_probe", out)
        self.assertIn("transaction=111", out)
        self.assertNotIn("transaction=222", out)

    def test_complete_relay_after_host_and_history_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "history.sh"
            src = RELAY.with_name("collect-gpu-guest-incident.sh").read_text()
            src = src.replace("/data/local/tmp/xnu-native-e2e-test", tmp)
            src = src.replace("/sys/module/xnu/parameters/console_in", str(root / "selected"))
            script.write_text(src)
            console = root / "console"
            console.touch()
            (root / "selected").write_text(str(console)+"\n")
            env = {"PATH": "/usr/bin:/bin", "YUDI_GPU_DIAG_CONSOLE": str(console)}
            for run in ("normal", "incident"):
                path = root / "first-fault" / run
                path.mkdir(parents=True)
                (path / "finished").touch()
                if run == "incident":
                    (path / "incident").touch()
                    (path / "guest-incident-history.log").write_text("retained\n")
                command = ["sh", str(script), "await", run, "3"]
                subprocess.run(command, env={"PATH": env["PATH"]}, check=True, timeout=4)
                self.assertEqual(console.read_text(), "")
                subprocess.run(command, env=env, check=True, timeout=4)
                self.assertEqual(console.read_text(),
                                 f"/usr/bin/logger -t yudi-gpu YUDI_GPU_RELAY_PROBE_{run}.DONE\n")
                console.write_text("")

    def test_guest_console_must_match_active_work_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "history.sh"
            src = RELAY.with_name("collect-gpu-guest-incident.sh").read_text()
            src = src.replace("/data/local/tmp/xnu-native-e2e-test", tmp)
            src = src.replace("/sys/module/xnu/parameters/console_in", str(root / "selected"))
            script.write_text(src)
            old, current = root / "console", root / "other"
            old.write_text("keep\n")
            current.touch()
            (root / "selected").write_text(str(current) + "\n")
            command = ["sh", str(script), "console-send", "combo"]
            env = {"PATH": "/usr/bin:/bin"}
            denied = subprocess.run(command, input="probe\n", text=True, env=env, capture_output=True)
            self.assertNotEqual(denied.returncode, 0)
            self.assertIn("does not match", denied.stderr)
            self.assertFalse((root / ".guest-console-incomplete").exists())
            env["YUDI_GPU_DIAG_CONSOLE"] = str(current)
            subprocess.run(command, input="probe\n", text=True, env=env, check=True, timeout=4)
            self.assertEqual(old.read_text(), "keep\n")
            self.assertEqual(current.read_text(), "probe\n")

    def test_history_keeps_unlock_start_independently_of_recovery_limit(self):
        program = subprocess.check_output(
            ["sh", str(RELAY.with_name("collect-gpu-guest-incident.sh")), "guest-command",
             "combo", "sample"], text=True)
        label = "Committing coordinated transition for kSLSCoordinatedScreenUnlockNotificationName"
        self.assertIn('eventMessage == "' + label + '"', program)
        awk = program.split(' -v mark="$mark" \'', 1)[1].split("' " + '"$tmp/messages"', 1)[0]
        prefix = "2026-12-17 01:01:50.523 Df Dock[360:77c] "
        data = [prefix + "[com.apple.wallpaper:dock] " + label] + [prefix + "noise"]*50
        proc = subprocess.run(["awk", "-v", "mark=case", awk], input="\n".join(data)+"\n",
                              check=True, text=True, capture_output=True)
        self.assertIn(label, proc.stdout)
        self.assertIn("dropped kind=dock_recovery records=10", proc.stdout)

    def test_lock_history_keeps_only_specific_loginwindow_edges(self):
        script = RELAY.with_name("collect-gpu-guest-incident.sh")
        program = subprocess.check_output(["sh", str(script), "guest-command",
                                           "combo", "sample"], text=True)
        awk = program.split(' -v mark="$mark" \'', 1)[1].split("' " + '"$tmp/messages"', 1)[0]
        login = "2026-12-17 02:54:40.866 Df loginwindow[171:26a] "
        dock = "2026-12-17 02:54:42.356 Df Dock[362:767] "
        ui = "-[LWDefaultScreenLockUI _raiseLockUI] | "
        prepare = "-[LUI2MultiWindowController prepareWindowsWithCompletion:]"
        self.assertIn('eventMessage BEGINSWITH "' + prepare + '"', program)
        self.assertIn('eventMessage ENDSWITH "timed out"', program)
        windows = login + "[com.apple.loginUI:Windows] "
        standard = login + "[com.apple.loginwindow.logging:Standard] "
        expected = [windows + prepare + "_block_invoke_2:722: timed out"]
        for label in ("activate loginwindow", "setEnabled:YES", "show windows"):
            self.assertIn('eventMessage == "' + ui + label + '"', program)
            expected.append(standard + ui + label)
        for mode in ("Lock", "Unlock"):
            for verb in ("Committing", "Continuing"):
                label = f"{verb} coordinated transition for kSLSCoordinatedScreen{mode}NotificationName"
                self.assertIn('eventMessage == "' + label + '"', program)
                expected.append(dock + label)
        data = expected + [standard + ui + "other", windows + prepare + " other timed out"]
        data += [dock + "noise", "2026-12-17 02:54:44.001 Df WindowServer[187:708] noise"] * 60
        result = subprocess.run(["awk", "-v", "mark=case", awk], input="\n".join(data)+"\n",
                                text=True, capture_output=True, check=True).stdout
        records = [line[len("case record "):] for line in result.splitlines()
                   if line.startswith("case record ") and not line.endswith("noise")]
        self.assertEqual(records, expected)
        self.assertIn("dropped kind=dock_recovery records=20", result)
        self.assertIn("dropped kind=recovery records=20", result)

    def test_fence_notes_preserve_first_fault_for_recovery_failure(self):
        first = self.event(187, "ca_fence_timeout fence=880468296382")
        later = self.event(292, "ca_fence_timeout fence=880468296442")
        result = self.consume(self.anchor, self.ready, first, first, later,
                              self.event(293, "recovery_failed"), self.event(294, "recovery_failed"))
        self.assertEqual([row.split()[0] for row in result],
                         ["note"] * 4 + ["guest-fault", "note"])
        self.assertTrue(result[4].endswith("guest_event=recovery_failed"))
        self.assertTrue(result[2].endswith(first))
        self.assertTrue(result[3].endswith(later))

    def test_recovery_failure_keeps_priority_if_first(self):
        result = self.consume(self.anchor, self.ready, self.event(1, "recovery_failed"),
                              self.event(2, "ca_fence_timeout fence=0x42"))
        self.assertEqual([row.split()[0] for row in result],
                         ["note", "note", "guest-fault", "note"])

    def test_only_well_formed_windowserver_timeout_is_recorded(self):
        result = self.consume(self.event(1, "ca_fence_timeout fence=123"),
                              self.anchor, self.ready,
                              self.event(2, "ca_fence_timeout fence=1", "com.apple.WebKit.GPU"),
                              self.event(3, "ca_fence_timeout fence=invalid"),
                              self.event(4, "ca_fence_timeout fence=1 extra=wrong"),
                              self.event(5, "scanout_write sid=3"),
                              self.event(6, "ca_fence_timeout fence=0x42"))
        self.assertEqual(len(result), 4)
        self.assertTrue(all(r.startswith("note ") for r in result))
        self.assertTrue(result[-1].endswith(self.event(6, "ca_fence_timeout fence=0x42")))

    def test_warning_burst_does_not_mask_a_changed_frame(self):
        warnings = [
            self.event(1, "lock_prepare_timeout", "loginwindow"),
            self.event(2, "ca_observer_timeout observer=10203 seconds=0.600000", "Dock"),
            self.event(3, "ca_fence_timeout fence=768799146876"),
            self.event(4, "sl_transaction_timeout transaction=674"),
            self.event(5, "sl_decode_timeout error=268451843", "Finder"),
        ]
        rows = self.consume(self.anchor, self.ready, *warnings, self.event(6, self.write),
                            self.read, self.event(7, "recovery_failed"))
        self.assertTrue(all(r.startswith("note ") and r.endswith(event)
                            for r, event in zip(rows[2:7], warnings)))
        faults = [r for r in rows if r.startswith("guest-fault ")]
        self.assertEqual(len(faults), 1)
        self.assertIn("guest_event=scanout_sample_changed", faults[0])
        self.assertTrue(rows[-1].endswith("guest_event=recovery_failed"))


if __name__ == "__main__":
    unittest.main()
