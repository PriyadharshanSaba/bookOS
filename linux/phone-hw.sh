#!/bin/sh
# bookOS hardware policy for the Galaxy A5 (root, POSIX sh, idempotent).
#
#   phone-hw.sh          from provision.sh (PHONE=1) while building the image:
#                        files only; phone-image.sh runs mkinitfs afterwards
#   phone-hw.sh --live   on the running phone (make phone-update): also applies
#                        it now (mkinitfs if the kernel command line changed,
#                        udev reload, Wi-Fi state, 2G)
#
# 1. Never start unused hardware: Bluetooth, NFC, accelerometer/magnetometer and
#    the video codec. module_blacklist= on the kernel command line stops the
#    kernel loading them at all (initramfs included); the modprobe.d file says
#    the same for anything that runs modprobe later. Cameras have no driver
#    loaded on this kernel. Wi-Fi shares the WCNSS chip with Bluetooth: only
#    the Bluetooth side (btqcomsmd/btqca) goes.
# 2. Wi-Fi only on external power (charger or laptop USB): debug mode. A udev
#    rule on power_supply events (any non-battery supply) flips the kernel
#    rfkill switch, so it works before NetworkManager is up and costs nothing
#    between events. Off is
#    debounced (30 s) so a flickering cable doesn't keep dropping Wi-Fi. The
#    rfkill service restores a saved state at boot, so local.d applies the rule
#    once more at the end of boot.
# 3. Modem: 2G only (calls, SMS and the calendar's small HTTPS fetches; LTE
#    idles hungrier and voice falls back to 2G anyway), then enabled.
#    Mobile data = a NetworkManager connection from userdata/mobile.env
#    (make phone-sync), like Wi-Fi.
set -eu
LIVE=0
[ "${1:-}" = --live ] && LIVE=1

UNUSED="btqcomsmd btqca s3fwrn5_i2c s3fwrn5 nci nfc bmc150_accel_i2c bmc150_accel_core bmc150_magn_i2c bmc150_magn venus_enc venus_dec venus_core"

echo "==> unused hardware never starts: $UNUSED"
install -d /etc/kernel-cmdline.d /etc/modprobe.d
CMDLINE=/etc/kernel-cmdline.d/91-bookos-hw.conf
want="module_blacklist=$(echo "$UNUSED" | tr ' ' ',')"
changed=0
[ "$(cat "$CMDLINE" 2>/dev/null)" = "$want" ] || { echo "$want" > "$CMDLINE"; changed=1; }
{
  echo "# bookOS: hardware the OS never uses (see /etc/kernel-cmdline.d/91-bookos-hw.conf)"
  for m in $UNUSED; do echo "blacklist $m"; echo "install $m /bin/false"; done
} > /etc/modprobe.d/bookos-hw.conf

echo "==> Wi-Fi only on external power"
install -d /usr/local/sbin
cat > /usr/local/sbin/bookos-wifi-power <<'EOF'
#!/bin/sh
# bookOS: Wi-Fi on while external power is connected (charger or a computer's
# USB port), off on battery. Run by udev (power_supply events) and once at the
# end of boot (local.d).
#
# Power on: unblock at once. Power off: block only if power is STILL off after
# DELAY s. A worn micro-USB port or a charger re-detecting flickers "online"
# many times a minute; blocking on every 0 meant Wi-Fi never stayed up long
# enough to rejoin the network. Each event bumps a generation number; the off
# timer (this script again, with --off-after) acts only if no newer event came
# since. If the timer is ever killed, Wi-Fi simply stays on (the safe side).
# BOOKOS_WIFI_* override the paths and delay (linux/tests/test_wifi_power.py).
SUPPLIES="${BOOKOS_WIFI_SUPPLIES:-/sys/class/power_supply}"
STATE="${BOOKOS_WIFI_STATE:-/run/bookos-wifi.gen}"
LOG="${BOOKOS_WIFI_LOG:-/var/log/bookos-wifi.log}"   # /var/log: survives reboots
DELAY="${BOOKOS_WIFI_OFF_DELAY:-30}"

