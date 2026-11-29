#!/usr/bin/env bash
# Stop the Linux environment cleanly, then shut the emulator down.
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"
require_adb

if "$ADB" devices | grep -q '^emulator-[0-9]*[[:space:]]*device'; then
  select_emulator
  step "Stopping chroot processes and unmounting"
  dsh "sh $DEVICE_BIN/linux.sh stop" || warn "linux.sh stop failed (rootfs not deployed?)"
  "$ADB" forward --remove "tcp:$SSH_PORT" 2>/dev/null || true
  step "Shutting down emulator"
  "$ADB" emu kill || true
else
  step "No emulator running"
fi
rm -f "$CACHE_DIR/emulator.pid"
