#!/bin/sh
# Turns a stock Alpine cloud image into bookOS. Runs as root inside the VM
# (scripts/os.sh build copies this + the payload in, then runs it).
#
# After this, the OS boots like an appliance:
#   kernel (quiet) -> OpenRC -> auto-login "reader" on tty1 -> cage -> bookOS
#
# PHONE=1: a real phone (postmarketOS image, run in a chroot of the image by
# scripts/phone.sh build). Packages are already in the image (pmbootstrap
# install sized the partition for them), pmOS brings its own udev, there is no
# QEMU fw_cfg (fixed settings go to /etc/bookos/), and the boot loader is
# lk2nd + extlinux instead of GRUB. Knobs: BOOKOS_ZOOM, BOOKOS_RENDERER, BOOKOS_TZ.
set -eu
P=/tmp/bookos-payload
PHONE="${PHONE:-0}"

if [ "$PHONE" = 1 ]; then
  echo "==> packages: already in the image (pmbootstrap install)"
else
  echo "==> packages"
  apk update -q
  apk add -q cage wlr-randr seatd eudev py3-gobject3 webkit2gtk-4.1 \
    mesa-dri-gallium font-noto tzdata hyphen-en

  echo "==> devices: udev (libinput finds the touchscreen/pointer through it)"
  setup-devd udev >/dev/null 2>&1 || true
fi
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
for m in bookos_phone.py bookos_calendar.py bookos_keys.py; do
  [ -f "$P/$m" ] && install -m 644 "$P/$m" "/usr/share/bookos/$m"
done
install -m 755 "$P/bookos-session" /usr/local/bin/bookos-session
install -m 755 "$P/bookos-app" /usr/local/bin/bookos-app

if [ "$PHONE" = 1 ] && [ -f "$P/bookosd.py" ]; then
  echo "==> bookosd: the hardware layer (lock button = panel off + UI frozen)"
  install -m 644 "$P/bookosd.py" /usr/share/bookos/bookosd.py
  install -m 755 "$P/bookosd.initd" /etc/init.d/bookosd
  rc-update add bookosd default >/dev/null
fi

if [ "$PHONE" = 1 ] && [ -f "$P/notes_worker.py" ]; then
  echo "==> bookOS Notes: worker service + offline models (whisper.cpp, Silero VAD, bge-small)"
  # Engines come from extra_packages (scripts/phone.sh); nothing is downloaded at runtime.
  for m in notes_worker.py notes_store.py notes_sort.py notes_extract.py; do
    install -m 644 "$P/$m" "/usr/share/bookos/$m"
  done
  install -d /usr/share/bookos/models
  for m in ggml-base.en-q5_1.bin ggml-silero-v6.2.0.bin bge-small-en-v1.5-q8_0.gguf; do
    install -m 644 "$P/models/$m" "/usr/share/bookos/models/$m"
  done
  install -m 755 "$P/bookos-notes.initd" /etc/init.d/bookos-notes
  rc-update add bookos-notes default >/dev/null
  # Notes older than the image can't have the right time (AC13: clock flag).
  install -d /etc/bookos && date +%s > /etc/bookos/build-time
fi

if [ "$PHONE" = 1 ] && [ -f "$P/bookpack_worker.py" ]; then
  echo "==> Recap + Who's who: book pack worker (quoted-only packs for books without a Mac pack)"
  install -m 644 "$P/bookpack.py" /usr/share/bookos/bookpack.py
  install -m 644 "$P/bookpack_worker.py" /usr/share/bookos/bookpack_worker.py
  install -m 755 "$P/bookos-packs.initd" /etc/init.d/bookos-packs
  rc-update add bookos-packs default >/dev/null
fi

