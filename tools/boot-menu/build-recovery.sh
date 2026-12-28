#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
# Work entirely in a private mount namespace. The checkout provided as an
# input remains a read-only overlay lowerdir. A build is never a flash step.
set -euo pipefail
die() { printf '%s\n' "$*" >&2; exit 1; }
[[ $# == 3 || ( $# == 4 && $1 == export-joint && -n $4 ) ]] ||
    die "usage: bash build-recovery.sh prepare|prepare-idle|build|verify|export-joint FOX16 out/NEW_DIR [local-recovery.img]"
here=$(cd "$(dirname "$0")" && pwd -P)
repo=$(cd "$here/../.." && pwd -P)
base=$(realpath -e "$2")
w=$(realpath -m "$3")
[[ $UID != 0 && -d "$base/bootable/recovery" && -f "$base/build/envsetup.sh" ]] || die "Use an unprivileged user and an OrangeFox tree"
[[ $w == "$repo"/out/* && $w != "$base"/* && $base != "$w"/* ]] || die "Expected a separate project out/ directory"
[[ $w$base != *[!a-zA-Z0-9_./-]* ]] || die "Use plain paths for OverlayFS and Android build tools"
umask 022
kit=$w/kit
stage=$w/inputs
product=$w/objects/target/product/yudi
case "$1" in
    prepare|prepare-idle)
        options=()
        if [[ $1 == prepare-idle ]]; then options+=(--idle-mtp); fi
        [[ ! -e "$w" ]] || die "Use a new build directory"
        mkdir -p "$repo/out" "$(dirname "$w")"
        mkdir "$w"
        mkdir "$w"/{src,upper,layer,home,objects}
        python3 -B "$here/recovery-kit.py" --fox "$base/bootable/recovery" \
            --device "$base/device/xiaomi/yudi" --vold "$base/system/vold" --output "$kit" "${options[@]}"
        extract() {
            local name=$1 path=$2 rev
            rev=$(sed -n "s/^$name=//p" "$kit/REVISIONS")
            [[ $rev =~ ^[0-9a-f]{40}$ ]] || die "Missing pin for $name"
            mkdir -p "$stage/$path"
            git -C "$base/$path" archive "$rev" | tar xf - -C "$stage/$path"
            # OrangeFox reads the target commit for the version label. Never
            # expose the external checkout's active branch or writable index.
            local meta="$stage/$path/.git"
            git init --quiet --template= "$stage/$path"
            git -C "$base/$path" rev-parse --path-format=absolute --git-path objects > "$meta/objects/info/alternates"
            printf '%s\n' "$rev" > "$meta/HEAD"
            cp "$meta/HEAD" "$meta/shallow"
            git -C "$stage/$path" read-tree "$rev"
            [[ $(git -C "$stage/$path" rev-parse HEAD) == "$rev" ]]
        }
        extract recovery bootable/recovery
        extract device device/xiaomi/yudi
        extract vold system/vold
        export GIT_CEILING_DIRECTORIES="$stage"
        device=$stage/device/xiaomi/yudi
        apply() {
            local path=$1
            shift
            [[ $# == 1 ]] || die "Ambiguous patch"
            git -C "$stage/$path" apply --no-index --whitespace=nowarn "$1"
        }
        for n in 0002 0004 0005 0007; do
            apply bootable/recovery "$device"/patches/"$n"-*.patch
        done
        apply system/vold "$device"/patches/0006-*.patch
        apply bootable/recovery "$kit/yudi-orangefox-once.patch"
        if [[ $1 == prepare-idle ]]; then
            apply bootable/recovery "$kit/idle-mtp.patch"
        fi
        apply device/xiaomi/yudi "$kit/yudi-device-menu.patch"
        bin="$device/recovery/root/system/bin"
        mkdir -p "$bin"
        for file in "$kit"/device/xiaomi/yudi/recovery/root/system/bin/*; do
            dst="$bin/${file##*/}"
            [[ ! -e "$dst" && ! -L "$dst" ]] || die "Duplicate overlay target"
            install -m 0755 "$file" "$dst"
        done
        nice -n 17 python3 -B "$here/fox-inputs.py" "$base" "$stage/ref-files"
        (cd "$w" && find inputs -name .git -prune -o -type f -print0 | LC_ALL=C sort -z | xargs -0 sha256sum > inputs.sha256)
        printf '%s\n' "$base" > "$w/source"
        echo "YUDI_FOX_PREPARED $w"
        ;;
    build)
        jobs=${YUDI_FOX_JOBS-2}
        [[ $jobs =~ ^[1-9][0-9]*$ ]] || die "YUDI_FOX_JOBS must be a positive integer"
        [[ $(cat "$w/source") == "$base" ]] || die "Different OrangeFox input"
        (cd "$kit" && sha256sum --quiet -c SHA256SUMS)
        (cd "$w" && sha256sum --quiet -c inputs.sha256)
        nice -n 17 python3 -B "$here/fox-inputs.py" "$base" "$stage/ref-files" --revisions-only
        # Soong's bootstrap runs the graph builder under env -i. The outer
        # shell's heap settings otherwise disappear before the largest step.
        # Patch only the private mount, including for resumed builds.
        input="$base/build/blueprint/bootstrap/bootstrap.go"
        echo "2b658731ffc5e0fc1e94339d4d1e0d707d882a400496381478b8bc8b60502a26  $input" | sha256sum --quiet -c -
        sed 's/env -i \$env /env -i GOGC=25 GOMEMLIMIT=2688MiB GOMAXPROCS=2 $env /' "$input" > "$w/bootstrap.go.new"
        grep -Fq 'env -i GOGC=25 GOMEMLIMIT=2688MiB GOMAXPROCS=2 $env "$$BUILDER"' "$w/bootstrap.go.new"
        if ! cmp -s "$w/bootstrap.go.new" "$w/bootstrap.go"; then
            mv "$w/bootstrap.go.new" "$w/bootstrap.go"
        else
            rm "$w/bootstrap.go.new"
        fi
        # Apply the pinned Blueprint delta to two temporary files, never
        # the external source or its Git index. Preserve mtimes on resume.
        bash "$here/blueprint-lowmem.sh" "$base/build/blueprint" "$w/blueprint"
        uid=$(id -u)
        gid=$(id -g)
        # Preserve the small default. For larger builds let the scheduler
        # distribute Ninja workers across the caller's full CPU set.
        cpus=$(python3 -c 'import os,sys; ids=sorted(os.sched_getaffinity(0)); n=int(sys.argv[1]); print(",".join(map(str,ids[:n] if n<=2 else ids)))' "$jobs")
        printf 'YUDI_FOX_BUILD jobs=%s cpus=%s\n' "$jobs" "$cpus"
        exec taskset -c "$cpus" nice -n 17 ionice -c 3 unshare -Ur -m --propagation private -- \
          bash -euo pipefail -s -- "$base" "$w" "$uid" "$gid" "$jobs" <<'MOUNT'
base=$1
work=$2
src=$work/src
mount -t overlay overlay -o "userxattr,lowerdir=$base,upperdir=$work/upper,workdir=$work/layer" "$src"
mkdir -p "$src/out"
mount --bind "$work/objects" "$src/out"
for d in bootable/recovery device/xiaomi/yudi system/vold; do
    mount --bind "$work/inputs/$d" "$src/$d"
    mount -o remount,bind,ro "$src/$d"
done
while IFS= read -r -d '' file; do
    rel=${file#"$work/inputs/ref-files/"}
    [[ -f "$src/$rel" && $(realpath "$src/$rel") == "$src/$rel" ]]
    mount --bind "$file" "$src/$rel"
    mount -o remount,bind,ro "$src/$rel"
done < <(find "$work/inputs/ref-files" -type f -print0)
for rel in bootstrap/command.go context.go; do
    bp="$src/build/blueprint/$rel"
    mount --bind "$work/blueprint/$rel" "$bp"
    mount -o remount,bind,ro "$bp"
done
bp="$src/build/blueprint/bootstrap/bootstrap.go"
mount --bind "$work/bootstrap.go" "$bp"
mount -o remount,bind,ro "$bp"
cd "$src"
exec unshare --map-user="$3" --map-group="$4" -- env -i HOME="$work/home" USER="$(getent passwd "$3" | cut -d: -f1)" \
    PATH=/usr/local/bin:/usr/bin:/bin SHELL=/bin/bash LC_ALL=C.UTF-8 TERM=dumb \
    GIT_CEILING_DIRECTORIES="$work" GOMAXPROCS=2 GOGC=25 GOMEMLIMIT=2688MiB \
    YUDI_FOX_JOBS="$5" FOX_BUILD_DEVICE=yudi OUT_DIR="$src/out" bash --noprofile --norc -c '
    test "$(id -u)" != 0 || exit 1
    source build/envsetup.sh || exit 1
    lunch twrp_yudi-bp2a-eng || exit 1
    m -j"$YUDI_FOX_JOBS" adbd recoveryimage
    '
MOUNT
        ;;
    verify|export-joint)
        # The optional image lets a packaging host verify a local build from
        # another machine. Its prepared sources must match the actual ramdisk.
        image=${4:-$product/recovery.img}
        if [[ $1 == export-joint ]]; then
            [[ $(cat "$w/source") == "$base" && ! -e "$w/image" && ! -L "$w/image" ]] ||
                die "Use the matching prepared sources and a fresh image directory"
            (cd "$w" && sha256sum --quiet -c inputs.sha256)
        fi
        [[ ! -L "$image" && -f "$image" ]] || die "Expected a regular local image"
        digest=$(sha256sum "$image" | cut -d ' ' -f1)
        [[ -s $image && $(stat -c %s "$image") -le 104857600 ]] || die "Missing or oversize recovery image"
        (cd "$kit" && sha256sum --quiet -c SHA256SUMS)
        python3 -B -c 'import pathlib,runpy,sys; runpy.run_path(sys.argv[1])["check_image"](pathlib.Path(sys.argv[2]))' "$here/check-ramdisk.py" "$image"
        python3 -B "$base/external/avb/avbtool.py" verify_image --image "$image" \
            --key "$base/external/avb/test/data/testkey_rsa4096.pem"
        unpack=$(mktemp -d "$w/unpack-XXXXXXXX")
        trap '[[ $unpack == "$w"/unpack-???????? && ! -L $unpack ]] && rm -rf -- "$unpack"' EXIT
        python3 -B "$base/system/tools/mkbootimg/unpack_bootimg.py" --boot_img "$image" --out "$unpack"
        mkdir "$unpack/root"
        lz4 -dc "$unpack/ramdisk" | (cd "$unpack/root" && cpio -id --no-absolute-filenames)
        python3 -B "$here/check-ramdisk.py" "$kit" "$unpack/root"
        if [[ $1 == export-joint ]]; then
            python3 -B "$here/input-pair.py" "$w" "$image" "$unpack/root" "$digest"
        fi
        sha256sum "$image"
        ;;
    *) die "Unknown build stage" ;;
esac
