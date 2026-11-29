#!/usr/bin/env bash
# Phase 4: run sshd inside the chroot and reach it from the Mac.
#
#   Mac: ssh -p 2222 root@127.0.0.1
#        |  adb forward tcp:2222 tcp:2222   (tunnels over the adb USB/TCP link)
#        v
#   Android: 127.0.0.1:2222 -> sshd (Alpine binary, running on Android's kernel)
#
# Uses a project-specific key in cache/ssh/, so your own ~/.ssh is untouched.
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"
ensure_root

L="sh $DEVICE_BIN/linux.sh"
KEYDIR="$CACHE_DIR/ssh"
KEY="$SSH_KEY"
ensure_project_key

step "Installing openssh-server inside (if needed)"
dsh "$L run 'command -v sshd >/dev/null || apk add --no-cache openssh-server'"

step "Authorizing the key for root"
"$ADB" push "$KEY.pub" /data/local/tmp/android-linux.pub >/dev/null
dsh "mkdir -p $ROOTFS_DIR/root/.ssh && cat /data/local/tmp/android-linux.pub > $ROOTFS_DIR/root/.ssh/authorized_keys && chmod 700 $ROOTFS_DIR/root/.ssh && chmod 600 $ROOTFS_DIR/root/.ssh/authorized_keys && rm /data/local/tmp/android-linux.pub"

step "Starting sshd on port $SSH_PORT"
# ssh-keygen -A creates host keys on first run. sshd daemonizes (its own
# session), so it keeps running after this adb shell exits.
dsh "$L run 'ssh-keygen -A >/dev/null; if [ -f /run/sshd.pid ] && kill -0 \$(cat /run/sshd.pid) 2>/dev/null; then echo already running; else /usr/sbin/sshd -p $SSH_PORT -o PermitRootLogin=prohibit-password && echo started; fi'"

step "Forwarding Mac tcp:$SSH_PORT -> device tcp:$SSH_PORT"
"$ADB" forward "tcp:$SSH_PORT" "tcp:$SSH_PORT"

cat > "$KEYDIR/config" <<EOF
Host android-linux
  HostName 127.0.0.1
  Port $SSH_PORT
  User root
  IdentityFile $KEY
  IdentitiesOnly yes
  StrictHostKeyChecking accept-new
  UserKnownHostsFile $KEYDIR/known_hosts
EOF

step "Ready"
info "ssh -F $KEYDIR/config android-linux"
info "(or: make ssh)"
