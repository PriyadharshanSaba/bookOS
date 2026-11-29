#!/usr/bin/env bash
# Shared helpers. Sourced by every script in scripts/.
# Written for macOS's stock bash 3.2 (no associative arrays, no ${var,,}).

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=../config.env
source "$PROJECT_DIR/config.env"

CACHE_DIR="$PROJECT_DIR/cache"
LOG_DIR="$PROJECT_DIR/logs"
mkdir -p "$CACHE_DIR" "$LOG_DIR"

# ---------- pretty output ----------
step() { printf '\n\033[1;34m==> %s\033[0m\n' "$*"; }
info() { printf '    %s\n' "$*"; }
warn() { printf '\033[1;33m[warn]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[error]\033[0m %s\n' "$*" >&2; exit 1; }

# ---------- host / ABI ----------
if [ -z "$ABI" ]; then
  case "$(uname -m)" in
    arm64|aarch64) ABI="arm64-v8a" ;;
    x86_64)        ABI="x86_64" ;;
    *) die "Unsupported host CPU $(uname -m)" ;;
  esac
fi
# The variables below are consumed by the scripts that source this file.
# shellcheck disable=SC2034
case "$ABI" in
  arm64-v8a) ALPINE_ARCH="aarch64" ;;
  x86_64)    ALPINE_ARCH="x86_64" ;;
  *) die "Unsupported ABI $ABI" ;;
esac

# shellcheck disable=SC2034
{
  SYSTEM_IMAGE="system-images;android-${API_LEVEL};${IMG_TAG};${ABI}"
  ROOTFS_DIR="$DEVICE_ROOT/rootfs"
  DEVICE_BIN="$DEVICE_ROOT/bin"
}

# ---------- Android SDK discovery ----------
# Same default location Android Studio uses, so both can share one SDK.
ANDROID_HOME="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-$HOME/Library/Android/sdk}}"
ANDROID_SDK_ROOT="$ANDROID_HOME"
export ANDROID_HOME ANDROID_SDK_ROOT

find_tool() {
  # $1 = tool name; remaining args = candidate paths, checked in order, then $PATH
  local name="$1"; shift
  local p
  for p in "$@"; do
    if [ -x "$p" ]; then echo "$p"; return 0; fi
  done
  command -v "$name" 2>/dev/null || return 1
}

BREW_CMDLINE_TOOLS="/opt/homebrew/share/android-commandlinetools/cmdline-tools/latest/bin"
sdkmanager_bin() { find_tool sdkmanager "$ANDROID_HOME/cmdline-tools/latest/bin/sdkmanager" "$BREW_CMDLINE_TOOLS/sdkmanager"; }
avdmanager_bin() { find_tool avdmanager "$ANDROID_HOME/cmdline-tools/latest/bin/avdmanager" "$BREW_CMDLINE_TOOLS/avdmanager"; }

# ---------- Java (sdkmanager/avdmanager are Java programs) ----------
# Prefer a system JDK registered with java_home; else Homebrew's keg-only
# openjdk@21 formula (installs without sudo, but java_home can't see it).
find_java_home() {
  if /usr/libexec/java_home -v 17+ >/dev/null 2>&1; then
    /usr/libexec/java_home -v 17+; return 0
  fi
  local p
  for p in /opt/homebrew/opt/openjdk@21 /opt/homebrew/opt/openjdk /usr/local/opt/openjdk@21; do
    if [ -x "$p/libexec/openjdk.jdk/Contents/Home/bin/java" ]; then
      echo "$p/libexec/openjdk.jdk/Contents/Home"; return 0
    fi
  done
  return 1
}
if [ -z "${JAVA_HOME:-}" ] && JAVA_HOME="$(find_java_home)"; then
  export JAVA_HOME
fi
emulator_bin()   { find_tool emulator   "$ANDROID_HOME/emulator/emulator"; }
adb_bin()        { find_tool adb        "$ANDROID_HOME/platform-tools/adb"; }

# ---------- project SSH key (never touches ~/.ssh) ----------
SSH_KEY="$CACHE_DIR/ssh/id_ed25519"
ensure_project_key() {
  mkdir -p "$CACHE_DIR/ssh"; chmod 700 "$CACHE_DIR/ssh"
  if [ ! -f "$SSH_KEY" ]; then
    step "Generating a project SSH key ($SSH_KEY)"
    ssh-keygen -q -t ed25519 -N "" -C "android-linux" -f "$SSH_KEY"
  fi
}

# ---------- plain Linux VM (QEMU) helpers ----------
qemu_firmware() {
  local share
  share="$(cd "$(dirname "$(command -v qemu-system-aarch64)")/../share/qemu" 2>/dev/null && pwd)" \
    || share=/opt/homebrew/share/qemu
  echo "$share/edk2-aarch64-code.fd"
}
# QEMU's control sockets (monitor, QMP) need short paths: macOS caps Unix
# socket paths at 104 bytes, and a project cloned deep in the filesystem
# would exceed that under cache/. One short private folder per checkout.
sock_dir() {
  local d
  d="/tmp/bookos-$(printf '%s' "$PROJECT_DIR" | shasum | cut -c1-10)"
  mkdir -p "$d" && chmod 700 "$d"
  echo "$d"
}

