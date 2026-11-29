#!/usr/bin/env bash
# Phase 3: turn the bare rootfs into a usable box with apk, Alpine's package
# manager. This is the first moment Linux code talks to the network from
# inside Android, so it doubles as a networking + DNS test.
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"
ensure_root

L="sh $DEVICE_BIN/linux.sh"

step "Network check from inside the chroot"
dsh "$L run 'cat /etc/resolv.conf; nslookup dl-cdn.alpinelinux.org >/dev/null && echo DNS OK'" \
  || die "DNS failed inside chroot. Try editing /etc/resolv.conf inside (make shell)."

step "apk update && apk upgrade"
dsh "$L run 'apk update && apk upgrade'"

step "apk add $PROVISION_PACKAGES"
dsh "$L run 'apk add --no-cache $PROVISION_PACKAGES'"

step "Proof it's real Linux userland on Android's kernel"
dsh "$L run whereami"
info "Next: make shell   (interactive)   or   make ssh"
