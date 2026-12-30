#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Compatibility entry for the installed standalone OrangeFox 16 build.
set -euo pipefail
[[ $# == 3 ]] || {
    echo 'usage: bash build-recovery.sh prepare|prepare-idle|build|verify FOX16 out/NEW_DIR' >&2
    exit 2
}
here=$(cd "$(dirname "$0")" && pwd -P)
repo=$(realpath -e "$here/../..")
case "$1" in
    prepare|prepare-idle) stage=prepare ;;
    build|verify) stage=$1 ;;
    *) echo 'Use prepare, build or verify for the standalone recovery image' >&2; exit 2 ;;
esac
exec bash "$repo/tools/reproduce/fox/build.sh" "$stage" "$2" \
    "${YUDI_FOX_DEVICE:-$repo/../yudi-orangefox/device-yudi-native}" \
    "${YUDI_FOX_PRIVATE:-$repo/private/native-26B123}" "$3"
