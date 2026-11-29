#!/usr/bin/env bash
# Phase 1a: install the Android SDK pieces we need, without Android Studio.
#   - JDK 17+          (sdkmanager/avdmanager are Java programs)
#   - cmdline-tools    (sdkmanager, avdmanager)
#   - platform-tools   (adb)
#   - emulator         (QEMU-based Android emulator)
#   - a system image   (the Android OS the emulator boots)
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"

step "Host: $(uname -sm) -> Android ABI $ABI"
info "SDK root: $ANDROID_HOME"
mkdir -p "$ANDROID_HOME"

# --- Java ---
step "Checking for Java 17+"
if [ -n "${JAVA_HOME:-}" ] && [ -x "$JAVA_HOME/bin/java" ]; then
  info "found $JAVA_HOME"
else
  command -v brew >/dev/null || die "Homebrew is needed to install a JDK (https://brew.sh)"
  # The openjdk@21 *formula*, not the temurin cask: the cask is a .pkg that
  # needs sudo; the formula is keg-only and installs unprivileged.
  info "installing openjdk@21 via Homebrew"
  brew install openjdk@21
  JAVA_HOME="$(find_java_home)" || die "JDK install finished but no java found"
  export JAVA_HOME
  info "using $JAVA_HOME"
fi

# --- sdkmanager ---
step "Checking for sdkmanager"
if ! SDKM="$(sdkmanager_bin)"; then
  command -v brew >/dev/null || die "Homebrew is needed (https://brew.sh), or install Android Studio"
  info "installing android-commandlinetools via Homebrew (bootstrap copy)"
  brew install --cask android-commandlinetools
  SDKM="$(sdkmanager_bin)" || die "sdkmanager still not found"
fi
info "using $SDKM"

# --- licenses + packages ---
step "Accepting SDK licenses"
yes | "$SDKM" --sdk_root="$ANDROID_HOME" --licenses >/dev/null || true

# sdkmanager <pkgs...> with a few retries (it never retries by itself).
# Already-installed packages are skipped on each attempt.
sdk_install() {
  local attempt
  for attempt in 1 2 3; do
    "$SDKM" --sdk_root="$ANDROID_HOME" "$@" && return 0
    [ "$attempt" -lt 3 ] && { warn "sdkmanager failed (attempt $attempt/3); retrying in 5s"; sleep 5; }
  done
  return 1
}

# Fallback for the system image: one ~1.8 GB stream from dl.google.com can be
# reset mid-transfer, and sdkmanager restarts from zero each time. curl can
# resume (-C -). We take the URL + sha1 from Google's repository index, verify,
# and unpack into the same directory sdkmanager would use. The zip carries a
# source.properties, which the SDK tools accept in place of package.xml.
fetch_system_image() {
  local base="https://dl.google.com/android/repository/sys-img/$IMG_TAG"
  local idx="$CACHE_DIR/sys-img-$IMG_TAG.xml" v entry url sha zip dest tmp
  for v in 4 3 2 1; do
    curl -fsSL "$base/sys-img2-$v.xml" -o "$idx" 2>/dev/null && break
  done
  [ -s "$idx" ] || die "Could not fetch the system image index from $base"
  entry="$(awk -v p="path=\"$SYSTEM_IMAGE\"" 'index($0,p){on=1} on{print} on&&/<\/remotePackage>/{exit}' "$idx")"
  url="$(printf '%s\n' "$entry" | sed -n 's|.*<url>\(.*\)</url>.*|\1|p' | head -1)"
  sha="$(printf '%s\n' "$entry" | sed -n 's|.*<checksum type="sha1">\(.*\)</checksum>.*|\1|p' | head -1)"
  [ -n "$url" ] && [ -n "$sha" ] || die "$SYSTEM_IMAGE not in Google's index. Try another API_LEVEL."

  zip="$CACHE_DIR/$url"
  info "downloading $base/$url with curl (resumable)"
  curl -fL --retry 20 --retry-all-errors --retry-delay 3 -C - --progress-bar "$base/$url" -o "$zip"
  info "verifying sha1"
  [ "$(shasum -a 1 "$zip" | awk '{print $1}')" = "$sha" ] \
    || { rm -f "$zip"; die "sha1 mismatch on $url (deleted; re-run to retry)"; }

  dest="$ANDROID_HOME/system-images/android-${API_LEVEL}/${IMG_TAG}/${ABI}"
  tmp="$dest.unpack"
  rm -rf "$tmp"; mkdir -p "$tmp"
  info "unpacking into $dest"
  unzip -q "$zip" -d "$tmp"
  # The zip has one top-level dir (e.g. arm64-v8a/); its contents become $dest.
  local top
  top="$(find "$tmp" -mindepth 1 -maxdepth 1 -type d | head -1)"
  [ -n "$top" ] && [ -f "$top/system.img" ] || die "unexpected zip layout in $zip"
  rm -rf "$dest"; mv "$top" "$dest"; rm -rf "$tmp"
  rm -f "$zip"   # ~1.8 GB we no longer need
}

step "Installing SDK tools: cmdline-tools;latest platform-tools emulator"
sdk_install "cmdline-tools;latest" "platform-tools" "emulator" \
  || die "sdkmanager failed 3 times. Check your network and re-run: make setup"

IMG_DIR="$ANDROID_HOME/system-images/android-${API_LEVEL}/${IMG_TAG}/${ABI}"
step "Installing system image $SYSTEM_IMAGE (~1.8 GB, be patient)"
if [ -f "$IMG_DIR/system.img" ]; then
  info "already installed"
elif ! "$SDKM" --sdk_root="$ANDROID_HOME" "$SYSTEM_IMAGE"; then
  warn "sdkmanager couldn't download the image; falling back to a resumable curl download"
  fetch_system_image
fi
[ -f "$IMG_DIR/system.img" ] || die "System image $SYSTEM_IMAGE is not installed"

step "Done"
info "adb:      $(adb_bin)"
info "emulator: $(emulator_bin)"
info "Tip: add this to ~/.zshrc to use adb directly:"
info "  export ANDROID_HOME=\"$ANDROID_HOME\""
info "  export PATH=\"\$ANDROID_HOME/platform-tools:\$ANDROID_HOME/emulator:\$PATH\""
