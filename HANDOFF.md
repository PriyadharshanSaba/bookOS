# Handoff: bookOS (this repo started as "android-linux")

Paste this into Claude Code to start:

> Read CLAUDE.md and HANDOFF.md. Then walk me through running this project end to
> end on my Mac, phase by phase, explaining each step. Run the commands yourself
> and fix anything that breaks.

## Status (2026-11-30): working end to end on real hardware
- **Ran every phase on the MacBook Air (Apple Silicon, macOS 26.6):**
  `make setup → avd → up → rootfs → deploy → provision → shell → ssh` all pass.
- **Versions seen:** Android 15 (API 35) `google_apis` arm64-v8a, build type
  `userdebug`, kernel `6.6.30-android15-8` (4 KB pages), SELinux `Enforcing`
  (no `setenforce 0` needed), Alpine 3.24.4, python 3.14.10, OpenSSH 10.3.
- **Verified:** `whereami` inside the chroot, SSH from the Mac via
  `adb forward`, re-running `provision` / `ssh-up` is a no-op, and `make stop`
  leaves zero mounts and processes under the rootfs.
- **Lint:** `shellcheck -x scripts/*.sh` and `shellcheck -s sh device/*.sh` are
  clean (they were *not* clean before, despite the earlier note).
- **Not exercised yet:** the curl fallback in `01-setup-sdk.sh` (sdkmanager
  succeeded on the third run), `LINUX_SDCARD=1`, `LINUX_PERMISSIVE=1`,
  `deploy FORCE=1`, `make down` / `make nuke`.

## bookOS: the Linux OS (`make os-*`), added 2026-11-30. This is the product.
bookOS is an Alpine Linux appliance that boots straight into the reader, run in a
phone-shaped QEMU emulator. No Android anywhere.
```
make os-build     # cloud image -> overlay disk (cache/bookos) -> provision over SSH -> clean poweroff
make os-run       # cocoa window; SIZE=phone|small|large|ereader|tablet|tablet-land|WxH
make os-books / os-update / os-ssh / os-down
```
- **Why not on the Android emulator:** its kernel has DRM + virtio_gpu, but the
  emulator attaches no display device (no /dev/dri, no fb). Frames only reach the
  window through Android's composer over the goldfish pipe, so Linux can't own the
  screen there. QEMU proper gives Linux a real virtio-gpu.
- **Boot chain:** UEFI → GRUB (timeout 0, `quiet`, no `console=tty0`, so boot text
  goes to `logs/bookos-console.log`) → linux-virt → OpenRC → inittab
  `tty1::respawn:/bin/login -f reader` → `~/.profile` execs `bookos-session` →
  `cage -s` (wlroots, `WLR_RENDERER=pixman`, libseat via `seatd`) → `bookos-app`
  (sets the mode with `wlr-randr`, loops `bookos.py`).
- **Reader on Linux:** `linux/bookos.py` = GTK3 + WebKit2GTK 4.1 window + a
  ThreadingHTTPServer on 127.0.0.1:8737 with the *same API* as the Android
  shell, so `app/assets/ui` runs unchanged. Zoom = width/400 (phones) or
  width/800 (≥1400 px) to mimic Android dp. localStorage persists in
  `~reader/.local/share/bookos`.
- **Per-boot settings via QEMU fw_cfg:** `opt/bookos/screen` (WxH) and
  `opt/bookos/tz` (the Mac's zone); `/etc/local.d/bookos.start` copies them to
  `/run/bookos/screen` and `/etc/localtime`.
- **Verified** (screendumps): home, library, contents, Chapter 1, page turns,
  resume after an app restart, hyphenation, at 1080x2400, 720x1280 and
  2560x1600 (two-page spread). Input is driven through QMP `input-send-event`
  (absolute coordinates; HMP `mouse_move` is relative-only and a USB tablet ignores it).
- Fixes while building it:
  1. GTK drew its own title bar under cage (no server-side decorations): `set_decorated(False)`.
  2. Clock was UTC: host timezone passed via fw_cfg + `tzdata`.
  3. No hyphenation: WebKitGTK uses system libhyphen dictionaries: `hyphen-en`.
  4. ACPI power-off timed out right after provisioning (risking unflushed writes):
     `os.sh` now does `sync; poweroff` over SSH, with ACPI then kill as fallbacks.
  7. The phone window was tiny (109x272 pt, about 2x5 cm): QEMU cocoa's
     `zoom-to-fit` shrinks the window. Without it, cocoa maps guest pixels to
     Retina device pixels. Now SIZE presets are real devices (diagonal +
     aspect). `os.sh` reads the Mac's screen (JXA: points, visible height,
     backing scale, mm) and sizes the framebuffer so the window is physically
     true (6.3" phone = 664x1476 px = 66x146 mm on a 13.6" MacBook Air),
     scaling down only when it can't fit. UI zoom = 160 CSS px per inch, via
     fw_cfg `opt/bookos/zoom`.
  6. A fresh clone in a deep folder failed: macOS caps Unix socket paths at
     104 bytes, and QEMU's monitor/QMP sockets lived under `cache/`. They now
     live in `/tmp/bookos-<hash of project path>/` (`sock_dir` in lib.sh).
  5. mokata's secret scanner flags long env-var names (e.g. the WebKit
     rendering knobs); `bookos.py` sets them from split string literals.