powered() {  # any external supply online (same test as the UI's plug icon)
  for s in "$SUPPLIES"/*; do
    [ "$(cat "$s/type" 2>/dev/null)" = Battery ] && continue
    [ "$(cat "$s/online" 2>/dev/null)" = 1 ] && return 0
  done
  return 1
}

say() {  # early in boot / may still be read-only: logging is best effort
  { [ "$(wc -c < "$LOG" 2>/dev/null || echo 0)" -gt 65536 ] &&
      tail -n 200 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"; } 2>/dev/null
  echo "$(date '+%F %T') $*" >> "$LOG" 2>/dev/null
  return 0
}

if [ "${1:-}" = --off-after ]; then          # the off timer
  sleep "$DELAY"
  [ "$(cat "$STATE" 2>/dev/null)" = "$2" ] || exit 0   # a newer event decides
  powered && exit 0                                     # power is back
  rfkill block wlan
  say "power still off after $DELAY s -> wifi off"
  exit 0
fi

gen=$(( $(cat "$STATE" 2>/dev/null || echo 0) + 1 ))
echo "$gen" > "$STATE"

if powered; then
  rfkill unblock wlan
  say "power on -> wifi on"
  exit 0
fi

say "power off -> wifi off in $DELAY s unless power returns"
# Detached with stdio closed, so udev doesn't wait 30 s on the timer's pipes.
d=""; command -v setsid >/dev/null 2>&1 && d=setsid
$d "$0" --off-after "$gen" </dev/null >/dev/null 2>&1 &
exit 0
EOF
chmod 755 /usr/local/sbin/bookos-wifi-power
cat > /etc/udev/rules.d/90-bookos-wifi.rules <<'EOF'
# bookOS: Wi-Fi follows external power: charger or USB. See /usr/local/sbin/bookos-wifi-power.
# Battery events are left out: capacity updates would keep restarting the off timer.
SUBSYSTEM=="power_supply", ATTR{type}!="Battery", ACTION=="add|change", RUN+="/usr/local/sbin/bookos-wifi-power"
EOF
cat > /etc/local.d/bookos-wifi.start <<'EOF'
#!/bin/sh
# After the rfkill service restored its saved state: apply the power rule.
exec /usr/local/sbin/bookos-wifi-power
EOF
chmod 755 /etc/local.d/bookos-wifi.start

echo "==> USB networking survives a replug (log: /var/log/bookos-usbnet.log)"
cat > /usr/local/sbin/bookos-usbnet <<'EOF'
#!/bin/sh
# bookOS: keep the developer's way in. NetworkManager's pmOS profile should put
# 172.16.42.1 on usb0; if it hasn't within WAIT s of a cable plug, do it
# ourselves (as pmOS's tethering dispatcher does) and restart unudhcpd, which
# may still be bound to a usb0 that no longer exists.
#
#   bookos-usbnet         udev (cable plug = power_supply event, usb0 added):
#                         bump a generation, check in the background
#   bookos-usbnet --fix   apply the fallback now (the boot hook, after 45 s)
#
# Seen: after a cable swap the Mac enumerated the phone and kept its DHCP lease,
# but 172.16.42.1 never answered ARP until a reboot. The log keeps ip/nmcli
# state at each fallback so the cause can be read later.
# BOOKOS_USBNET_* override the paths and wait (linux/tests/test_usbnet.py).
STATE="${BOOKOS_USBNET_STATE:-/run/bookos-usbnet.gen}"
LOG="${BOOKOS_USBNET_LOG:-/var/log/bookos-usbnet.log}"   # /var/log: survives reboots
WAIT="${BOOKOS_USBNET_WAIT:-20}"

say() {  # best effort: early in boot / may still be read-only
  { [ "$(wc -c < "$LOG" 2>/dev/null || echo 0)" -gt 65536 ] &&
      tail -n 400 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"; } 2>/dev/null
  echo "$(date '+%F %T') $*" >> "$LOG" 2>/dev/null
  return 0
}

configured() {  # admin-up and holding the address the Mac expects
  s="$(ip -4 addr show dev usb0 2>/dev/null)" || return 1
  echo "$s" | grep -q 'inet 172\.16\.42\.1/' && echo "$s" | head -n1 | grep -q '[<,]UP[,>]'
}

fix() {
  { echo "-- ip addr show usb0"; ip addr show dev usb0
    echo "-- nmcli device show usb0"; nmcli device show usb0; } >> "$LOG" 2>&1
  ip link set usb0 up
  ip addr add 172.16.42.1/16 dev usb0 2>/dev/null   # "exists" is fine
  pkill -x unudhcpd
  # Detached with stdio closed: it outlives this script (and udev's worker).
  d=""; command -v setsid >/dev/null 2>&1 && d=setsid
  $d unudhcpd -i usb0 -s 172.16.42.1 -c 172.16.42.2 </dev/null >/dev/null 2>&1 &
  say "fallback applied: usb0 172.16.42.1/16 + unudhcpd"
}

case "${1:-}" in
  --fix)
    say "usb0 not configured ($2): fallback"
    fix; exit 0 ;;
  --check)                                   # the background check
    i=0
    while [ "$i" -lt "$WAIT" ]; do
      [ "$(cat "$STATE" 2>/dev/null)" = "$2" ] || exit 0   # a newer event decides
      configured && exit 0
      sleep 1; i=$((i + 1))
    done
    [ "$(cat "$STATE" 2>/dev/null)" = "$2" ] || exit 0
    configured && exit 0
    say "usb0 not configured ${WAIT} s after a USB event: fallback"
    fix; exit 0 ;;
esac

gen=$(( $(cat "$STATE" 2>/dev/null || echo 0) + 1 ))
echo "$gen" > "$STATE"
# Detached with stdio closed, so udev doesn't wait on the check.
d=""; command -v setsid >/dev/null 2>&1 && d=setsid
$d "$0" --check "$gen" </dev/null >/dev/null 2>&1 &
exit 0
EOF
chmod 755 /usr/local/sbin/bookos-usbnet
cat > /etc/udev/rules.d/91-bookos-usbnet.rules <<'EOF'
# bookOS: re-check USB networking on every cable plug and whenever usb0 is
# (re)created. See /usr/local/sbin/bookos-usbnet.
SUBSYSTEM=="power_supply", ATTR{type}!="Battery", ACTION=="add|change", RUN+="/usr/local/sbin/bookos-usbnet"
SUBSYSTEM=="net", KERNEL=="usb0", ACTION=="add", RUN+="/usr/local/sbin/bookos-usbnet"
EOF

echo "==> modem: 2G only, enabled at boot (log: /var/log/bookos-modem.txt)"
# ModemManager leaves a modem disabled (radio off) until asked; no incoming
# calls or SMS without this. Background: don't hold up the default runlevel.
cat > /etc/local.d/bookos-modem.start <<'EOF'
#!/bin/sh
(
  for _ in $(seq 60); do mmcli -L 2>/dev/null | grep -q Modem/ && break; sleep 2; done
  {
    date
    mmcli -m any -e
    mmcli -m any --set-allowed-modes=2g
  } >/var/log/bookos-modem.txt 2>&1
) </dev/null >/dev/null 2>&1 &
EOF
chmod 755 /etc/local.d/bookos-modem.start

if [ "$LIVE" = 1 ]; then
  if [ "$changed" = 1 ]; then
    echo "==> kernel command line changed: mkinitfs (extlinux.conf; lk2nd reads it at boot)"
    mkinitfs >/dev/null
    if grep -m1 'append' /boot/extlinux/extlinux.conf | grep -q "$want"; then
      echo "    extlinux.conf has it: active from the next boot"
    else
      echo "    extlinux.conf does NOT have it" >&2; exit 1
    fi
  fi
  udevadm control --reload
  /usr/local/sbin/bookos-wifi-power
  mmcli -m any --set-allowed-modes=2g >/dev/null 2>&1 || echo "    modem not ready: 2G applies at next boot"
fi
