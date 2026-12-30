#!/bin/sh
# SPDX-License-Identifier: MIT
# 让 macOS 能真正使用内存交换文件。用法：sudo sh yudi-swap.sh [status|undo]
#
# 系统默认把交换文件放在 /System/Volumes/VM。这张系统盘没有 VM 分区，那里只读，
# 内核报 “Failed to open swap file 30” 后就只剩内存压缩。这里改放到数据分区：
# 不新建分区，也不会在关机时被提前卸载。
main() {
    set -eu
    [ "$(uname)" = Darwin ] || { echo "请在 macOS 终端里运行" >&2; exit 1; }
    data=${YUDI_DATA:-/System/Volumes/Data}
    folder=$data/private/var/vm
    conf=$data/private/etc/sysctl.conf
    prefix=$folder/swapfile
    line="vm.swapfileprefix=$prefix"
    show() {
        echo "内存：$(( $(sysctl -n hw.memsize) / 1048576 )) MB"
        echo "交换：$(sysctl -n vm.swapusage)"
        echo "位置：$(sysctl -n vm.swapfileprefix)"
        ls -lh "$folder"/swapfile* 2>/dev/null | awk '{print "      " $5, $NF}' || :
    }
    case "${1:-on}" in
        status) show; return 0 ;;
        on|undo) [ "$(id -u)" = 0 ] || { echo "请用 sudo 运行" >&2; exit 1; } ;;
        *) echo "用法：sudo sh yudi-swap.sh [status|undo]" >&2; exit 2 ;;
    esac
    [ ! -L "$conf" ] || { echo "$conf 不是普通文件，没有改动" >&2; exit 1; }
    new=$conf.yudi
    # Every other setting in the file stays.
    { [ ! -f "$conf" ] || grep -v '^vm\.swapfileprefix=' "$conf" || :; } > "$new"
    if [ "${1:-on}" = undo ]; then
        chmod 644 "$new"; chown 0:0 "$new"; mv "$new" "$conf"
        echo "已取消，重启 macOS 后恢复原样。交换文件可在重启后删除：$folder"
        return 0
    fi
    # The kernel makes at most five files of 1 GB.
    free=$(df -k "$data" | awk 'NR==2 {print int($4 / 1048576)}')
    if [ "$free" -lt 8 ]; then
        rm -f "$new"
        echo "数据分区只剩 ${free} GB，至少需要 8 GB。没有改动" >&2
        exit 1
    fi
    [ -d "$folder" ] || mkdir -m 755 "$folder"
    [ ! -L "$folder" ] || { rm -f "$new"; echo "$folder 不是普通目录，没有改动" >&2; exit 1; }
    chown 0:0 "$folder"
    echo "$line" >> "$new"
    # Now, for this session, and then for every start.
    if ! sysctl "$line" >/dev/null || [ "$(sysctl -n vm.swapfileprefix)" != "$prefix" ]; then
        rm -f "$new"
        echo "内核没有接受新位置，没有改动" >&2
        exit 1
    fi
    chmod 644 "$new"; chown 0:0 "$new"; mv "$new" "$conf"
    echo "完成。内存紧张时会自动建立交换文件，最多约 5 GB，以后开机自动生效。"
    show
}
main "$@" </dev/null