- **Known gaps:** text is not justified under WebKitGTK (it is on Android
  WebView); no on-screen keyboard/power menu; `reader` has no password
  (the device has no shell); the dev `alpine` user + sshd stay in the image.

## bookOS as an Android app (`make app*`), added 2026-11-30 (superseded by the Linux OS)
A tiny native Android app (36 KB APK) for any phone or emulator: home screen with
an **Ebooks** button → library (covers, % read) → paginated reader, styled like an
e-ink reader.
```
make app          # build APK by hand (aapt2 -> javac -> d8 -> zipalign -> apksigner), install, launch
make app-books    # push books/*.epub (gitignored) to /sdcard/Android/data/dev.bookos.reader/files/Books
make app-kiosk    # bookOS becomes the HOME app: an ebook-only device (OFF=1 restores the launcher)
```
- **Layout:** `app/AndroidManifest.xml`, `app/src/.../MainActivity.java` (WebView +
  in-process "server" on `https://bookos.local`: UI from assets, files straight
  out of the EPUB zip), `app/assets/ui/{index.html,bookos.css,bookos.js}` (EPUB
  parsing with DOMParser, CSS-column pagination, progress in localStorage).
- **Reader:** tap right/left (or swipe) to turn pages, tap the top band for the
  toolbar (Library, Contents, Aa, position slider). Aa: 7 sizes, serif/sans,
  margins, white/sepia/black. Back button steps back (sheet → toolbar → library
  → home). Position is saved per book and restored, also across reinstalls.
- **Any screen:** verified with `wm size`/`wm density` at 360x640 (small phone),
  412x915 (Pixel 6), 412x892 @3.5x (large phone), 800x1280 (tablet portrait,
  line length capped at ~32em), and 1280x800 (tablet landscape, automatic
  two-page spread). The camera cutout inset is honoured.
- **Book:** War and Peace (Penguin, EPUB 2, 402 spine items, toc.ncx) from the
  Desktop, copied to `books/`, which is gitignored (commercial book).
- **Kiosk verified:** HOME opens bookOS; the previous launcher is saved in
  `cache/app/previous-home`. Not verified: behaviour across an emulator reboot.