# QEMU + Alpine's generic cloud-init image (shared by the dev VM and bookOS).
# Downloads into cache/vm/, verifies sha512, sets CLOUD_IMG to the file name.
ensure_qemu_and_cloud_image() {
  local cloud_base="$ALPINE_MIRROR/$ALPINE_BRANCH/releases/cloud" dir="$CACHE_DIR/vm" want got
  mkdir -p "$dir"
  step "Checking for QEMU"
  if ! command -v qemu-system-aarch64 >/dev/null; then
    command -v brew >/dev/null || die "Homebrew is needed to install QEMU (https://brew.sh)"
    info "installing qemu via Homebrew (~730 MB)"
    brew install qemu
  fi
  info "$(qemu-system-aarch64 --version | head -1)"
  [ -f "$(qemu_firmware)" ] || die "UEFI firmware not found at $(qemu_firmware)"

  step "Finding the latest Alpine cloud image ($ALPINE_ARCH, UEFI, cloud-init)"
  CLOUD_IMG="$(curl -fsSL "$cloud_base/" \
    | grep -oE "generic_alpine-[0-9.]+-${ALPINE_ARCH}-uefi-cloudinit-r[0-9]+\.qcow2\"" \
    | tr -d '"' | sort -u -V | tail -1)" || true
  [ -n "$CLOUD_IMG" ] || die "No cloud image found at $cloud_base/"
  info "latest: $CLOUD_IMG"
  if [ -f "$dir/$CLOUD_IMG" ]; then
    info "already downloaded"
  else
    step "Downloading $CLOUD_IMG"
    curl -fL --retry 5 -C - --progress-bar "$cloud_base/$CLOUD_IMG" -o "$dir/$CLOUD_IMG.part"
    mv "$dir/$CLOUD_IMG.part" "$dir/$CLOUD_IMG"
  fi
  step "Verifying sha512"
  want="$(curl -fsSL "$cloud_base/$CLOUD_IMG.sha512" | awk '{print $1}')"
  got="$(shasum -a 512 "$dir/$CLOUD_IMG" | awk '{print $1}')"
  if [ "$got" != "$want" ]; then
    rm -f "$dir/$CLOUD_IMG"
    die "Checksum mismatch on $CLOUD_IMG (deleted; re-run to retry)"
  fi
  info "OK"
  chmod a-w "$dir/$CLOUD_IMG"   # overlays must never write through to it
}
VM_SSH_CFG="$CACHE_DIR/vm/ssh_config"
write_vm_ssh_config() {
  mkdir -p "$CACHE_DIR/vm"
  cat > "$VM_SSH_CFG" <<EOF
Host $VM_NAME
  HostName 127.0.0.1
  Port $VM_SSH_PORT
  User alpine
  IdentityFile $SSH_KEY
  IdentitiesOnly yes
  StrictHostKeyChecking accept-new
  UserKnownHostsFile $CACHE_DIR/vm/known_hosts
  LogLevel ERROR
EOF
}
vm_ssh() { ssh -F "$VM_SSH_CFG" -o BatchMode=yes "$VM_NAME" "$@"; }

# ---------- adb helpers ----------
ADB=""
require_adb() {
  ADB="$(adb_bin)" || die "adb not found. Run: make setup"
}

# Pick the emulator to talk to (first one, unless ANDROID_SERIAL is already set)
select_emulator() {
  require_adb
  if [ -z "${ANDROID_SERIAL:-}" ]; then
    ANDROID_SERIAL="$("$ADB" devices | awk '/^emulator-[0-9]+\tdevice/{print $1; exit}')"
    [ -n "$ANDROID_SERIAL" ] || die "No running emulator found. Run: make up"
  fi
  export ANDROID_SERIAL
}

# Run a command on the device and strip the \r that some adb versions add
dsh() { "$ADB" shell "$@" | tr -d '\r'; }

ensure_root() {
  select_emulator
  if [ "$(dsh id -u 2>/dev/null)" != "0" ]; then
    info "restarting adbd as root"
    "$ADB" root >/dev/null
    # adbd restarts, so the link drops and comes back; wait-for-device can
    # return before the drop. Poll until the new (root) adbd answers.
    local _i
    for _i in $(seq 1 20); do
      "$ADB" wait-for-device 2>/dev/null || true
      [ "$(dsh id -u 2>/dev/null)" = "0" ] && break
      sleep 1
    done
  fi
  [ "$(dsh id -u 2>/dev/null)" = "0" ] || die "adb root failed. Use a google_apis image (not google_apis_playstore)."
}
