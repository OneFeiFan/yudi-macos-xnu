#!/bin/sh
# SPDX-License-Identifier: MIT
# build_virgl130.sh - build virglrenderer 1.3.0 + tombstone + contiguous-heap patches
set -e
cd /root/p1
rm -rf virglrenderer-1.3.0
tar xzf virglrenderer-1.3.0.tar.gz
cd virglrenderer-1.3.0
patch -p1 --no-backup-if-mismatch < ../0001-vkr-tombstone-1.3.0.patch
echo PATCH_OK
python3 /root/p1/xnudrm_vkr_patch.py || { echo XNUDRM_PATCH_FAIL; exit 1; }
meson setup build -Dvenus=true -Dtests=false -Dvideo=false -Dplatforms= \
  --prefix=/opt/virgl --buildtype=release > /root/p1/virgl_setup.log 2>&1 || {
  echo SETUP_FAIL; tail -30 /root/p1/virgl_setup.log; exit 1; }
echo SETUP_OK
ninja -C build -j4 > /root/p1/virgl_ninja.log 2>&1 || {
  echo NINJA_FAIL; grep -E "error|FAILED" /root/p1/virgl_ninja.log | head -25; exit 1; }
echo NINJA_OK
ninja -C build install >> /root/p1/virgl_ninja.log 2>&1 || {
  echo INSTALL_FAIL; tail -10 /root/p1/virgl_ninja.log; exit 1; }
echo VIRGL_BUILD_OK
ls /opt/virgl/bin
ls /opt/virgl/lib | head
