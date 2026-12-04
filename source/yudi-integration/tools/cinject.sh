#!/system/bin/sh
# SPDX-License-Identifier: MIT
# cinject.sh [file] [line ...]
# With a file: append each line of that file to the xnulinux guest console.
# Otherwise: append each argument as one line.
if [ -f "$1" ]; then
  f=$1; shift
  while IFS= read -r line; do
    printf '%s\n' "$line" >> /data/local/tmp/xnu/console-in
  done < "$f"
fi
for line in "$@"; do
  printf '%s\n' "$line" >> /data/local/tmp/xnu/console-in
done
