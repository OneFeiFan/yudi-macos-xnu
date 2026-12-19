#!/bin/bash
set -euo pipefail
. "$(dirname "$0")/../env.sh"
cd "$T10"
sha256sum --quiet -c diag.sha256
id=$(cat diag.id)
[[ "$id" =~ ^[a-z0-9][a-z0-9_-]{0,31}$ ]]
d=/data/local/tmp/yudi-combo-ring-$id
sha=$(cut -d' ' -f1 diag.sha256)

adb_device shell "test \"\$(getprop ro.product.device)\" = yudi && mkdir -m 700 $d-in"
adb_device push "$(adb_path "$PWD/diag.tar.gz")" "$d-in/diag.tar.gz"
adb_device shell -T "su -c 'sh -s'" <<REMOTE
set -eu
umask 077
mkdir -m 700 $d
cd $d
cp $d-in/diag.tar.gz .
echo '$sha  diag.tar.gz'|sha256sum -c -
mkdir diag
cd diag
tar xzf ../diag.tar.gz
sha256sum -c manifest >/dev/null
echo DIAG_STAGED
REMOTE
