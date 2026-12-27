#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-2.0-or-later
"""Use the paired XnuDrm relay with the two native C++ plugin test processes."""
from pathlib import Path
import os
import subprocess
import sys

out, src, *fixtures = map(Path, sys.argv[1:])
if len(fixtures) not in (1, 2):
    sys.exit("expected RED_AIR [SAMPLE_AIR]")
sample = len(fixtures) == 2
icd = os.environ.get("LVP_ICD", "/usr/share/vulkan/icd.d/lvp_icd.x86_64.json")
text = (src / "check-window-pair.py").read_text()


def change(before, after):
    global text
    if text.count(before) != 1:
        raise ValueError("unexpected paired relay around " + repr(before))
    text = text.replace(before, after)


# Keep the stock process and descriptor validation. A successful handoff
# must be the writer's original inode; an ordinary output is always distinct.
change(text[text.index("def check_primary_plane"):text.index("def run(folder, icd):")], "")
change("        procs=[]", """        surface = stack.enter_context(tempfile.TemporaryFile())
        surface.truncate(16384)
        procs=[]""")
change("start([sys.executable,__file__,folder,role,str(sync.fileno())],user,sync)",
       """start([folder/'surface-test', role, str(sync.fileno()),
                                str(surface.fileno()), *sys.argv[3:]],user,sync,surface)""")
change("matched==1 and ino!=source", "matched==ordinary+1 and ino!=source")
change("matched==2 and ordinary==1", "matched==5 and ordinary==4")
change(text[text.index("        print('PASS same file,"):],
       """        print('surface pair: 5/5 original inodes, 4 independent destinations')
run(Path(sys.argv[1]), Path(sys.argv[2]))
""")
relay = out / "surface-relay.py"
relay.write_text(text)
log = out / "surface.log"
with log.open("w") as stream:
    result = subprocess.run([sys.executable, "-B", relay, out, icd, *fixtures],
                            env=dict(os.environ, ASAN_OPTIONS="detect_leaks=1:halt_on_error=1",
                                     XDG_RUNTIME_DIR=str(out.resolve())),
                            stdout=stream, stderr=subprocess.STDOUT, timeout=65)
lines = log.read_text().replace("\\n", "\n")
if result.returncode:
    sys.exit(lines[-2200:])
specific = (("B13 model sampled AIR seed=", 4), ("direct B13 sample uploads=4", 1)) if sample else (
    ("B13 model surface seed=", 3), ("guest claim model seed=4 readback=ok", 1))
for item, count in (*specific, ("pinned=0", 1),
                    ("pending=0 dead=0 deferred=0", 2), ("renderer_error=0", 2),
                    ("direct B13 retained=0", 2), ("failures=0", 2),
                    ("surface pair: 5/5 original inodes", 1),
                    ("guest claim model seed=5 pixel-mismatch=refused", 1)):
    if lines.count(item) < count:
        sys.exit(f"missing {item} evidence, see {log}")
for line in lines.splitlines():
    if line.startswith(("guest claim model", "B13 model", "surface pair", "ring drain", "wire grants=",
                        "ring session", "window handoff", "direct B13")):
        print(line)
