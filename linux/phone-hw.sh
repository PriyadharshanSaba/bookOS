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
# 2. Wi-Fi only on external power (charger or laptop): debug mode. A udev rule
#    on the charger's power_supply events flips the kernel rfkill switch, so it
#    works before NetworkManager is up and costs nothing between events. The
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
# bookOS: Wi-Fi on while external power is connected, off on battery.
# Run by udev (power_supply events) and once at the end of boot (local.d).
online="$(cat /sys/class/power_supply/rt5033-charger/online 2>/dev/null || echo 0)"
if [ "$online" = 1 ]; then rfkill unblock wlan; s=on; else rfkill block wlan; s=off; fi
echo "$(date '+%F %T') power online=$online -> wifi $s" >> /run/bookos-wifi.log
EOF
chmod 755 /usr/local/sbin/bookos-wifi-power
cat > /etc/udev/rules.d/90-bookos-wifi.rules <<'EOF'
# bookOS: Wi-Fi follows external power (debug mode). See /usr/local/sbin/bookos-wifi-power.
SUBSYSTEM=="power_supply", KERNEL=="rt5033-charger", ACTION=="add|change", RUN+="/usr/local/sbin/bookos-wifi-power"
EOF
cat > /etc/local.d/bookos-wifi.start <<'EOF'
#!/bin/sh
# After the rfkill service restored its saved state: apply the power rule.
exec /usr/local/sbin/bookos-wifi-power
EOF
chmod 755 /etc/local.d/bookos-wifi.start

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
