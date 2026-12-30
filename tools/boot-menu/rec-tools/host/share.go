// SPDX-License-Identifier: MIT
package main

import (
	_ "embed"
	"errors"
	"fmt"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"time"
)

// Where macOS finds the folder. xnu-net reserves the address and connects it
// to two private sockets, so nothing listens on any network.
const (
	shareFolder = "/data/media/0/macOS"
	shareRun    = "/tmp/yudi-share"
	netUser     = 2000 // xnu-net after its privilege drop
)

//go:embed maclocation.sh
var macLocation string

//go:embed macswap.sh
var macSwap string

func listenPrivate(path string) (net.Listener, error) {
	os.Remove(path)
	l, err := net.Listen("unix", path)
	if err != nil {
		return nil, err
	}
	if err = errors.Join(os.Chown(path, netUser, netUser), os.Chmod(path, 0o600)); err != nil {
		l.Close()
		return nil, err
	}
	return l, nil
}

// Serves until stop is called.
func (h *host) share(folder, run string, uid int, reserve int64) (stop func(), err error) {
	key, err := shareKey(filepath.Join(h.tools, "share.key"))
	if err != nil {
		return nil, err
	}
	fs, err := newSharedFolder(folder, key, uid, reserve)
	if err != nil {
		return nil, err
	}
	if err = os.MkdirAll(run, 0o711); err == nil {
		err = os.Chmod(run, 0o711) // past the umask
	}
	if err != nil {
		return nil, err
	}
	files, err := listenPrivate(filepath.Join(run, "nfs"))
	if err != nil {
		return nil, err
	}
	web, err := listenPrivate(filepath.Join(run, "http"))
	if err != nil {
		files.Close()
		return nil, err
	}
	go newNFS(fs).serve(files)
	go (&http.Server{Handler: http.HandlerFunc(helper), ReadHeaderTimeout: 10 * time.Second}).Serve(web)
	fmt.Println("YUDI_SHARE_READY", folder)
	return func() { files.Close(); web.Close() }, nil
}

func helper(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	switch r.URL.Path {
	case "/mac":
		fmt.Fprint(w, macInstall)
	case "/swap":
		fmt.Fprint(w, macSwap)
	case "/location":
		fmt.Fprint(w, macLocation)
	case "/mac-remove":
		fmt.Fprint(w, macRemove)
	case "/":
		fmt.Fprint(w, "安卓文件夹\n\n在终端执行一次，以后开机自动出现在访达里：\n\n    curl -fsS http://192.168.77.5/mac | sudo sh\n\n移除：\n\n    curl -fsS http://192.168.77.5/mac-remove | sudo sh\n\n启用内存交换文件：\n\n    curl -fsS http://192.168.77.5/swap | sudo sh\n\n检查定位为什么不能用：\n\n    curl -fsS http://192.168.77.5/location | sh\n")
	default:
		http.NotFound(w, r)
	}
}

// One small daemon keeps the folder mounted. A hard mount never gives up on a
// write because the tablet is busy. If the service is really gone, deadtimeout
// takes the volume away after a minute instead of leaving Finder hanging.
const macInstall = `#!/bin/sh
set -eu
[ "$(uname)" = Darwin ] && [ "$(id -u)" = 0 ] || { echo "请在 macOS 终端里用 sudo 运行" >&2; exit 1; }
d=/Library/YudiShare
p=/Library/LaunchDaemons/com.yudi.share.plist
mkdir -p "$d"
cat > "$d/mount.sh" <<'MOUNT'
#!/bin/sh
server=192.168.77.5
folder=/Volumes/安卓文件
options=vers=3,tcp,port=2049,mountport=2049,locallocks,nfc,hard,intr,deadtimeout=60,rsize=131072,wsize=131072,rdirplus
mounted() { /sbin/mount | /usr/bin/grep -q "^$server:/ on "; }
once() {
    mounted && return 0
    /usr/bin/nc -z -G 2 "$server" 2049 >/dev/null 2>&1 || { echo "平板没有提供共享文件夹"; return 1; }
    /bin/mkdir -p "$folder"
    /sbin/mount_nfs -o "$options" "$server:/" "$folder" && return 0
    /bin/rmdir "$folder" 2>/dev/null
    return 1
}
if [ "${1:-}" = once ]; then once; exit; fi
while :; do once >/dev/null 2>&1; /bin/sleep 10; done
MOUNT
chmod 755 "$d" "$d/mount.sh"
chown -R root:wheel "$d"
cat > "$p" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>Label</key><string>com.yudi.share</string>
<key>ProgramArguments</key><array><string>/bin/sh</string><string>$d/mount.sh</string></array>
<key>RunAtLoad</key><true/>
<key>KeepAlive</key><true/>
</dict></plist>
PLIST
chmod 644 "$p"
chown root:wheel "$p"
if ! "$d/mount.sh" once </dev/null; then
    echo "挂载失败。如果提示不支持 nfs，说明当前内核没有带上 NFS 驱动，需要更新 KC。" >&2
    rm -rf "$d" "$p"
    exit 1
fi
launchctl bootout system "$p" 2>/dev/null || :
launchctl bootstrap system "$p"
echo "完成。访达的“位置”和 /Volumes/安卓文件 里可以看到，安卓里对应“内部存储/macOS”"
`

const macRemove = `#!/bin/sh
[ "$(uname)" = Darwin ] && [ "$(id -u)" = 0 ] || { echo "请在 macOS 终端里用 sudo 运行" >&2; exit 1; }
launchctl bootout system /Library/LaunchDaemons/com.yudi.share.plist 2>/dev/null
umount /Volumes/安卓文件 2>/dev/null || umount -f /Volumes/安卓文件 2>/dev/null
rmdir /Volumes/安卓文件 2>/dev/null
rm -rf /Library/YudiShare /Library/LaunchDaemons/com.yudi.share.plist
echo "已移除，安卓里的文件不受影响"
`