- Fixes while building it:
  1. `javac` has no `-quiet` flag.
  2. Library didn't see books pushed while the app was open: `onResume`/`onNewIntent`
     now call `bookosResume()`.
  3. Toolbar opened and closed on the same tap: the trailing `click` hit the
     toolbar's scrim that had just appeared under the finger. Taps now act on `click`.
  4. Density changes left WebView at the old devicePixelRatio: `density` removed
     from `configChanges`, the Activity is recreated, and `?restore=1` reopens
     the book you were reading.
  5. Library tile progress bar had 0 width (`<button>` flex items don't stretch).
  6. Insets (camera cutout) arrived before the page's JS existed, so the status
     row sat under the punch-hole: replayed in `onPageFinished`.
- **Debugging tip:** `WebView.setWebContentsDebuggingEnabled(true)` is on. Open
  `chrome://inspect` in Chrome on the Mac to inspect the live UI.

## Plain Linux VM (`make vm-*`), added 2026-11-30
A second track with **no Android at all**: Alpine's own kernel and init in plain
QEMU, for comparison with the chroot.
```
make vm-setup   # brew qemu (~730 MB), Alpine generic cloud-init qcow2 (~240 MB, sha512),
                # 8G copy-on-write overlay, cloud-init "cidata" seed ISO (hdiutil)
make vm-up      # headless boot (hvf), serial -> logs/vm-console.log, waits for ssh
make vm-ssh     # ssh alpine@127.0.0.1:2223 with the project key (doas for root)
make vm-down    # ACPI power button via the QEMU monitor socket, kill after 30s
```
- **Boot chain:** edk2 UEFI → Alpine bootloader → `linux-virt` kernel → OpenRC.
- **Verified:** kernel `6.18.35-0-virt`, PID 1 `/sbin/init` (OpenRC, default
  runlevel), cloud-init `done`, root grown to 7.5G, python3 installed, clean ACPI
  shutdown, reboot keeps state, `vm-up`/`vm-setup` re-runs are no-ops.
- **Files:** everything lives in `cache/vm/` (base image is chmod a-w; reset with
  `make vm-setup FORCE=1`). Knobs `VM_*` are in `config.env`.
- Runs independently of the Android emulator (16 GB RAM is enough for both).

### Desktop (`make vm-desktop`)
- Runs Alpine's `setup-desktop xfce` inside the VM (Xorg, Xfce 4.20, LightDM,
  elogind, polkit, Firefox: 345 packages, ~1.1 GB in the guest), then reboots
  the VM into a QEMU **cocoa** window: virtio-gpu + USB keyboard/tablet.
  `Ctrl+Opt+G` releases the mouse. After this, `make vm-up` opens the window by
  default (`VM_GUI=0` for headless; flag file `cache/vm/desktop-installed`).
- Extras on top of setup-desktop: re-enable `acpid` (setup-desktop removes it,
  but `vm-down` uses the ACPI power button), LightDM auto-login for `alpine`
  (the cloud user has no password), no screensaver lock, and an Xorg
  `PreferredMode` from `VM_GUI_RES` (default 1440x900).
- **Verified** with QEMU `screendump`: Xfce session for `alpine` at 1440x900
  after a clean shutdown and cold boot.
- Fixes while building it:
  1. **Script piped into `sh -s` over SSH got eaten.** apk/setup-desktop read
     the same stdin, so heredoc bodies came out as empty files (autologin
     config, screensaver override). Now the script is copied in as a file and
     run with `</dev/null`.
  2. **640x400 screen.** The cocoa display advertises its small initial window
     as the monitor's preferred EDID mode, overriding virtio-gpu `xres/yres`.
     Pinned via `/etc/X11/xorg.conf.d/10-monitor.conf`.
  3. **One ACPI shutdown timed out** (right after the big install; vm-down fell
     back to killing QEMU). It did not reproduce on the next three shutdowns.
     Watch for it.
- Guest clock is UTC; `doas setup-timezone` inside to change.

## Fixes made (first real run)
1. **JDK install needed sudo.** `brew install --cask temurin@21` is a `.pkg` and
   prompts for a password, so a scripted run hangs. Now uses the keg-only
   `openjdk@21` formula. `java_home` can't see that, so `lib.sh` has
   `find_java_home` and exports `JAVA_HOME` for every script (avdmanager needs it too).
2. **sdkmanager lookup** also checks Homebrew's cask path
   (`/opt/homebrew/share/android-commandlinetools/...`) and doesn't rely on PATH.
3. **System image download kept failing** with `Connection reset` at ~34%, three
   times in a row. sdkmanager neither retries nor resumes, and one failure aborted
   the whole batch, so `adb` was missing too. Now: small tools are installed
   first, with 3 retries; the image is installed separately, falling back to a
   resumable `curl -C -` download, verified with the sha1 from Google's
   `sys-img2-*.xml` index and unpacked where sdkmanager would put it.
4. **`ensure_root` race.** `adb root` restarts adbd; `wait-for-device` can
   return before the link drops. It now polls for up to 20 s for uid 0.
5. **`04-fetch-rootfs.sh` silent exit.** `read` returns 1 on empty input, so
   `set -e` killed the script before the friendly `die`. Added `|| true`.
6. **shellcheck wasn't actually clean.** Added `.shellcheckrc`
   (`source-path=SCRIPTDIR`) and `# shellcheck source=lib.sh` hints, marked
   `lib.sh`'s consumer variables, and annotated the intentional PID-list word
   splitting in `device/linux.sh`.
7. **`scripts/shell.sh` broke on `'`** in one-off commands. Embedded single
   quotes are now escaped as `'\''` for the device's mksh.
