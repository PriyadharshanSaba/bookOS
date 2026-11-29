#!/usr/bin/env bash
# Phase 2a: download the Alpine "minirootfs" for the device's CPU arch.
# Alpine publishes a machine-readable latest-releases.yaml per arch; we parse
# it to find the current minirootfs filename + sha256, then verify the download.
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"

BASE="$ALPINE_MIRROR/$ALPINE_BRANCH/releases/$ALPINE_ARCH"
YAML="$CACHE_DIR/latest-releases-$ALPINE_ARCH.yaml"

step "Fetching release index: $BASE/latest-releases.yaml"
curl -fsSL "$BASE/latest-releases.yaml" -o "$YAML"

# Each YAML list entry starts with "-". Track flavor/file/sha256 per entry and
# print the pair for the alpine-minirootfs flavor.
read -r FILE SHA < <(awk '
  /^-/            { if (f == "alpine-minirootfs") { print file, sha; done = 1; exit } f = file = sha = "" }
  /^[ ]+flavor:/  { f = $2 }
  /^[ ]+file:/    { file = $2 }
  /^[ ]+sha256:/  { sha = $2 }
  END             { if (!done && f == "alpine-minirootfs") print file, sha }
' "$YAML") || true   # read returns 1 on empty input; let the check below report it

[ -n "${FILE:-}" ] && [ -n "${SHA:-}" ] || die "Could not find minirootfs in $YAML"
info "latest: $FILE"

TARBALL="$CACHE_DIR/$FILE"
if [ -f "$TARBALL" ]; then
  info "already downloaded"
else
  step "Downloading $FILE"
  curl -fL --progress-bar "$BASE/$FILE" -o "$TARBALL.part"
  mv "$TARBALL.part" "$TARBALL"
fi

step "Verifying sha256"
GOT="$(shasum -a 256 "$TARBALL" | awk '{print $1}')"
if [ "$GOT" != "$SHA" ]; then
  rm -f "$TARBALL"
  die "Checksum mismatch (expected $SHA, got $GOT). Deleted; re-run to retry."
fi
info "OK $GOT"

# Stable name the deploy step can rely on
ln -sf "$FILE" "$CACHE_DIR/rootfs.tar.gz"
info "-> $CACHE_DIR/rootfs.tar.gz ($(du -h "$TARBALL" | awk '{print $1}'))"
