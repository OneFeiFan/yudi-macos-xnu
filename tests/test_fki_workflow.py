"""Offline checks for the B13 installation workflow. No downloads or GitHub calls."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

try:
    import yaml
except ImportError:
    yaml = None


def workflow(name):
    path = Path(__file__).resolve().parents[1] / ".github/workflows" / (name + ".yml")
    return yaml.load(path.read_text(), Loader=yaml.BaseLoader)


@unittest.skipIf(yaml is None, "Install python3-yaml for local workflow checks")
class FkiWorkflow(unittest.TestCase):
    def test_intel_fallback_is_opt_in_and_b13_only(self):
        kit = workflow("install-kit")
        device = workflow("device-kit")
        metal = workflow("guest-metal")
        for cfg, event in ((kit, "workflow_dispatch"), (device, "workflow_call"), (metal, "workflow_call")):
            flag = cfg["on"][event]["inputs"]["b13_intel"]
            self.assertEqual((flag["type"], flag["default"]), ("boolean", "false"))
        self.assertEqual(kit["jobs"]["components"]["with"]["b13_intel"], "${{ inputs.b13_intel }}")
        self.assertEqual(device["jobs"]["guest"]["with"]["b13_intel"], "${{ inputs.b13_intel || false }}")
        self.assertEqual(metal["jobs"]["guest-metal"]["runs-on"],
                         "${{ inputs.graphics == 'b13' && inputs.b13_intel && 'macos-26-intel' || 'macos-26' }}")

    def test_profiles(self):
        jobs = workflow("install-kit")["jobs"]
        select = jobs["profile"]["steps"][0]["run"]
        host = workflow("host-display")["jobs"]["host-display"]
        prepare = next(step["run"] for step in host["steps"] if "prepare.py " in step.get("run", ""))
        pairs = {
            ("legacy", "contiguous"): ("0", "0"),
            ("b13", "contiguous"): ("0", "0"),
            ("b13", "fki-extents-v1"): ("1", "0"),
            ("b13", "fki-loans-v1"): ("1", "1"),
        }
        for graphics in ("legacy", "b13"):
            for memory in ("contiguous", "fki-extents-v1", "fki-loans-v1", "invalid"):
                with self.subTest(graphics=graphics, memory=memory), tempfile.TemporaryDirectory() as tmp:
                    output = Path(tmp) / "outputs"
                    env = dict(PATH=os.environ["PATH"], GITHUB_OUTPUT=str(output), RUNNER_TEMP=tmp,
                               GRAPHICS=graphics, MEMORY=memory)
                    result = subprocess.run(["bash", "-ec", select], env=env, cwd=tmp, capture_output=True)
                    expected = pairs.get((graphics, memory))
                    if not expected:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertFalse(output.exists())
                        continue
                    self.assertEqual(result.returncode, 0, result.stderr)
                    flags = dict(row.split("=") for row in output.read_text().splitlines())
                    self.assertEqual(flags, dict(extents=expected[0], loans=expected[1]))
                    env["YUDI_FKI_LOANS"] = flags["loans"]
                    # Capture the command line without fetching or building the renderer.
                    stub = 'python3() { printf "%s\\n" "$@"; }\n'
                    args = subprocess.check_output(["bash", "-ec", stub + prepare], env=env, cwd=tmp, text=True)
                    self.assertIn("tools/gpu-b13/prepare.py", args.splitlines())
                    self.assertEqual("--fki-loans" in args.splitlines(), expected[1] == "1")

    def test_paired_components_and_publication(self):
        jobs = workflow("install-kit")["jobs"]
        for name in ("components", "modules", "kernel"):
            job = jobs[name]
            self.assertEqual(job["needs"], "profile")
            flags = ("loans",) if name == "components" else ("loans", "extents")
            for flag in flags:
                self.assertEqual(job["with"]["fki_" + flag], "${{ needs.profile.outputs." + flag + " }}")
        self.assertEqual(workflow("device-kit")["jobs"]["host"]["with"]["fki_loans"],
                         "${{ inputs.fki_loans || '0' }}")
        for name, job in (("fki-modules", "fki"), ("hosted-kernel", "guest-kernel"), ("host-display", "host-display")):
            config = workflow(name)
            for key in (("fki_loans",) if name == "host-display" else ("fki_extents", "fki_loans")):
                self.assertEqual(config["on"]["workflow_call"]["inputs"][key]["default"], "0")
                self.assertEqual(config["jobs"][job]["env"]["YUDI_" + key.upper()],
                                 "${{ inputs." + key + " || '0' }}")
        publish = [s for s in jobs["assemble"]["steps"] if "dist/updates.py pack" in s.get("run", "")
                   or s.get("with", {}).get("name") == "yudi-release-assets"]
        self.assertEqual(len(publish), 2)
        for step in publish:
            self.assertEqual(step["if"], "${{ !inputs.memory_profile || inputs.memory_profile == 'contiguous' }}")


if __name__ == "__main__":
    unittest.main()
