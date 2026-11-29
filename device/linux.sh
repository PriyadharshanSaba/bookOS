#!/system/bin/sh
# ---------------------------------------------------------------------------
# linux.sh: runs ON THE ANDROID DEVICE, as root (Android's /system/bin/sh = mksh).
#
#   linux.sh start         mount the pseudo-filesystems into the rootfs
#   linux.sh shell         start + open an interactive login shell inside
#   linux.sh run CMD...    start + run one command inside, then return
#   linux.sh status        show mounts and processes living in the chroot
#   linux.sh stop          kill chroot processes and unmount everything
#
# Env knobs:  LINUX_ROOT (default /data/local/linux/rootfs)
#             LINUX_SDCARD=1      bind Android's shared storage at /mnt/sdcard
#             LINUX_PERMISSIVE=1  setenforce 0 before starting (debug SELinux)
# ---------------------------------------------------------------------------
set -e

ROOT="${LINUX_ROOT:-/data/local/linux/rootfs}"

die() { echo "linux.sh: $*" >&2; exit 1; }
[ "$(id -u)" = "0" ] || die "must run as root (adb root)"
[ -x "$ROOT/bin/busybox" ] || die "no rootfs at $ROOT"

is_mounted() { grep -q " $1 " /proc/mounts; }

# mount_once TARGET MOUNT-ARGS...
mount_once() {
  target="$1"; shift
  mkdir -p "$target"
  is_mounted "$target" || mount "$@" "$target"
}

start() {
  if [ "${LINUX_PERMISSIVE:-0}" = "1" ]; then setenforce 0 || true; fi

  # Linux programs expect these kernel interfaces to exist:
  #   /proc     process info (ps, top, /proc/self/...)
  #   /sys      devices & kernel tunables
  #   /dev      device nodes (null, zero, urandom, tty...). We bind Android's /dev.
  #   /dev/pts  pseudo-terminals, needed for interactive shells and sshd
  #   /tmp,/run scratch space in RAM
  mount_once "$ROOT/proc"    -t proc   proc
  mount_once "$ROOT/sys"     -t sysfs  sysfs
  mount_once "$ROOT/dev"     -o bind   /dev
  mount_once "$ROOT/dev/pts" -o bind   /dev/pts
  mount_once "$ROOT/tmp"     -t tmpfs  -o mode=1777 tmpfs
  mount_once "$ROOT/run"     -t tmpfs  -o mode=0755 tmpfs

  if [ "${LINUX_SDCARD:-0}" = "1" ] && [ -d /data/media/0 ]; then
    mount_once "$ROOT/mnt/sdcard" -o bind /data/media/0
  fi

  # Android has no /etc/resolv.conf (DNS goes through its netd daemon), so
  # give musl's resolver some nameservers. 10.0.2.3 is the emulator's own DNS.
  if [ ! -s "$ROOT/etc/resolv.conf" ]; then
    printf 'nameserver 10.0.2.3\nnameserver 8.8.8.8\nnameserver 1.1.1.1\n' > "$ROOT/etc/resolv.conf"
  fi

  # Android's kernel may gate socket creation on these group IDs
  # ("paranoid networking"). Name them so `id` looks sane and so any
  # non-root users you create can be added to aid_inet.
  if ! grep -q '^aid_inet:' "$ROOT/etc/group"; then
    cat >> "$ROOT/etc/group" <<'EOF'
aid_inet:x:3003:root
aid_net_raw:x:3004:root
aid_net_admin:x:3005:root
aid_net_bt_admin:x:3001:root
aid_net_bt:x:3002:root
EOF
  fi

  # Give the environment a recognizable hostname file (the kernel's UTS
  # hostname is shared with Android, so we don't change that).
  [ -s "$ROOT/etc/hostname" ] || echo "android-linux" > "$ROOT/etc/hostname"
}

# Run something inside the chroot with a clean, Linux-style environment.
# env -i drops Android's env (ANDROID_ROOT, BOOTCLASSPATH, its PATH...).
enter() {
  chroot "$ROOT" /usr/bin/env -i \
    HOME=/root USER=root LOGNAME=root \
    TERM="${TERM:-xterm-256color}" LANG=C.UTF-8 \
    PATH=/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin \
    "$@"
}

login_shell() {
  if [ -x "$ROOT/bin/bash" ]; then echo /bin/bash; else echo /bin/sh; fi
}

chroot_pids() {
  # A process is "in" the chroot if its root directory (/proc/PID/root)
  # resolves to our rootfs.
  for p in /proc/[0-9]*; do
    r="$(readlink "$p/root" 2>/dev/null)" || continue
    case "$r" in "$ROOT"|"$ROOT"/*) echo "${p#/proc/}" ;; esac
  done
}

stop() {
  pids="$(chroot_pids)"
  if [ -n "$pids" ]; then
    echo "stopping: $(echo "$pids" | tr '\n' ' ')"
    # $pids is a newline-separated PID list; splitting it into args is intended.
    # shellcheck disable=SC2086
    kill $pids 2>/dev/null || true
    sleep 1
    # shellcheck disable=SC2046
    kill -9 $(chroot_pids) 2>/dev/null || true
  fi
  # Unmount deepest-first. -l (lazy) detaches even if something is still busy.
  for m in mnt/sdcard run tmp dev/pts dev sys proc; do
    if is_mounted "$ROOT/$m"; then umount "$ROOT/$m" 2>/dev/null || umount -l "$ROOT/$m"; fi
  done
  echo "stopped"
}

status() {
  echo "rootfs:  $ROOT ($(cat "$ROOT/etc/alpine-release" 2>/dev/null || echo '?'))"
  echo "mounts:"
  if grep -q " $ROOT/" /proc/mounts; then
    grep " $ROOT/" /proc/mounts | awk '{print "  " $2 "  (" $3 ")"}'
  else echo "  (none)"; fi
  echo "processes:"
  pids="$(chroot_pids)"
  if [ -z "$pids" ]; then echo "  (none)"; else
    for p in $pids; do echo "  $p  $(tr '\0' ' ' < "/proc/$p/cmdline")"; done
  fi
}

cmd="${1:-shell}"; [ $# -gt 0 ] && shift
case "$cmd" in
  start)  start; echo "mounted" ;;
  shell)  start; enter "$(login_shell)" -l ;;
  run)    start; enter /bin/sh -lc "$*" ;;
  stop)   stop ;;
  status) status ;;
  *) die "usage: linux.sh {start|shell|run CMD|status|stop}" ;;
esac
