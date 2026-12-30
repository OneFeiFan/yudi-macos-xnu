#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# A private virtual source path makes compiler/file macros match the build.
set -euo pipefail
umask 022
base=$(realpath -e "$1")
work=$(realpath -e "$2")
shift 2
jobs=${YUDI_FOX_JOBS:-4}
[[ $jobs =~ ^[1-9][0-9]*$ && $jobs -le 16 && $UID != 0 ]]
alias=$(mktemp -d /tmp/yudi-fox.XXXXXXXX)
trap 'rmdir "$alias"' EXIT
unshare -Urm --propagation private bash -euo pipefail -s -- "$base" "$work" "$alias" \
    "$(id -u)" "$(id -g)" "$jobs" "$@" <<'OUTER'
base=$1
w=$3
mount --bind "$2" "$w"
src="$w/src"
mount -t overlay overlay -o "userxattr,lowerdir=$base,upperdir=$w/upper,workdir=$w/layer" "$src"
mkdir -p "$src/out"
mount --bind "$w/objects" "$src/out"
if [[ ${7-} == --configure ]]; then
    for f in bootstrap/command.go bootstrap/bootstrap.go context.go; do
        mount --bind "$w/blueprint/$f" "$src/build/blueprint/$f"
        mount -o remount,bind,ro "$src/build/blueprint/$f"
    done
fi
for d in bootable/recovery device/xiaomi/yudi system/vold; do
    if [[ ${7-} == --configure ]]; then
        gitdir="$w/gits/${d##*/}"
        mkdir "$gitdir"
        alt="$w/inputs/$d/.git/objects/info/alternates"
        mount --bind "$(cat "$alt")" "$gitdir"
        mount -o remount,bind,ro "$gitdir"
        printf '%s\n' "$gitdir" > "$alt"
    fi
    mount --bind "$w/inputs/$d" "$src/$d"
    mount -o remount,bind,ro "$src/$d"
done
while IFS= read -r -d '' file; do
    rel=${file#"$w/ref-files/"}
    [[ -f "$src/$rel" && $(realpath "$src/$rel") == "$src/$rel" ]]
    mount --bind "$file" "$src/$rel"
    mount -o remount,bind,ro "$src/$rel"
done < <(find "$w/ref-files" -type f -print0)
# This filesystem exists only in this process tree. The original source
# path need not exist. A local tree at the same path cannot supply files.
orig=/home/test/projects/yudi-macos-xnu/out/fox-image-1227/candidate/src
cd "$w"
mount -t tmpfs tmpfs /home
mkdir -p "$orig"
mount --rbind "$src" "$orig"
cd "$orig"
jdk="$orig/prebuilts/jdk/jdk21/linux-x86"
[[ -x "$jdk/bin/java" ]]
if [[ ${7-} == --configure ]]; then
    exec unshare --map-user="$4" --map-group="$5" env -i HOME="$w/home" USER=test \
        SHELL=/bin/bash JAVA_HOME="$jdk" PATH="$jdk/bin:/usr/local/bin:/usr/bin:/bin" LC_ALL=C.UTF-8 TERM=dumb \
        GIT_CEILING_DIRECTORIES="${orig%/src}" BUILD_HOSTNAME="$(cat "$w/host")" \
        GOMAXPROCS=2 GOGC=25 GOMEMLIMIT=2688MiB FOX_BUILD_DEVICE=yudi \
        BUILD_DATETIME=1798357415 OUT_DIR="$orig/out" YUDI_FOX_JOBS="$6" YUDI_WORK="$w" \
        bash --noprofile --norc -c '
            source build/envsetup.sh || exit 1
            lunch twrp_yudi-bp2a-eng || exit 1
            m --skip-ninja -j"$YUDI_FOX_JOBS" adbd recoveryimage || exit 1
            python3 -IB "$YUDI_WORK/recipe.py" regenerate "$YUDI_WORK/new-recipe"
        '
fi
# The vendor hooks source /tmp/$device/fox_env.sh. Give them a clean
# namespace, the original Android product and pinned git-archive metadata.
# Never source settings from the host or create a ZIP for device flashing.
mkdir -p /home/test/fox-build-home
mount -t tmpfs -o mode=1777 tmpfs /tmp
mkdir /tmp/yudi
cat >/tmp/yudi/fox_env.sh <<'FOXENV'
export FOX_CURRENT_DEV_STR='2026-10-01 (0f7831d)'
export FOX_DISABLE_UPDATEZIP=1
FOXENV
exec unshare --map-user="$4" --map-group="$5" env -i HOME=/home/test/fox-build-home USER=test JAVA_HOME="$jdk" PATH="$jdk/bin:/usr/local/bin:/usr/bin:/bin" \
    SHELL=/bin/bash LC_ALL=C.UTF-8 TZ=Asia/Shanghai TERM=dumb GIT_CEILING_DIRECTORIES="$orig" \
    GOMAXPROCS=2 GOMEMLIMIT=2688MiB BUILD_DATETIME=1798357415 \
    OUT="$orig/out/target/product/yudi" TARGET_PRODUCT=twrp_yudi \
    OUT_DIR="$orig/out" prebuilts/build-tools/linux-x86/bin/ninja -j"$6" -o usesphonyoutputs=yes \
    -f "$orig/out/combined-twrp_yudi.ninja" "${@:7}" adbd recoveryimage
OUTER
