#!/usr/bin/env bash
# Phase 1c: boot the emulator and wait until Android is fully up, then
# restart adbd as root.
#   HEADLESS=1  -> no window (-no-window)
#   WIPE=1      -> factory reset the AVD's /data on boot
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"
require_adb
EMU="$(emulator_bin)" || die "emulator not found. Run: make setup"

if "$ADB" devices | grep -q '^emulator-[0-9]*[[:space:]]*device'; then
  step "An emulator is already running"
else
  args=(-avd "$AVD_NAME" -no-boot-anim -no-snapshot-save -netdelay none -netspeed full)
  [ "${HEADLESS:-0}" = "1" ] && args+=(-no-window)
  [ "${WIPE:-0}" = "1" ] && args+=(-wipe-data)

  step "Starting emulator: ${args[*]}"
  info "log: $LOG_DIR/emulator.log"
  nohup "$EMU" "${args[@]}" >"$LOG_DIR/emulator.log" 2>&1 &
  echo $! > "$CACHE_DIR/emulator.pid"
fi

step "Waiting for the device to show up in adb"
"$ADB" wait-for-device

step "Waiting for Android to finish booting (sys.boot_completed=1)"
for _ in $(seq 1 180); do
  if [ "$("$ADB" shell getprop sys.boot_completed 2>/dev/null | tr -d '\r')" = "1" ]; then
    break
  fi
  sleep 2
  printf '.'
done
echo
[ "$("$ADB" shell getprop sys.boot_completed | tr -d '\r')" = "1" ] \
  || die "Boot timed out. Check $LOG_DIR/emulator.log"

step "Switching adbd to root"
ensure_root

step "Device info"
info "serial:   $ANDROID_SERIAL"
info "android:  $(dsh getprop ro.build.version.release) (API $(dsh getprop ro.build.version.sdk)), build type $(dsh getprop ro.build.type)"
info "kernel:   $(dsh uname -r)"
info "cpu:      $(dsh uname -m)"
info "selinux:  $(dsh getenforce)"
