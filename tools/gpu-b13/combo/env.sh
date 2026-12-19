#!/bin/bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")"
A=$(pwd -P)
export T10="$A/abc" G12="$A/abc" U="$A/bench"
export DEVICE='@SERIAL@'
if command -v adb >/dev/null; then ADB=adb; else ADB=adb.exe; fi
adb_device(){ "$ADB" -s "$DEVICE" "$@"; }
adb_path(){
    if [[ "$ADB" == adb.exe ]]; then wslpath -w "$1"; else printf '%s\n' "$1"; fi
}
export ADB
export -f adb_device adb_path
