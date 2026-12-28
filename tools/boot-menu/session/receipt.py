#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Add durable session transitions to the REC launcher, leaving old kits reproducible."""
from pathlib import Path
import runpy

HERE = Path(__file__).resolve().parent
SAFETY = runpy.run_path(str(HERE.parent/'restore-safety/stage.py'))
BASE = 'e7e19d2d8c037d0fcde47a4bd88ec4f12ac823924f518dfa1c80219bd67f8736'
WAKE = '786e52c1e0a61cf0aae0dd74c5cca0cff4b9af6a7cfc2dcb2f0b968d10b93c99'


def writer(text):
    if SAFETY['digest'](text) not in (BASE, WAKE):
        raise ValueError('review changed REC launcher')
    def change(old, new):
        nonlocal text
        if text.count(old) != 1:
            raise ValueError('ambiguous or absent receipt transition '+old[:40])
        text = text.replace(old, new)

    # There is no daemon or per-frame IO. The diagnostic is not an authority
    # to stop, start or switch a guest. Never truncate the last good record.
    change('    mv -f "$tmp" "$dst" || exit 1\n    trap - EXIT',
           '''    fsync "$tmp" || exit 1
    mv -f "$tmp" "$dst" || exit 1
    trap - EXIT
    fsync "$r" || exit 1''')
    change('    record "$1" "$2" || echo YUDI_RECOVERY_RESULT_UNAVAILABLE >&2',
           '''    record "$1" "$2" || echo "YUDI_RECOVERY_RESULT_UNAVAILABLE step=$step status=$1" >&2''')
    # A previous kit can already be selected when the ramdisk is replaced.
    # Reject it before running its wrapper, even if invoked outside the GUI.
    key = 'rev=kit-$(printf %.16s "$sha")'
    change(key, '[ "$sha" != "' + SAFETY['FAILED'] + '" ] || error known-failed-launcher\n' + key)
    # Keep halt-unconfirmed associated with monitor for existing diagnostics.
    # Record an explicit request *before* the blocking call. Once failed, the
    # first failure wins over both later stop attempts and cleanup.
    marker = '        asked=1\n        if sh "$bin/yudi-stop.sh"'
    change(marker, '''        asked=1
        if [ -z "$first_error" ]; then
            if [ -f "$work/stop" ]; then step=stop; else step=gesture; fi
            publish running none
            step=monitor
        fi
        if sh "$bin/yudi-stop.sh"''')
    return text
