#!/usr/bin/env bash
# Phase 2b: push the rootfs + our launcher onto the device and unpack it.
#
# Layout on the device:
#   /data/local/linux/
#     bin/linux.sh      <- launcher (runs on Android, as root)
#     rootfs/           <- the Alpine filesystem; becomes "/" after chroot
#
# Why /data/local? It's on the big writable /data partition, survives reboots,
# and is outside any app's sandbox, so nothing cleans it up.
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"
ensure_root

TARBALL="$CACHE_DIR/rootfs.tar.gz"
[ -e "$TARBALL" ] || die "No rootfs downloaded yet. Run: make rootfs"

step "Pushing launcher to $DEVICE_BIN"
dsh mkdir -p "$DEVICE_BIN"
"$ADB" push "$PROJECT_DIR/device/linux.sh" "$DEVICE_BIN/linux.sh" >/dev/null
dsh chmod 755 "$DEVICE_BIN/linux.sh"

push_helpers() {
  "$ADB" push "$PROJECT_DIR/device/whereami.sh" "$ROOTFS_DIR/usr/local/bin/whereami" >/dev/null
  dsh chmod 755 "$ROOTFS_DIR/usr/local/bin/whereami"
}

if [ "$(dsh "[ -x $ROOTFS_DIR/bin/busybox ] && echo yes || echo no")" = "yes" ] && [ "${FORCE:-0}" != "1" ]; then
  step "Rootfs already unpacked at $ROOTFS_DIR (FORCE=1 to reinstall)"
  push_helpers
  exit 0
fi

if [ "${FORCE:-0}" = "1" ]; then
  step "FORCE=1: unmounting and removing old rootfs"
  dsh "sh $DEVICE_BIN/linux.sh stop" || true
  # Refuse to rm if anything is still mounted inside, or we'd delete through
  # bind mounts into the real Android /dev or /sdcard.
  if dsh "grep -q ' $ROOTFS_DIR/' /proc/mounts && echo busy" | grep -q busy; then
    die "Something is still mounted under $ROOTFS_DIR; reboot the emulator and retry."
  fi
  dsh rm -rf "$ROOTFS_DIR"
fi

step "Pushing $(readlink "$TARBALL" || basename "$TARBALL")"
"$ADB" push "$TARBALL" /data/local/tmp/rootfs.tar.gz

step "Unpacking into $ROOTFS_DIR (Android's toybox tar does the work)"
dsh "mkdir -p $ROOTFS_DIR && cd $ROOTFS_DIR && tar -xzf /data/local/tmp/rootfs.tar.gz && rm /data/local/tmp/rootfs.tar.gz"

push_helpers

step "Sanity check"
dsh "cat $ROOTFS_DIR/etc/alpine-release" | sed 's/^/    alpine /'
dsh "ls $ROOTFS_DIR" | tr '\n' ' ' | sed 's/^/    \//'; echo
