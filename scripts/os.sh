#!/usr/bin/env bash
# bookOS as a Linux OS image, run in a phone-shaped QEMU emulator.
#
#   scripts/os.sh build     Alpine cloud image -> bookOS (FORCE=1 rebuilds)
#   scripts/os.sh run       boot it in a phone window   (SIZE=phone|small|large|ereader|tablet|tablet-land|WxH)
#   scripts/os.sh books     copy userdata/books/*.epub into the running OS
#   scripts/os.sh update    re-install the bookOS app files (after editing them)
#   scripts/os.sh ssh       developer shell (the device itself has no shell)
#   scripts/os.sh down      power off (ACPI)
#
# Boot chain inside: UEFI -> GRUB -> linux-virt kernel (quiet) -> OpenRC ->
# auto-login "reader" on tty1 -> cage (kiosk Wayland compositor) -> bookOS.
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"

OS_DIR="$CACHE_DIR/bookos"
DISK="$OS_DIR/disk.qcow2"
SEED="$OS_DIR/seed.iso"
PIDFILE="$OS_DIR/qemu.pid"
SOCKS="$(sock_dir)"
MONITOR="$SOCKS/os-monitor.sock"
QMP="$SOCKS/os-qmp.sock"
BUILT="$OS_DIR/built"
OS_SSH_CFG="$OS_DIR/ssh_config"
OS_SSH_PORT="${OS_SSH_PORT:-2224}"
OS_RAM_MB="${OS_RAM_MB:-2048}"
OS_CPUS="${OS_CPUS:-4}"
OS_DISK_SIZE="${OS_DISK_SIZE:-6G}"
SIZE="${SIZE:-phone}"
CONSOLE_LOG="$LOG_DIR/bookos-console.log"
mkdir -p "$OS_DIR"

# Real device sizes: "diagonal-inches aspect-width aspect-height description".
# The window is drawn at this physical size on your Mac (a ruler would match).
device_spec() {
  case "$SIZE" in
    phone)       echo "6.3 1080 2400 6.3-inch phone" ;;
    small)       echo "5.0 720 1280 5-inch compact phone" ;;
    large)       echo "6.8 1440 3120 6.8-inch large phone" ;;
    ereader)     echo "6.8 1236 1648 6.8-inch e-reader" ;;
    tablet)      echo "10.9 1640 2360 10.9-inch tablet" ;;
    tablet-land) echo "10.9 2360 1640 10.9-inch tablet, landscape" ;;
    [0-9]*x[0-9]*) echo "${INCHES:-6.3} ${SIZE%x*} ${SIZE#*x} ${INCHES:-6.3}-inch ${SIZE} screen" ;;
    *) die "Unknown SIZE '$SIZE' (phone, small, large, ereader, tablet, tablet-land, or WxH with INCHES=)" ;;
  esac
}

# The Mac's main screen: points wide, usable points high, Retina scale, mm wide.
# (JavaScript for Automation: available on every Mac, no Xcode needed.)
host_display() {
  osascript -l JavaScript -e 'ObjC.import("AppKit"); ObjC.import("CoreGraphics");
    const s = $.NSScreen.mainScreen, mm = $.CGDisplayScreenSize($.CGMainDisplayID());
    [s.frame.size.width, s.visibleFrame.size.height, s.backingScaleFactor, mm.width].join(" ")' 2>/dev/null \
    || echo "1470 863 2 290.6"   # fallback: 13.6-inch MacBook Air
}

# Sets FB_W FB_H (guest framebuffer px), UI_ZOOM (WebKit zoom: 160 CSS px per
# physical inch, like Android dp), SCALE_PCT (100 = true size) and DEV_DESC.
plan_screen() {
  local spec host
  spec="$(device_spec)"; host="$(host_display)"
  DEV_DESC="${spec#* * * }"
  read -r FB_W FB_H UI_ZOOM SCALE_PCT < <(awk -v s="$spec" -v h="$host" 'BEGIN {
    split(s, d, " "); split(h, m, " ")
    diag = d[1]; aw = d[2]; ah = d[3]
    pt_w = m[1]; vis_h = m[2]; scale = m[3]; mm_w = m[4]
    ppi = pt_w / (mm_w / 25.4)                 # screen points per inch
    k = sqrt(aw * aw + ah * ah)
    w_in = diag * aw / k; h_in = diag * ah / k  # device size in inches
    f = 1
    if (h_in * ppi > vis_h - 44) f = (vis_h - 44) / (h_in * ppi)   # 44 = title bar + margin
    if (w_in * ppi * f > pt_w - 40) f = (pt_w - 40) / (w_in * ppi)
    fw = 2 * int(w_in * ppi * f * scale / 2 + 0.5)
    fh = 2 * int(h_in * ppi * f * scale / 2 + 0.5)
    printf "%d %d %.4f %d\n", fw, fh, fw / (w_in * 160), int(f * 100 + 0.5)
  }')
}

