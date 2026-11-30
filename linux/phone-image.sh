#!/bin/sh
# Runs as root inside the build VM (scripts/phone.sh build copies it in).
# Turns the postmarketOS image from `pmbootstrap install` into bookOS:
#
#   phone-image.sh <samsung-a5.img> <payload-dir> <out-dir>
#
# 0. pmbootstrap already wrote it as an Android sparse image (deviceinfo
#    flash_sparse): expand a raw working copy (simg2img), the input stays as is
# 1. attach the raw copy on a loop device; p1 = pmOS_boot, p2 = pmOS_root
# 2. chroot in (the VM is aarch64 like the phone, so this runs natively)
#    and run provision.sh with PHONE=1
# 3. mkinitfs: regenerate initramfs + extlinux.conf + boot.img (kernel cmdline)
# 4. write <out-dir>/boot.img and <out-dir>/samsung-a5.img (Android sparse:
#    only blocks that hold data, so the Mac never stores the empty space)
# Env passed through to provision.sh: BOOKOS_TZ, BOOKOS_ZOOM, BOOKOS_RENDERER.
set -eu
# provision.sh output goes through sed: without pipefail its failure is lost.
# shellcheck disable=SC3040  # busybox ash (the VM) has it; POSIX.1-2024 too
set -o pipefail
IMG="$1"; PAYLOAD="$2"; OUT="$3"
M=/mnt/bookos-phone
RAW="$OUT/raw.img"
LOOP=""

cleanup() {
  for d in dev sys proc boot ""; do
    mountpoint -q "$M/$d" 2>/dev/null && umount "$M/$d"
  done
  [ -n "$LOOP" ] && losetup -d "$LOOP" 2>/dev/null
  rm -f "$RAW"
  return 0
}
trap cleanup EXIT INT TERM

[ -f "$IMG" ] || { echo "no image: $IMG" >&2; exit 1; }
if ! command -v img2simg >/dev/null || ! command -v simg2img >/dev/null; then
  apk add -q android-tools-img2simg android-tools-simg2img
fi
modprobe loop 2>/dev/null || true
mkdir -p "$OUT"

# Android sparse magic 0xED26FF3A, stored little-endian.
if [ "$(od -An -tx1 -N4 "$IMG" | tr -d ' ')" = 3aff26ed ]; then
  echo "==> expanding the sparse image to a raw working copy"
  simg2img "$IMG" "$RAW"
else
  cp "$IMG" "$RAW"
fi
echo "==> attaching $RAW ($(du -h "$RAW" | cut -f1) used)"
LOOP="$(losetup -f --show -P "$RAW")"
[ "$(blkid -s LABEL -o value "${LOOP}p1")" = pmOS_boot ] || { echo "p1 is not pmOS_boot" >&2; exit 1; }
[ "$(blkid -s LABEL -o value "${LOOP}p2")" = pmOS_root ] || { echo "p2 is not pmOS_root" >&2; exit 1; }
mkdir -p "$M"
mount "${LOOP}p2" "$M"
mount "${LOOP}p1" "$M/boot"
mount -t proc proc "$M/proc"
mount -t sysfs sys "$M/sys"
mount --bind /dev "$M/dev"

echo "==> provisioning bookOS (PHONE=1)"
rm -rf "$M/tmp/bookos-payload"
cp -R "$PAYLOAD" "$M/tmp/bookos-payload"
chroot "$M" /usr/bin/env PHONE=1 BOOKOS_TZ="${BOOKOS_TZ:-}" \
  BOOKOS_ZOOM="${BOOKOS_ZOOM:-1.84}" BOOKOS_RENDERER="${BOOKOS_RENDERER:-gles2}" \
  /bin/sh /tmp/bookos-payload/provision.sh </dev/null | sed 's/^/    /'

echo "==> regenerating boot files (mkinitfs -> extlinux.conf, boot.img)"
chroot "$M" mkinitfs </dev/null 2>&1 | tail -3 | sed 's/^/    /'
echo "    kernel cmdline: $(grep -m1 -i 'append' "$M/boot/extlinux/extlinux.conf" 2>/dev/null || echo '?')"
rm -rf "$M/tmp/bookos-payload"

cp "$M/boot/boot.img" "$OUT/boot.img"
sync
for d in dev sys proc boot ""; do umount "$M/$d"; done
losetup -d "$LOOP"; LOOP=""

echo "==> sparse image for fastboot"
img2simg "$RAW" "$OUT/samsung-a5.img"
rm -f "$RAW"
ls -la "$OUT"
