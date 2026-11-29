#!/usr/bin/env bash
# VM extra: install an Xfce desktop in the Alpine VM, then reboot it into a
# window on the Mac.
#
#   virtio-gpu (QEMU) -> virtio_gpu DRM driver (kernel) -> Xorg (modesetting,
#   libinput) -> LightDM (display manager, OpenRC service) -> Xfce session
#
# Uses Alpine's own `setup-desktop xfce` (Xorg, Xfce, LightDM, elogind,
# polkit, Firefox), then: re-enable acpid (setup-desktop removes it, but
# `make vm-down` relies on the ACPI power button), auto-login for the
# passwordless cloud user `alpine`, and no screen lock (no password to unlock).
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"

VM_DIR="$CACHE_DIR/vm"
FLAG="$VM_DIR/desktop-installed"

# Install over SSH; the VM may be headless right now, that's fine.
bash "$PROJECT_DIR/scripts/vm-up.sh" >/dev/null || die "VM didn't come up. Run: make vm-up"

step "Installing Xfce desktop inside the VM (a few hundred MB from Alpine's mirrors)"
# Ship the script as a file, then run it with stdin closed. Piping it into
# `sh -s` lets apk/setup-desktop read the script's own stdin and swallow parts
# of it (heredoc bodies silently came out empty).
{ echo "GUI_RES=$VM_GUI_RES"; cat; } <<'EOF' | vm_ssh 'cat > /tmp/desktop-setup.sh'
set -e
if rc-update show default | grep -q lightdm; then
  echo "    desktop packages already installed"
else
  setup-desktop xfce
fi

# setup-desktop drops acpid; keep it so the ACPI power button shuts down.
rc-update add acpid default >/dev/null 2>&1 || true

# Auto-login: the cloud user has no password, so a login screen is a dead end.
mkdir -p /etc/lightdm/lightdm.conf.d
cat > /etc/lightdm/lightdm.conf.d/50-autologin.conf <<'CONF'
[Seat:*]
autologin-user=alpine
autologin-session=xfce
CONF
addgroup -S autologin 2>/dev/null || true
addgroup alpine autologin 2>/dev/null || true

# No screen lock (nothing to unlock it with).
install -d -o alpine -g alpine /home/alpine/.config /home/alpine/.config/autostart
printf '[Desktop Entry]\nHidden=true\n' > /home/alpine/.config/autostart/xfce4-screensaver.desktop
chown alpine:alpine /home/alpine/.config/autostart/xfce4-screensaver.desktop

# Resolution: QEMU's cocoa display advertises its (small, initial) window size
# as the monitor's preferred mode, so X would pick 640x400. Pin it in Xorg.
mkdir -p /etc/X11/xorg.conf.d
cat > /etc/X11/xorg.conf.d/10-monitor.conf <<CONF
Section "Monitor"
    Identifier "Virtual-1"
    Option "PreferredMode" "$GUI_RES"
EndSection
CONF

echo "    session: $(ls /usr/share/xsessions/)"
echo "    resolution: $GUI_RES (/etc/X11/xorg.conf.d/10-monitor.conf)"
echo "    services: $(rc-update show default | awk '{print $1}' | tr '\n' ' ')"
echo "    autologin: $(grep autologin-user /etc/lightdm/lightdm.conf.d/50-autologin.conf)"
EOF
# shellcheck disable=SC2016  # $? / $rc expand in the guest's shell
vm_ssh 'doas sh /tmp/desktop-setup.sh </dev/null; rc=$?; rm -f /tmp/desktop-setup.sh; exit $rc' \
  || die "Desktop setup failed inside the VM"
touch "$FLAG"

step "Restarting the VM with a graphical window"
bash "$PROJECT_DIR/scripts/vm-down.sh"
VM_GUI=1 bash "$PROJECT_DIR/scripts/vm-up.sh"