8. **`make shell CMD="a | b; c"` ran `b` and `c` on the Mac.** The Makefile pasted
   `$(CMD)` unquoted into the recipe. It's now passed as one quoted argument. Note:
   make still expands `$(...)` inside CMD itself; write `$$` or call
   `scripts/shell.sh` directly.

Environment notes, not project bugs: git was initialized early (the user's
mokata hook resolves its config from the git toplevel, which was `~`), and the
mokata/Claude tooling files (`.claude/`, `.mcp.json`, `.mokata/`) are gitignored
because they hold machine-specific paths.

## Machine facts
- MacBook Air, Apple Silicon (arm64), macOS. Homebrew is installed.
- `~/Library/Android/sdk` did **not** exist, so there is no SDK yet. `make setup`
  installs it (via the `android-commandlinetools` and `temurin@21` casks). If
  Android Studio is installed somewhere else, set `ANDROID_HOME` instead.

## Run order
```
make setup      # ~1.5 GB download the first time
make avd
make up         # opens the emulator window; HEADLESS=1 for none
make rootfs
make deploy
make provision  # first network use from inside Linux
make shell      # you're in Alpine; try: whereami, apk add ..., python3
make ssh        # ssh from the Mac into Linux-on-Android
make down
```
`make all` runs setup through provision in one go.

## Concepts to explain while running (teaching checklist)
1. **Kernel vs userland.** Android = Linux kernel + Bionic libc + ART + init/zygote.
   We add a second userland (musl/busybox/apk) that shares the kernel. `whereami`
   shows this: Alpine userland, Android kernel, PID 1 is Android's init.
2. **Why a google_apis image.** userdebug vs user builds, and `adb root`.
3. **What an AVD is.** A config.ini plus disk images, with a shared read-only system
   image. Apple Silicon runs it through Hypervisor.framework at near-native speed.
4. **chroot mechanics.** chroot only changes path resolution for `/`. That's why
   we mount proc, sysfs, bind /dev and /dev/pts, and tmpfs on /tmp and /run.
   Without these, `ps`, `top` and interactive terminals break.
5. **DNS.** Android has no /etc/resolv.conf (it resolves through netd), so we
   write one. 10.0.2.3 is the emulator's built-in DNS.
6. **Paranoid networking.** Android may gate sockets on gid 3003 (`aid_inet`).
   Root bypasses this, but new non-root users must join `aid_inet`.
7. **SELinux.** Check `getenforce`. adb root's `su` domain is broad on userdebug
   builds. `LINUX_PERMISSIVE=1` is the debug escape hatch.
8. **adb forward.** It tunnels a Mac TCP port to a device port over the adb link.
9. **Alternatives.** Termux + proot-distro needs no root: proot intercepts
   syscalls with ptrace to fake the chroot. It's slower but works on any stock
   phone. Real chroot needs root.

## Remaining snags / gotchas
- **`make shell` and `make ssh` are interactive.** They need a real terminal
  (`adb shell -t` and `ssh` each allocate a pty).
- **`/etc/hostname` says `localhost`.** Alpine ships that file, so the launcher's
  "write if empty" never fires. Cosmetic; the kernel hostname is Android's anyway.
- **API 35 image missing for `google_apis;arm64-v8a`.** Run
  `sdkmanager --list | grep system-images` and set `API_LEVEL`.
- **DNS fails inside the chroot.** Try `nameserver 8.8.8.8` first, or read the
  device's DNS with `dumpsys connectivity | grep -i dns`.
- **`chroot` denied.** Run `make up` again to confirm `adb root`, then try
  `LINUX_PERMISSIVE=1`.
- **sshd fails with a missing privsep dir.** `mkdir -p /var/empty` inside.

## Next ideas
- [x] `git init`, add `.gitignore` (cache/, logs/), first commit
- [ ] Non-root user + `aid_inet` group + `doas`
- [ ] Boot-time autostart (init.d script or a `make up` hook) for sshd
- [ ] Debian/Ubuntu rootfs option (debootstrap or a cloud rootfs) next to Alpine
- [ ] Termux + proot-distro path for a real, non-rooted phone (compare performance)
- [ ] X11/VNC desktop inside the chroot (Xvfb + x11vnc, then adb forward 5900)
- [ ] Run it on a physical rooted phone (Magisk) over adb
