#!/usr/bin/env bash
# VM 1/3: prepare a plain Alpine Linux VM for QEMU. No Android involved:
# Alpine's own kernel, its own init (OpenRC), booted by UEFI firmware.
#
#   1. QEMU (+ the edk2 UEFI firmware it ships) via Homebrew
#   2. Alpine's "generic cloudinit" disk image: Alpine pre-installed, plus
#      cloud-init to configure it on first boot
#   3. A copy-on-write overlay disk on top of it (the download stays pristine)
#   4. A "cidata" seed ISO: cloud-init's NoCloud data source. On first boot it
#      finds a disk labelled cidata and applies user-data (SSH key, packages).
#
#   FORCE=1  -> recreate the overlay disk + seed (wipes the VM's data)
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"

VM_DIR="$CACHE_DIR/vm"
mkdir -p "$VM_DIR"

ensure_qemu_and_cloud_image   # sets CLOUD_IMG (file name in cache/vm/)
IMG="$CLOUD_IMG"

# --- overlay disk + seed ---
DISK="$VM_DIR/disk.qcow2"
SEED="$VM_DIR/seed.iso"
if [ -f "$DISK" ] && [ "${FORCE:-0}" != "1" ]; then
  step "VM disk already exists (FORCE=1 to wipe and recreate)"
  exit 0
fi
[ -f "$VM_DIR/qemu.pid" ] && kill -0 "$(cat "$VM_DIR/qemu.pid")" 2>/dev/null \
  && die "The VM is running. Run: make vm-down"
rm -f "$DISK" "$SEED" "$VM_DIR/known_hosts"

step "Creating overlay disk ($VM_DISK_SIZE virtual) backed by $IMG"
# Copy-on-write: reads fall through to the base image, writes land in disk.qcow2.
qemu-img create -q -f qcow2 -F qcow2 -b "$IMG" "$DISK" "$VM_DISK_SIZE"
info "$(qemu-img info "$DISK" | grep -E 'virtual size|backing file:' | tr '\n' ' ')"

ensure_project_key
step "Building cloud-init seed ($SEED)"
SEED_DIR="$VM_DIR/seed"
rm -rf "$SEED_DIR"; mkdir -p "$SEED_DIR"
cat > "$SEED_DIR/meta-data" <<EOF
instance-id: $VM_NAME-$(date +%s)
local-hostname: $VM_NAME
EOF
{
  echo "#cloud-config"
  echo "hostname: $VM_NAME"
  echo "ssh_authorized_keys:"
  echo "  - $(cat "$SSH_KEY.pub")"
  echo "package_update: true"
  echo "packages:"
  for p in $VM_PACKAGES; do echo "  - $p"; done
} > "$SEED_DIR/user-data"
# The volume label "cidata" is what cloud-init's NoCloud source looks for.
hdiutil makehybrid -quiet -iso -joliet -default-volume-name cidata -o "$SEED" "$SEED_DIR"
info "user-data: $(grep -c . "$SEED_DIR/user-data") lines, default user 'alpine'"

step "Done. Next: make vm-up"
