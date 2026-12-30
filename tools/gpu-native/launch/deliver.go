// SPDX-License-Identifier: MIT
// Hand one verified driver archive to the local macOS guest. No IP listener.
package main

import (
	"bufio"
	"crypto/sha256"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"path/filepath"
	"time"
)

func send(path, digest, dir string) error {
	f, err := os.Open(path)
	if err != nil {
		return err
	}
	defer f.Close()
	info, err := f.Stat()
	if err != nil || !info.Mode().IsRegular() || info.Size() < 1 || info.Size() > 64<<20 {
		return fmt.Errorf("expected regular driver archive")
	}
	sum := sha256.New()
	if _, err = io.Copy(sum, f); err != nil || fmt.Sprintf("%x", sum.Sum(nil)) != digest {
		return fmt.Errorf("wrong archive digest")
	}
	if _, err = f.Seek(0, 0); err != nil {
		return err
	}
	// Never replace a live file-sharing endpoint or its directory.
	if err = os.Mkdir(dir, 0700); err != nil {
		return err
	}
	defer os.Remove(dir)
	sock := filepath.Join(dir, "http")
	l, err := net.ListenUnix("unix", &net.UnixAddr{Name: sock, Net: "unix"})
	if err != nil {
		return err
	}
	defer l.Close()
	// REC's slirp process drops privileges to Android shell (2000).
	if err = os.Chown(sock, 2000, 2000); err != nil {
		return err
	}
	if err = os.Chmod(sock, 0600); err != nil {
		return err
	}
	if err = os.Chown(dir, 0, 2000); err != nil {
		return err
	}
	if err = os.Chmod(dir, 0710); err != nil {
		return err
	}
	if err = l.SetDeadline(time.Now().Add(2 * time.Minute)); err != nil {
		return err
	}
	fmt.Println("NATIVE_TRANSFER_READY", info.Size())
	c, err := l.AcceptUnix()
	if err != nil {
		return err
	}
	defer c.Close()
	c.SetDeadline(time.Now().Add(2 * time.Minute))
	req, err := http.ReadRequest(bufio.NewReader(io.LimitReader(c, 4096)))
	if err != nil || req.Method != "GET" || req.Host != "192.168.77.5" || req.RequestURI != "/metal/"+digest {
		return fmt.Errorf("unexpected request")
	}
	if _, err = fmt.Fprintf(c, "HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\nContent-Type: application/octet-stream\r\n\r\n", info.Size()); err != nil {
		return err
	}
	n, err := io.CopyN(c, f, info.Size())
	if err != nil {
		return err
	}
	fmt.Println("NATIVE_TRANSFER_SENT", n)
	return nil
}

func main() {
	if len(os.Args) != 3 {
		log.Fatal("usage: deliver FILE SHA256")
	}
	if err := send(os.Args[1], os.Args[2], "/tmp/yudi-share"); err != nil {
		log.Fatal(err)
	}
}