if [ "$PHONE" = 1 ]; then
  echo "==> fixed device settings in /etc/bookos (native panel mode, no screen file)"
  install -d /etc/bookos
  echo "${BOOKOS_ZOOM:-1.84}" > /etc/bookos/zoom
  echo "${BOOKOS_RENDERER:-gles2}" > /etc/bookos/renderer
  chmod 644 /etc/bookos/*
  if [ -n "${BOOKOS_TZ:-}" ] && [ -f "/usr/share/zoneinfo/$BOOKOS_TZ" ]; then
    ln -sf "/usr/share/zoneinfo/$BOOKOS_TZ" /etc/localtime
  fi
else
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
fi

echo "==> auto-login on tty1 straight into bookOS; no other consoles"
if grep -q '^tty1::' /etc/inittab; then
  sed -i -e 's|^tty1::.*|tty1::respawn:/bin/login -f reader|' -e '/^tty[2-6]::/d' /etc/inittab
else
  sed -i '/^tty[2-6]::/d' /etc/inittab
  echo 'tty1::respawn:/bin/login -f reader' >> /etc/inittab
fi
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

if [ "$PHONE" = 1 ]; then
  # pmOS assembles the kernel command line from kernel-cmdline.d fragments
  # (its base already has "quiet"); mkinitfs regenerates extlinux.conf + boot.img.
  install -d /etc/kernel-cmdline.d
  echo "loglevel=3 vt.global_cursor_default=0" > /etc/kernel-cmdline.d/90-bookos.conf

  echo "==> developer access (USB networking / Wi-Fi): key-only sshd, passwordless sudo for 'user'"
  install -d /etc/ssh/sshd_config.d
  printf 'PasswordAuthentication no\nKbdInteractiveAuthentication no\n' > /etc/ssh/sshd_config.d/50-bookos.conf
  # pmOS ships sudo-rs (not doas); /etc/sudoers has @includedir /etc/sudoers.d.
  # 'user' has a random password nobody knows, so sudo must not ask for one.
  install -d -m 750 /etc/sudoers.d
  echo "user ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/50-bookos
  chmod 440 /etc/sudoers.d/50-bookos
  rc-update add sshd default >/dev/null

  # Wi-Fi is user data: it is not baked into the image. After flashing:
  # make phone-sync (or phone-wifi) writes the NetworkManager connection.

  echo "==> bookos.local (mDNS via avahi) + clock saved every 15 min"
  # pmOS ships avahi but doesn't enable it, and its firewall drops mDNS.
  printf 'table inet filter {\n\tchain input {\n\t\tudp dport 5353 accept comment "mDNS: bookos.local"\n\t}\n}\n' \
    > /etc/nftables.d/60_bookos-mdns.nft
  rc-update add avahi-daemon default >/dev/null
  # The RTC doesn't keep real time; pmOS's swclock-offset saves the offset only
  # at a clean shutdown, so save it periodically too (a forced reboot then keeps
  # roughly the right time without network).
  cat > /etc/periodic/15min/bookos-clock <<'EOF'
#!/bin/sh
# bookOS: save the clock offset (pmOS swclock-offset) so a reboot without network keeps the time.
exec /usr/bin/swclock-offset-shutdown
EOF
  chmod 755 /etc/periodic/15min/bookos-clock
  rc-update add crond default >/dev/null

  echo "==> grow the root filesystem to its partition on boot (no-op once grown)"
  # pmOS's first boot grows the root partition inside userdata, but on this
  # device the ext4 filesystem stayed 1.5 GB of an 11.4 GB partition. ext4 can
  # grow while mounted; resize2fs says "Nothing to do" when it already fits.
  cat > /etc/local.d/bookos-growfs.start <<'EOF'
#!/bin/sh
root="$(awk '$2 == "/" {print $1}' /proc/mounts | tail -1)"
[ -b "$root" ] && (resize2fs "$root" >/var/log/bookos-growfs.txt 2>&1 &)
EOF
  chmod 755 /etc/local.d/bookos-growfs.start

  echo "==> modem: rmtfs (starts the modem; avoid_writing keeps modemst1/2 untouched), SIM slot, ModemManager"
  # On MSM8916 the audio DSP is inside the modem subsystem: no modem, no sound card.
  for s in rmtfs msm-modem-uim-selection modemmanager; do rc-update add "$s" default >/dev/null; done

  echo "==> calls + SMS: polkit for 'reader', audio group, modem enabled at boot"
  # ModemManager's own polkit rule only allows plugdev users in an active
  # (logind) session; bookOS has neither. Voice = calls, Messaging = SMS,
  # Device.Control = enable the modem.
  install -d -m 755 /etc/polkit-1/rules.d
  cat > /etc/polkit-1/rules.d/50-bookos-phone.rules <<'EOF'
// bookOS: the reader UI (user "reader") may place, answer and end calls, and read/delete SMS.
polkit.addRule(function(action, subject) {
    if (subject.user == "reader" &&
        (action.id == "org.freedesktop.ModemManager1.Voice" ||
         action.id == "org.freedesktop.ModemManager1.Messaging" ||
         action.id == "org.freedesktop.ModemManager1.Device.Control")) {
        return polkit.Result.YES;
    }
});
EOF
  addgroup reader audio 2>/dev/null || true

  # Unused hardware off, Wi-Fi only on external power, modem 2G + enabled at boot.
  # Also run live by `make phone-update` (phone-hw.sh --live).
  install -d /usr/local/sbin && install -m 755 "$P/phone-hw.sh" /usr/local/sbin/bookos-phone-hw
  /usr/local/sbin/bookos-phone-hw

  echo "==> no keyring per login (gnome-keyring-pam leaked one daemon per SSH/sudo session)"
  # gnome-keyring itself is required by webkit2gtk; only its PAM module goes.
  # "!pkg" pins it out (it's an install_if package and would come back), and
  # the "-session ... pam_gnome_keyring.so" lines in base-session are skipped
  # silently when the module is missing.
  apk del -q gnome-keyring-pam 2>/dev/null || true
  grep -qx '!gnome-keyring-pam' /etc/apk/world || echo '!gnome-keyring-pam' >> /etc/apk/world

  echo "==> USB networking safety net + boot diagnostics (/var/log/bookos-boot.txt)"
  # pmOS's NetworkManager profile should put 172.16.42.1 on usb0. If it hasn't
  # within 45 s, do it ourselves (same as pmOS's tethering dispatcher), so the
  # developer can always get in. Same fallback as a cable replug after boot
  # (bookos-usbnet, from phone-hw.sh). Runs in the background: inittab starts tty1
  # (bookOS) only after the default runlevel, which includes local.d, finishes.
  cat > /etc/local.d/bookos-usbnet.start <<'EOF'
#!/bin/sh
(
  ok=0
  for _ in $(seq 45); do
    ip -4 addr show usb0 2>/dev/null | grep -q 'inet 172.16.42.1/' && { ok=1; break; }
    sleep 1
  done
  {
    echo "== bookos-usbnet: $(date), uptime $(cut -d' ' -f1 /proc/uptime) s"
    if [ "$ok" = 1 ]; then
      echo "NetworkManager configured usb0"
    else
      echo "usb0 NOT configured after 45 s: fallback (ip + unudhcpd)"
      /usr/local/sbin/bookos-usbnet --fix "45 s after boot"
    fi
    echo "== ip addr"; ip addr
    echo "== nmcli device"; nmcli device 2>&1
    echo "== nmcli device show usb0"; nmcli device show usb0 2>&1
    echo "== nmcli connection"; nmcli connection 2>&1
    echo "== rc-status"; rc-status -a 2>&1
    echo "== kernel: usb / gadget"; dmesg | grep -iE 'usb|gadget|ncm|udc|ci_hdrc' | tail -40
    echo "== processes"; ps -o pid,args
  } > /var/log/bookos-boot.txt 2>&1
  sync
) </dev/null >/dev/null 2>&1 &
EOF
  chmod 755 /etc/local.d/bookos-usbnet.start
  rc-update add local default >/dev/null
fi

echo "bookos" > /etc/hostname
echo "==> done"
