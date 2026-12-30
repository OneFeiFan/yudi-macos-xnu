#!/bin/sh
# SPDX-License-Identifier: MIT
# 检查 macOS 的 Wi-Fi 定位卡在哪一步。只读，不改设置，不需要管理员权限。
# 结果里不含坐标、热点名称和地址。
[ "$(uname)" = Darwin ] || { echo "请在 macOS 终端里运行" >&2; exit 1; }
# 整体读入后再执行：用 curl | sh 运行时，子命令不能读到脚本剩余的内容。
main() {
out=${YUDI_LOCATION_OUT:-$HOME/Desktop/yudi-location.txt}
hide() { sed -E 's/([0-9A-Fa-f]{1,2}:){5}[0-9A-Fa-f]{1,2}/<地址>/g; s/-?[0-9]{1,3}\.[0-9]{4,}/<坐标>/g; s/(ssid|SSID)([=: ]+)("[^"]*"|[^ ,]+)/\1\2<名称>/g'; }
: > "$out" || exit 1
say() { echo "$*" | tee -a "$out"; }
advice=
problem() { say "  ✗ $1"; [ -n "$advice" ] || advice=$2; }

say "yudi 定位检查 $(date '+%Y-%m-%d %H:%M') macOS $(sw_vers -productVersion)"
say "1. Wi-Fi 扫描"
scan=$(osascript -l JavaScript 2>&1 <<'JS'
ObjC.import('CoreWLAN');
(function () {
    var i = $.CWWiFiClient.sharedWiFiClient.interface;
    if (!i || i.isNil()) return 'none';
    var s = i.scanForNetworksWithNameError($(), $());
    if (!s || s.isNil()) return 'failed';
    var a = s.allObjects, near = 0, bands = {};
    for (var k = 0; k < a.count; ++k) {
        var n = a.objectAtIndex(k);
        if (n.rssiValue > -80) ++near;
        bands[n.wlanChannel.channelNumber > 14 ? '5G' : '2.4G'] = 1;
    }
    return 'found ' + a.count + ' ' + near + ' ' + Object.keys(bands).sort().join('+');
})();
JS
)
case "$scan" in
    found\ *) set -- $scan
        say "  扫描到 $2 个热点，其中 $3 个信号较好（${4:-无}）"
        [ "$2" -ge 2 ] || problem "热点太少，苹果至少需要两三个已知热点" "换到周围 Wi-Fi 较多的地方再试" ;;
    none) problem "系统没有 Wi-Fi 接口" "Wi-Fi 驱动没有加载，先解决 Wi-Fi" ;;
    *) problem "扫描失败" "Wi-Fi 驱动没有返回扫描结果，把这个文件发给开发者" ;;
esac

say "2. 联网"
if nc -z -G 6 gs-loc.apple.com 443 >/dev/null 2>&1; then say "  可以连到苹果定位服务器"
else problem "连不到苹果定位服务器" "先确认能打开网页，并关掉代理或 VPN 再试"; fi
year=$(date +%Y); [ "$year" -ge 2026 ] || problem "系统时间不对（$year 年）" "打开“自动设置时间”，时间错误时无法安全连接"

say "3. 定位服务"
on=$(osascript -l JavaScript -e 'ObjC.import("CoreLocation"); String($.CLLocationManager.locationServicesEnabled)' 2>&1)
case "$on" in
    true|1) say "  已打开" ;;
    *) problem "没有打开" "到“系统设置 → 隐私与安全性 → 定位服务”打开它，并允许“地图”" ;;
esac

say "4. 实际定位（约 40 秒）"
echo "   地图会打开。请点左上角的定位箭头，并允许使用位置。"
open -a Maps 2>/dev/null || :
raw=$(mktemp) || exit 1
trap 'rm -f "$raw"' EXIT
log stream --style compact --level debug --timeout 40s --predicate 'process == "locationd"' > "$raw" 2>&1
lines=$(grep -ciE 'wloc|network location|wifi.*locat' "$raw")
bad=$(grep -iE 'wloc|gs-loc|network location|ls\.apple\.com' "$raw" | grep -ciE 'error|fail|denied|timed out|http.*[45][0-9][0-9]')
say "  定位服务相关记录 $lines 条，其中报错 $bad 条"
[ "$lines" != 0 ] || problem "定位服务没有发起 Wi-Fi 定位" "确认在地图里点了定位箭头，再运行一次"
[ "$bad" = 0 ] || problem "向苹果查询时报错" "把这个文件发给开发者"
{ echo; echo "== 记录"; grep -iE 'wloc|gs-loc|network location|wifi|ls\.apple\.com|authoriz' "$raw" | hide | tail -300; } >> "$out"

echo
if [ -n "$advice" ]; then say "结论：$advice"; else say "结论：各步都正常。地图里没有蓝点的话，把这个文件发给开发者"; fi
echo "已保存到 $out"
}
main </dev/null
