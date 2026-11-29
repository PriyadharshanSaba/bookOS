#!/usr/bin/env bash
# VM 2/3: boot the Alpine VM headless and wait until SSH answers.
#
#   UEFI firmware (edk2) -> Alpine's bootloader -> linux-virt kernel -> OpenRC
#
# -accel hvf  : Apple's Hypervisor.framework; the guest's ARM64 code runs
#               natively on the M-series cores (same trick the Android
#               emulator uses).
# -nic user   : QEMU's built-in NAT. hostfwd maps Mac 127.0.0.1:VM_SSH_PORT to
#               the guest's :22, QEMU's equivalent of `adb forward`.
# Serial console -> logs/vm-console.log (watch the boot: tail -f it)
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"

VM_DIR="$CACHE_DIR/vm"
DISK="$VM_DIR/disk.qcow2"
SEED="$VM_DIR/seed.iso"
PIDFILE="$VM_DIR/qemu.pid"
[ -f "$DISK" ] || die "No VM disk yet. Run: make vm-setup"
command -v qemu-system-aarch64 >/dev/null || die "QEMU not found. Run: make vm-setup"

write_vm_ssh_config

# GUI: explicit VM_GUI wins; otherwise on once `make vm-desktop` has run.
GUI="${VM_GUI:-}"
if [ -z "$GUI" ]; then
  if [ -f "$VM_DIR/desktop-installed" ]; then GUI=1; else GUI=0; fi
fi

if [ -f "$PIDFILE" ] && kill -0 "$(cat "$PIDFILE")" 2>/dev/null; then
  step "VM already running (pid $(cat "$PIDFILE"))"
else
  args=(
    -name "$VM_NAME"
    -machine virt -accel hvf -cpu host
    -smp "$VM_CPUS" -m "$VM_RAM_MB"
    -drive "if=pflash,format=raw,readonly=on,file=$(qemu_firmware)"
    -drive "if=virtio,format=qcow2,file=$DISK"
    -drive "if=virtio,format=raw,readonly=on,file=$SEED"
    -nic "user,model=virtio-net-pci,hostfwd=tcp:127.0.0.1:${VM_SSH_PORT}-:22"
    -device virtio-rng-pci
    -serial "file:$LOG_DIR/vm-console.log"
    -monitor "unix:$(sock_dir)/vm-monitor.sock,server,nowait"
    -pidfile "$PIDFILE"
  )
  step "Booting $VM_NAME: ${VM_CPUS} vCPU, ${VM_RAM_MB} MB RAM, ssh on 127.0.0.1:$VM_SSH_PORT"
  info "console log: $LOG_DIR/vm-console.log"
  rm -f "$PIDFILE"
  if [ "$GUI" = "1" ]; then
    # virtio-gpu = the VM's graphics card (kernel driver: virtio_gpu, Xorg:
    # modesetting). usb-tablet sends absolute coordinates, so the guest
    # pointer tracks the Mac cursor. Cocoa must own the main thread on macOS,
    # so no -daemonize: background it with nohup instead.
    info "window: ${VM_GUI_RES} (cocoa). Release the mouse with Ctrl+Opt+G"
    args+=(
      -device "virtio-gpu-pci,xres=${VM_GUI_RES%x*},yres=${VM_GUI_RES#*x}"
      -device qemu-xhci -device usb-kbd -device usb-tablet
      -display "cocoa,zoom-to-fit=on"
    )
    nohup qemu-system-aarch64 "${args[@]}" >"$LOG_DIR/vm-qemu.log" 2>&1 &
    for _ in $(seq 1 20); do [ -s "$PIDFILE" ] && break; sleep 0.5; done
    [ -s "$PIDFILE" ] || die "QEMU didn't start. See $LOG_DIR/vm-qemu.log"
  else
    qemu-system-aarch64 "${args[@]}" -display none -daemonize
  fi
fi

step "Waiting for SSH (first boot runs cloud-init + apk, ~1 min)"
for _ in $(seq 1 90); do
  if vm_ssh -o ConnectTimeout=2 true 2>/dev/null; then break; fi
  sleep 2; printf '.'
done
echo
vm_ssh -o ConnectTimeout=5 true 2>/dev/null \
  || die "SSH didn't come up. Check $LOG_DIR/vm-console.log"

step "Up"
# shellcheck disable=SC2016  # expanded by the guest's shell, not ours
vm_ssh 'echo "    $(uname -sr) | PID 1: $(cat /proc/1/comm) | $(. /etc/os-release; echo $PRETTY_NAME)"'
info "ssh: make vm-ssh   (or: ssh -F $VM_DIR/ssh_config $VM_NAME)"
