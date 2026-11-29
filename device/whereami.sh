#!/bin/sh
# Installed inside the rootfs as /usr/local/bin/whereami.
# Shows the "two worlds" at once: Alpine's userland on Android's kernel.
# shellcheck disable=SC1091  # exists inside the Alpine rootfs, not on the host
. /etc/os-release
echo "userland : $PRETTY_NAME"
echo "libc     : $(ldd 2>&1 | head -1)"
echo "kernel   : $(uname -sr) ($(uname -m))"
echo "init     : PID 1 is '$(tr '\0' ' ' < /proc/1/cmdline)' (Android's init, not ours)"
echo "my root  : $(readlink /proc/self/root)  (Android sees this as /data/local/linux/rootfs)"
echo "uptime   : $(cut -d' ' -f1 /proc/uptime)s since Android booted"
if command -v python3 >/dev/null; then
  echo "python   : $(python3 -c 'import platform; print(platform.python_version(), platform.machine())')"
fi
