#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-or-later
# Run only on prepared sources of the direct server and test CLI.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
python3 -B - "$here/tu-profile.h" "$1/proto.h" <<'PY'
from pathlib import Path
import sys
profile, proto = map(Path, sys.argv[1:])
text = proto.read_text()
tag = '#define XR_VERSION 0x59440004u'
if text.count(tag) != 1:
    raise SystemExit('review changed B13 OPEN version')
proto.write_text(text.replace(tag, profile.read_text() + '#define XR_VERSION YUDI_TU_VERSION'))
PY
