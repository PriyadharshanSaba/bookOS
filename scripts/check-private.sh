#!/usr/bin/env bash
# Guard for the user data layer: fail if anything personal from userdata/
# (contact numbers, Wi-Fi name/password) appears in files git tracks or has
# staged, or if any file under userdata/ is tracked. Values are never printed,
# only what kind they are and where. Run: make check-private (also the
# pre-commit hook installed by: make hooks).
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"

cd "$PROJECT_DIR"
fail=0
found() { warn "$1"; fail=1; }

# 1. Nothing under userdata/ may be tracked or staged.
rel="${USERDATA_DIR#"$PROJECT_DIR"/}"
if [ "$rel" != "$USERDATA_DIR" ] && [ -n "$(git ls-files -- "$rel" ; git diff --cached --name-only -- "$rel")" ]; then
  found "files under $rel/ are tracked or staged"
fi

# 2. No personal value in tracked or staged content.
check() {  # $1 = label, $2 = value
  local v="$2" hits
  [ "${#v}" -ge 4 ] || return 0
  # git grep exits 1 when nothing matches: that is the good case, not an error.
  hits="$( { git grep -l -F -e "$v" -- . || true; git grep --cached -l -F -e "$v" -- . || true; } 2>/dev/null | sort -u | tr '\n' ' ')"
  [ -z "$hits" ] || found "$1 found in: $hits"
}

if [ -f "$USERDATA_DIR/contacts.txt" ]; then
  while IFS='|' read -r name number; do
    case "$name" in ''|\#*) continue ;; esac
    digits="$(printf '%s' "$number" | tr -cd '0-9')"
    [ "${#digits}" -ge 7 ] || continue
    check "contact number ending ${digits: -2}" "$digits"
    if [ "${#digits}" -gt 10 ]; then check "contact number ending ${digits: -2}" "${digits: -10}"; fi
  done < "$USERDATA_DIR/contacts.txt"
fi
if [ -f "$USERDATA_DIR/wifi.env" ]; then
  ssid="$(sed -n 's/^WIFI_SSID=//p' "$USERDATA_DIR/wifi.env" | head -1)"
  psk="$(sed -n 's/^WIFI_PSK=//p' "$USERDATA_DIR/wifi.env" | head -1)"
  check "Wi-Fi network name" "$ssid"
  check "Wi-Fi password" "$psk"
fi

if [ -f "$USERDATA_DIR/calendar.env" ]; then
  check "calendar URL" "$(sed -n 's/^CALENDAR_URL=//p' "$USERDATA_DIR/calendar.env" | head -1)"
  check "calendar key" "$(sed -n 's/^CALENDAR_KEY=//p' "$USERDATA_DIR/calendar.env" | head -1)"
fi

if [ "$fail" = 1 ]; then
  die "personal data would go into git (fix the files above; userdata/ is the only place for it)"
fi
info "check-private: no personal data in tracked or staged files"
