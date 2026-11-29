#!/usr/bin/env bash
# VM 3/3: shut the Alpine VM down cleanly.
# system_powerdown on QEMU's monitor = pressing the power button (ACPI);
# OpenRC then stops services and unmounts. Falls back to killing QEMU.
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"

VM_DIR="$CACHE_DIR/vm"
PIDFILE="$VM_DIR/qemu.pid"

if ! { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }; then
  step "VM is not running"
  rm -f "$PIDFILE"
  exit 0
fi
PID="$(cat "$PIDFILE")"

step "Sending ACPI power-button to $VM_NAME (pid $PID)"
echo system_powerdown | nc -U "$(sock_dir)/vm-monitor.sock" >/dev/null 2>&1 || true
for _ in $(seq 1 30); do
  kill -0 "$PID" 2>/dev/null || { info "powered off"; rm -f "$PIDFILE"; exit 0; }
  sleep 1
done

warn "no clean shutdown after 30s; killing QEMU"
kill "$PID" 2>/dev/null || true
rm -f "$PIDFILE"
