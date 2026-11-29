#!/bin/sh
# Turns a stock Alpine cloud image into bookOS. Runs as root inside the VM
# (scripts/os.sh build copies this + the payload in, then runs it).
#
# After this, the OS boots like an appliance:
#   kernel (quiet) -> OpenRC -> auto-login "reader" on tty1 -> cage -> bookOS
set -eu
P=/tmp/bookos-payload

echo "==> packages"
apk update -q
apk add -q cage wlr-randr seatd eudev py3-gobject3 webkit2gtk-4.1 \
  mesa-dri-gallium font-noto tzdata hyphen-en

echo "==> devices: udev (libinput finds the touchscreen/pointer through it)"
setup-devd udev >/dev/null 2>&1 || true
rc-update add seatd default >/dev/null

echo "==> the reader user (no password, no shell access from the UI)"
id reader >/dev/null 2>&1 || adduser -D -g "bookOS reader" -s /bin/sh reader
for g in seat video input; do addgroup reader "$g" 2>/dev/null || true; done
install -d -o reader -g reader /home/reader/Books

echo "==> bookOS files"
rm -rf /usr/share/bookos
install -d /usr/share/bookos
cp -R "$P/ui" /usr/share/bookos/ui
install -m 755 "$P/bookos.py" /usr/share/bookos/bookos.py
install -m 755 "$P/bookos-session" /usr/local/bin/bookos-session
install -m 755 "$P/bookos-app" /usr/local/bin/bookos-app

echo "==> boot-time screen size from QEMU fw_cfg"
grep -qx qemu_fw_cfg /etc/modules 2>/dev/null || echo qemu_fw_cfg >> /etc/modules
cat > /etc/local.d/bookos.start <<'EOF'
#!/bin/sh
# Copy the phone size QEMU passed in (-fw_cfg opt/bookos/screen=WxH) to a
# place the unprivileged session can read.
modprobe qemu_fw_cfg 2>/dev/null || true
mkdir -p /run/bookos
fw=/sys/firmware/qemu_fw_cfg/by_name/opt/bookos
for k in screen zoom; do
  [ -r "$fw/$k/raw" ] && cat "$fw/$k/raw" > "/run/bookos/$k"
done
chmod 644 /run/bookos/* 2>/dev/null || true
# Timezone from the host (e.g. Asia/Kolkata), so the clock matches.
if [ -r "$fw/tz/raw" ]; then
  tz="$(cat "$fw/tz/raw")"
  [ -f "/usr/share/zoneinfo/$tz" ] && ln -sf "/usr/share/zoneinfo/$tz" /etc/localtime
fi
EOF
chmod 755 /etc/local.d/bookos.start
rc-update add local default >/dev/null

echo "==> auto-login on tty1 straight into bookOS; no other consoles"
sed -i -e 's|^tty1::.*|tty1::respawn:/bin/login -f reader|' -e '/^tty[2-6]::/d' /etc/inittab
cat > /home/reader/.profile <<'EOF'
# On the device's screen (tty1), the only thing to run is bookOS.
if [ "$(tty)" = "/dev/tty1" ]; then exec /usr/local/bin/bookos-session; fi
EOF
chown reader:reader /home/reader/.profile

echo "==> quiet boot: kernel + OpenRC messages go to the serial log, not the screen"
if [ -f /etc/default/grub ]; then
  sed -i -e 's| console=tty0||' -e 's|^GRUB_TIMEOUT=.*|GRUB_TIMEOUT=0|' /etc/default/grub
  grep -q 'loglevel=3' /etc/default/grub || sed -i \
    's|^GRUB_CMDLINE_LINUX_DEFAULT="|GRUB_CMDLINE_LINUX_DEFAULT="quiet loglevel=3 vt.global_cursor_default=0 |' \
    /etc/default/grub
  grub-mkconfig -o /boot/grub/grub.cfg >/dev/null 2>&1
fi

echo "bookos" > /etc/hostname
echo "==> done"
