#!/bin/bash
# SPDX-License-Identifier: MIT
# Build from the same offline inputs and apply the same fixes as the launcher.
set -euo pipefail
[[ $# == 2 ]] || { echo 'usage: metal.sh MacOSX26.1.sdk WORK' >&2; exit 2; }
SDK=$(realpath "$1")
export SDK
work=$(realpath "$2")
here=$(cd "$(dirname "$0")" && pwd)
exec bash "$here/metal-local.sh" "$work/release" "$work/TurnipMetal" "$work/inputs"