# The Mac's timezone name, e.g. Asia/Kolkata (from the /etc/localtime symlink).
host_tz() {
  local t
  t="$(readlink /etc/localtime 2>/dev/null | sed 's|.*/zoneinfo/||')"
  echo "${t:-UTC}"
}

write_os_ssh_config() {
  cat > "$OS_SSH_CFG" <<EOF
Host bookos
  HostName 127.0.0.1
  Port $OS_SSH_PORT
  User alpine
  IdentityFile $SSH_KEY
  IdentitiesOnly yes
  StrictHostKeyChecking accept-new
  UserKnownHostsFile $OS_DIR/known_hosts
  LogLevel ERROR
EOF
}
os_ssh() { ssh -F "$OS_SSH_CFG" -o BatchMode=yes bookos "$@"; }
running() { [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; }

boot() {  # $1 = gui | headless
  local args res
  args=(
    -name bookos
    -machine virt -accel hvf -cpu host
    -smp "$OS_CPUS" -m "$OS_RAM_MB"
    -drive "if=pflash,format=raw,readonly=on,file=$(qemu_firmware)"
    -drive "if=virtio,format=qcow2,file=$DISK"
    -drive "if=virtio,format=raw,readonly=on,file=$SEED"
    -nic "user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:${OS_SSH_PORT}-:22"
    -device virtio-rng-pci
    -serial "file:$CONSOLE_LOG"
    -monitor "unix:$MONITOR,server,nowait"
    -qmp "unix:$QMP,server,nowait"   # scripted input/screenshots (tests)
    -pidfile "$PIDFILE"
  )
  rm -f "$PIDFILE"
  if [ "$1" = "gui" ]; then
    plan_screen
    res="${FB_W}x${FB_H}"
    step "Booting bookOS as a $DEV_DESC"
    if [ "$SCALE_PCT" -ge 100 ]; then
      info "shown at real size: the window matches the physical device"
    else
      info "shown at ${SCALE_PCT}% of real size (the real device is taller than your screen)"
    fi
    info "console log: $CONSOLE_LOG   (release the mouse: Ctrl+Opt+G)"
    # QEMU's cocoa display maps guest pixels to Retina device pixels, so a
    # framebuffer sized from the screen's density shows at physical size.
    # (zoom-to-fit would shrink the window unpredictably; it stays off.)
    args+=(
      -device "virtio-gpu-pci,xres=$FB_W,yres=$FB_H"
      -fw_cfg "name=opt/bookos/screen,string=$res"
      -fw_cfg "name=opt/bookos/zoom,string=$UI_ZOOM"
      -fw_cfg "name=opt/bookos/tz,string=$(host_tz)"
      -device qemu-xhci -device usb-kbd -device usb-tablet
      -display "${OS_DISPLAY:-cocoa}"
    )
    nohup qemu-system-aarch64 "${args[@]}" >"$LOG_DIR/bookos-qemu.log" 2>&1 &
    local _i
    for _i in $(seq 1 20); do [ -s "$PIDFILE" ] && break; sleep 0.5; done
    [ -s "$PIDFILE" ] || die "QEMU didn't start. See $LOG_DIR/bookos-qemu.log"
  else
    step "Booting bookOS headless (for provisioning)"
    qemu-system-aarch64 "${args[@]}" -display none -daemonize
  fi
}

wait_ssh() {
  local _i
  for _i in $(seq 1 90); do
    os_ssh -o ConnectTimeout=2 true 2>/dev/null && return 0
    sleep 2; printf '.'
  done
  echo
  die "bookOS didn't answer on SSH. Check $CONSOLE_LOG"
}

power_off() {
  running || { rm -f "$PIDFILE"; return 0; }
  local pid _i; pid="$(cat "$PIDFILE")"
  # Ask the OS to shut down cleanly (flushes the disk); ACPI button as fallback.
  os_ssh -o ConnectTimeout=3 'doas sync; doas poweroff' >/dev/null 2>&1 \
    || echo system_powerdown | nc -U "$MONITOR" >/dev/null 2>&1 || true
  for _i in $(seq 1 30); do
    kill -0 "$pid" 2>/dev/null || { rm -f "$PIDFILE"; info "powered off"; return 0; }
    sleep 1
  done
  warn "no clean shutdown after 30s; killing QEMU"
  kill "$pid" 2>/dev/null || true
  rm -f "$PIDFILE"
}

# Copy the app (web UI + Linux shell) into the guest and run provision.sh.
install_payload() {
  local stage="$OS_DIR/payload"
  rm -rf "$stage"; mkdir -p "$stage"
  cp -R "$PROJECT_DIR/app/assets/ui" "$stage/ui"
  cp "$PROJECT_DIR/linux/bookos.py" "$PROJECT_DIR/linux/bookos_phone.py" "$PROJECT_DIR/linux/bookos_calendar.py" "$PROJECT_DIR/linux/bookos-session" \
     "$PROJECT_DIR/linux/bookos-app" "$stage/"
  step "Installing bookOS into the image"
  tar -C "$stage" -czf - . | os_ssh 'rm -rf /tmp/bookos-payload && mkdir -p /tmp/bookos-payload && tar -xzf - -C /tmp/bookos-payload'
  os_ssh 'cat > /tmp/bookos-provision.sh' < "$PROJECT_DIR/linux/provision.sh"
  # Run from a file with stdin closed: piping a script into `sh -s` lets apk
  # eat parts of it (see HANDOFF.md, VM desktop fixes).
  # shellcheck disable=SC2016  # $? / $rc expand in the guest's shell
  os_ssh 'doas sh /tmp/bookos-provision.sh </dev/null; rc=$?; rm -f /tmp/bookos-provision.sh; exit $rc' \
    | sed 's/^/    /' || die "Provisioning failed inside the VM"
}

push_books() {
  local n
  n="$(find "$BOOKS_DIR" -maxdepth 1 -iname '*.epub' 2>/dev/null | wc -l | tr -d ' ')"
  if [ "$n" = "0" ]; then warn "No .epub files in $BOOKS_DIR (add some, then: make os-books)"; return 0; fi
  step "Copying $n book(s) into /home/reader/Books"
  (cd "$BOOKS_DIR" && find . -maxdepth 1 -iname '*.epub' -print0 | COPYFILE_DISABLE=1 xargs -0 tar -cf -) \
    | os_ssh 'doas tar -xf - -C /home/reader/Books && doas chown -R reader:reader /home/reader/Books'
}

cmd_build() {
  ensure_qemu_and_cloud_image
  if [ -f "$BUILT" ] && [ "${FORCE:-0}" != "1" ]; then
    step "bookOS is already built (FORCE=1 to rebuild from scratch)"
    return 0
  fi
  running && die "bookOS is running. Run: make os-down"
  rm -f "$DISK" "$SEED" "$BUILT" "$OS_DIR/known_hosts"

  step "Creating the bookOS disk ($OS_DISK_SIZE, copy-on-write over $CLOUD_IMG)"
  # Backing path is relative to the overlay's own folder.
  qemu-img create -q -f qcow2 -F qcow2 -b "../vm/$CLOUD_IMG" "$DISK" "$OS_DISK_SIZE"

  ensure_project_key
  local seed_dir="$OS_DIR/seed"
  rm -rf "$seed_dir"; mkdir -p "$seed_dir"
  printf 'instance-id: bookos-%s\nlocal-hostname: bookos\n' "$(date +%s)" > "$seed_dir/meta-data"
  {
    echo "#cloud-config"
    echo "hostname: bookos"
    echo "ssh_authorized_keys:"
    echo "  - $(cat "$SSH_KEY.pub")"
  } > "$seed_dir/user-data"
  hdiutil makehybrid -quiet -iso -joliet -default-volume-name cidata -o "$SEED" "$seed_dir"

  write_os_ssh_config
  boot headless
  step "Waiting for first boot (cloud-init)"
  wait_ssh; echo
  install_payload
  push_books
  step "Powering off"
  power_off
  touch "$BUILT"
  step "bookOS is built. Next: make os-run"
}

cmd_run() {
  [ -f "$BUILT" ] || die "bookOS isn't built yet. Run: make os-build"
  write_os_ssh_config
  if running; then
    step "bookOS is already running (pid $(cat "$PIDFILE")). To change SIZE: make os-down first"
    return 0
  fi
  boot gui
  step "Waiting for bookOS to boot"
  wait_ssh; echo
  step "bookOS is up. Tap Ebooks to open your library."
}

cmd_update() {
  running || die "bookOS isn't running. Run: make os-run"
  install_payload
  push_books
  step "Restarting the reader"
  os_ssh 'doas pkill -f /usr/share/bookos/bookos.py' || true
}

case "${1:-}" in
  build)  cmd_build ;;
  run)    cmd_run ;;
  books)  running || die "bookOS isn't running. Run: make os-run"; push_books
          info "Open the library on the device to see them." ;;
  update) cmd_update ;;
  ssh)    write_os_ssh_config; exec ssh -F "$OS_SSH_CFG" bookos ;;
  down)   step "Shutting bookOS down"; power_off ;;
  *) die "usage: $0 {build|run|books|update|ssh|down}" ;;
esac
