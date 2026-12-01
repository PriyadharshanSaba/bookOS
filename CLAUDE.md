# bookOS (started as android-linux): Linux experiments on Android, and an ebook-only Linux OS

## What this project is
Run a real Linux distro (Alpine) **inside an Android device** by unpacking its root
filesystem onto `/data/local/linux/rootfs` and entering it with `chroot`. Android
already runs a Linux kernel. We only bring a GNU/Linux-style *userland* (musl libc,
busybox, apk), which runs on Android's kernel.

Target: Android emulator (AVD) on an Apple Silicon Mac → `arm64-v8a` image,
`google_apis` tag (userdebug build, so `adb root` works; Play Store images don't allow it).

## How to work with the user
- The user (Bodha) is a backend/fullstack engineer who is learning Android/Linux
  internals through this project. **Explain as you go**: before each step, say what it
  does and *why* (kernel vs userland, Bionic vs musl, mounts, SELinux, adb, etc.).
  Keep explanations tight, like an engineer talking to an engineer.
- Run commands yourself in the terminal, show the relevant output, and interpret it.
- Don't touch the user's `~/.ssh`. SSH uses a project key in `cache/ssh/`.

## Layout
```
config.env               all knobs (API level, ABI, AVD name, Alpine branch, ports, packages)
Makefile                 entry point: `make help`
scripts/lib.sh           shared helpers: SDK discovery, adb helpers (dsh, ensure_root)
scripts/01-setup-sdk.sh  JDK + cmdline-tools + platform-tools + emulator + system image
scripts/02-create-avd.sh avdmanager create + config.ini tuning (RAM, /data size)
scripts/03-start-emulator.sh  boot, wait for sys.boot_completed, adb root
scripts/04-fetch-rootfs.sh    parse Alpine latest-releases.yaml, download, sha256 verify
scripts/05-deploy.sh     adb push launcher + rootfs, untar with toybox tar on device
scripts/06-provision.sh  DNS check, apk update/upgrade, apk add packages, whereami
scripts/07-ssh.sh        sshd inside chroot on :2222 + adb forward + ssh config
scripts/shell.sh         interactive shell (adb shell -t) or one-off command
scripts/down.sh          stop chroot, adb emu kill
scripts/os.sh            bookOS Linux OS: build/run the Alpine+cage image in QEMU (make os-*)
linux/                   bookOS on Linux: bookos.py (GTK+WebKit reader), session, provision.sh
linux/bookosd.py         hardware layer (root service): lock = panel off + UI frozen; tests in linux/tests
linux/power-probe.sh     read-only CPU/wakeup probe streamed by `make phone-power`
linux/phone-hw.sh        hardware policy (root): unused drivers blacklisted, Wi-Fi on external power, modem 2G
app/assets/ui/idle.js    dim when idle + call guard (policy; bookosd does the hardware); node tests in linux/tests
scripts/08-app.sh        bookOS Android app: hand-built APK, install, books, kiosk
app/                     bookOS Android app (Java WebView shell + assets/ui web UI)
scripts/vm-*.sh          plain Alpine VM in QEMU (own kernel + OpenRC, no Android)
device/linux.sh          ON-DEVICE launcher (mksh, root): start|shell|run|status|stop
device/whereami.sh       installed in rootfs as /usr/local/bin/whereami
cache/, logs/            generated (gitignored)
```

## Conventions
- Host scripts target **macOS bash 3.2** (no assoc arrays, no `${x,,}`, BSD `sed -i ''`,
  `shasum -a 256`).
- `device/linux.sh` must stay **POSIX sh**. It runs under Android's mksh/toybox.
- Every host script sources `scripts/lib.sh` and uses `step/info/warn/die`.
- Idempotent: re-running a target should be safe; destructive redo needs `FORCE=1`.
- Lint with `shellcheck -x scripts/*.sh` and `shellcheck -s sh device/*.sh`.

## Safety
- `05-deploy.sh FORCE=1` refuses to `rm -rf` the rootfs while anything is still
  mounted under it (bind mounts point into real Android `/dev` and `/sdcard`).
  Keep that guard.
- `LINUX_SDCARD=1` bind-mounts Android shared storage into the chroot. It is
  off by default for the same reason.
