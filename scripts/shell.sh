#!/usr/bin/env bash
# Open an interactive shell inside the chroot (or run a one-off command).
#   scripts/shell.sh              -> interactive login shell
#   scripts/shell.sh uname -a     -> run a command and return
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"
ensure_root

if [ $# -eq 0 ]; then
  # -t forces a pseudo-terminal so line editing, Ctrl-C and colors work
  exec "$ADB" shell -t "sh $DEVICE_BIN/linux.sh shell"
else
  # The device's mksh parses this string once, so single-quote the command and
  # escape embedded single quotes as '\'' (close, literal quote, reopen).
  q="$(printf '%s' "$*" | sed "s/'/'\\\\''/g")"
  exec "$ADB" shell "sh $DEVICE_BIN/linux.sh run '$q'"
fi
