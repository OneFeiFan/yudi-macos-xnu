#!/bin/bash
# install_m2v.sh - install the rebuilt metal2vulkan dylib into the Metal plugin bundle (run as root)
set -eu
B=/Library/GPUBundles/XnuCpuMetal.bundle/Contents/Frameworks
cp "$B/libxnu_m2v.dylib" /var/tmp/libxnu_m2v.dylib.bak-before-step-pool
cp /var/tmp/p2/libxnu_m2v.dylib "$B/libxnu_m2v.dylib"
chown root:wheel "$B/libxnu_m2v.dylib"
chmod 755 "$B/libxnu_m2v.dylib"
echo INSTALLED_HASH:
shasum -a 256 "$B/libxnu_m2v.dylib"
echo M2V_INSTALLED
