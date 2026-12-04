#!/bin/sh
# SD card image of a Raspberry Pi node of the local testbed (sdcard.yml): one
# FAT32 partition with the boot files (firmware, config.txt, u-boot.bin) and
# the first stage U-Boot script as boot.scr. Written as a file by the user,
# no device access, no root. Needs mkfs.fat (dosfstools), mcopy (mtools)
# and sfdisk.
#
#   make-sdcard.sh <image> <boot files directory> <boot.scr>
set -eu
# mkfs.fat and sfdisk are in /usr/sbin, not in the PATH of the users on Debian
PATH=$PATH:/usr/sbin:/sbin

if [ $# -ne 3 ]; then
    echo "usage: $0 <image> <boot files directory> <boot.scr>" >&2
    exit 2
fi
image=$1
boot_dir=$2
boot_scr=$3

# 64 MiB partition at 1 MiB
part_kib=65536
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

mkfs.fat -C -F 32 -n IOTLAB-BOOT "$tmp/part.img" "$part_kib" >/dev/null
mcopy -i "$tmp/part.img" -s -Q "$boot_dir"/* ::/
mcopy -i "$tmp/part.img" -o -Q "$boot_scr" ::/boot.scr

truncate -s $(( (part_kib + 1024) * 1024 )) "$tmp/sdcard.img"
printf 'start=2048, size=%d, type=c, bootable\n' $(( part_kib * 2 )) \
    | sfdisk --quiet --label dos "$tmp/sdcard.img"
dd if="$tmp/part.img" of="$tmp/sdcard.img" bs=1M seek=1 conv=notrunc status=none
mv "$tmp/sdcard.img" "$image"
