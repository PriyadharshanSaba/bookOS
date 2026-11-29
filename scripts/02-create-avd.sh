#!/usr/bin/env bash
# Phase 1b: create an Android Virtual Device (AVD).
# An AVD is just a directory (~/.android/avd/<name>.avd) holding a config.ini
# plus disk images; the system image itself is shared and read-only.
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"

AVDM="$(avdmanager_bin)" || die "avdmanager not found. Run: make setup"
AVD_DIR="$HOME/.android/avd/${AVD_NAME}.avd"

if [ -d "$AVD_DIR" ] && [ "${FORCE:-0}" != "1" ]; then
  step "AVD '$AVD_NAME' already exists (FORCE=1 to recreate)"
  exit 0
fi

step "Creating AVD '$AVD_NAME' from $SYSTEM_IMAGE"
# avdmanager asks "Do you wish to create a custom hardware profile?" -> answer no
echo "no" | "$AVDM" create avd --force \
  --name "$AVD_NAME" \
  --package "$SYSTEM_IMAGE" \
  --device "$AVD_DEVICE"

# Tweak config.ini: more RAM, a bigger /data partition (that's where Linux lives).
set_ini() {
  local key="$1" val="$2" file="$AVD_DIR/config.ini"
  if grep -q "^${key}=" "$file"; then
    # BSD sed (macOS) needs the '' after -i
    sed -i '' "s|^${key}=.*|${key}=${val}|" "$file"
  else
    echo "${key}=${val}" >> "$file"
  fi
}
step "Tuning hardware config"
set_ini hw.ramSize "$AVD_RAM_MB"
set_ini disk.dataPartition.size "$AVD_DATA_SIZE"
set_ini hw.keyboard yes
set_ini hw.gpu.enabled yes
info "RAM=${AVD_RAM_MB}MB, /data=${AVD_DATA_SIZE}"
info "config: $AVD_DIR/config.ini"
