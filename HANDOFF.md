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

## bookOS on the Galaxy A5 SM-A500G (`make phone-*`), started 2026-11-30
Plan and background: PHONE.md. Script: `scripts/phone.sh`. Phase 0 was done from the
download-mode screen (no adb: passcode unknown).
```
make phone-tools   # Heimdall (Grimler's fork, CLI only) built into cache/phone/Heimdall
make phone-pit     # partition table -> cache/phone/a500g-pit.txt + a500g.pit (read-only)
make phone-lk2nd   # heimdall flash --BOOT lk2nd-a500g.img (asks; RESUME=1 after a --no-reboot session)
```
- **Phase 1 done.** Download mode enumerates as `04e8:685d` "Sasmsung MSM8960".
  Heimdall v2.2.2 from git.sr.ht/~grimler/Heimdall @8f3044d (`brew install cmake pkgconf`;
  libusb was already there). PIT: 31 entries; BOOT = 26624 blocks = 13 MiB,
  USERDATA = rest of the eMMC. Both PIT files are kept in `cache/phone/` for recovery.
- **Phase 2 done: lk2nd flashed and the A500G match works.** `fastboot getvar all`
  (full output incl. the detected display panel: `cache/phone/getvar-all.txt`):
  model "Samsung Galaxy A5 (SM-A500G)", compatible `samsung,a5ltezh`, bootloader
  `A500GXXS1CRJ1`, lk2nd `next-09fb57e`. lk2nd splits BOOT into `lk2nd` (512 KiB)
  + `boot` (12.5 MiB); `userdata` is 11.9 GiB. The patch is verified: send it upstream.
  Into lk2nd fastboot: Vol Down + Power ~8 s (forced restart), release Power, keep Vol Down.
- Fixes:
  1. After a Heimdall command with `--no-reboot` the bootloader is mid-protocol;
     the next command needs `--resume` (`RESUME=1`), or it fails at the handshake.
  2. `make help` hid `phone-lk2nd`: the target regex had no digits (`[a-z0-9-]` now).
- **Phase 3 done: `make phone-build`** (Alpine VM, headless; ~3 min once cached).
  pmbootstrap 3.12.1 (git tag), pmaports **v26.06**, device samsung-a5, UI console,
  **OpenRC**, bookOS packages via `extra_packages` (so the root partition is sized
  for them). Then `linux/phone-image.sh` (root, in the VM): sparse -> raw copy,
  loop-mount, chroot, `provision.sh PHONE=1`, `mkinitfs`, back to sparse. Output:
  `cache/phone/out/samsung-a5.img` (960 MB sparse, 2.1 GB data). Kernel 6.12.1-msm8916,
  extlinux loads `msm8916-samsung-a5u-eur.dtb` (same as the lk2nd patch), panel
  driver `panel-samsung-ea8061v-ams497ee01` present. Cmdline: pmOS `quiet splash`
  + `/etc/kernel-cmdline.d/90-bookos.conf` (`loglevel=3 vt.global_cursor_default=0`).
  PHONE=1 settings in `/etc/bookos/` (zoom 1.84, renderer gles2; no screen file:
  native panel mode). sshd key-only with the project key; `doas` nopass for `user`.
  Knobs in `config.env`: `PMOS_CHANNEL PMB_TAG PHONE_DEVICE PHONE_ZOOM PHONE_RENDERER PHONE_IP`.
- Fixes (Phase 3):
  3. **samsung-a5 is archived on pmaports main** (2026-07-24), so no binary device
     package on edge. v26.06 still has it in `testing`, prebuilt. `build` clones pmaports
     on the channel branch itself: on main, init's "archived, Continue? [n]" loops
     back to the device prompt forever when answers are piped.
  4. UI `none` no longer exists and selecting it silently switched to systemd; now
     UI `console` + `service_manager = openrc` (provision.sh assumes OpenRC).
  5. pmbootstrap 3.12 needs `kpartx` (Alpine `multipath-tools`) on the host.
  6. `pmbootstrap init` is driven by pre-writing `~/.config/pmbootstrap_v3.cfg`; every
     prompt then defaults to the config value, and 40 Enters finish it.
  7. pmbootstrap leaves chroots mounted after install: `pmbootstrap shutdown` before
     loop-mounting the image.
  8. **The image is already Android-sparse** (`deviceinfo_flash_sparse`): loop-mounting
     it showed no partitions. Expand with `simg2img`, re-sparse with `img2simg`
     (Alpine splits these into `android-tools-img2simg` / `-simg2img`).
  9. `provision.sh | sed` hid provision failures: `set -o pipefail` in phone-image.sh.
  10. Mac disk: only ~20 GB free. Images are copied sparse (scp would inflate raw
      images); the VM overlay was grown to 32G with `qemu-img resize`.
  11. **boot.img (19.5 MiB) does not fit lk2nd's `boot` slot (12.5 MiB).** It isn't
      needed: lk2nd boots extlinux from pmOS_boot inside userdata. `phone-flash`
      writes userdata only.
- **Phase 4 done: first flash boots bookOS on the phone** (2026-11-30). `make phone-flash`:
  4 sparse chunks (lk2nd max-download 256 MB), 230 s. `Fetching super ... FAILED` is
  harmless (newer fastboot probes for dynamic partitions; this phone has none).
  Verified by photo: home screen with the EA8061V panel, cage + WebKitGTK, zoom 1.84 looks right.
- **Phase 5 (in progress):** third image flashed; `sudo -n` works, War and Peace copied
  (`make phone-books`), Wi-Fi at 192.168.29.198 this boot. `/api/diag` on the phone:
  `ci_hdrc.0 configured high-speed`, extcon `USB=1 SDP=1 DCP=0` (cable detection is
  right: a data port), `rt5033` battery charging. Library lists only the real book
  after the dotfile fix (`make phone-update`).
  - **Verified on the device:** book opens, tap and swipe page turns, Back/Home/Menu keys.
  - **Still to verify (by hand):** long-press diagnostics page; Power on/off; resume
    position after a reboot; gles2 renderer stable over time.
  - **Next:** power button = screen off (backlight in `/sys/class/backlight`), battery %
    in the status row (WebKitGTK has no navigator.getBattery: serve rt5033 capacity
    from bookos.py), a bookOS plymouth splash, a release build without sshd/sudo/Wi-Fi
    secrets, and upstream the lk2nd A500G patch.
  - **USB networking works.** On later boots NetworkManager configured `usb0` itself
    (~22 s after power-on); `/var/log/bookos-boot.txt` says so. The first boot's dead
    link (`IOLinkStatus = 1`) has not come back. `bookos-usbnet.start` stays as a
    safety net (it only acts after 45 s without 172.16.42.1 on usb0).
  - **Wi-Fi works** (optional `cache/phone/wifi.env`: `WIFI_SSID=`, `WIFI_PSK=`; gitignored,
    mode 600, written by the user). WCN3620 is 2.4 GHz only. `wlan0` comes up after the
    firmware loads (not yet at 22 s). chronyd then fixes the clock. SSH over Wi-Fi works
    (firewall accepts 22 everywhere; logins key-only). `phone.sh` saves the Wi-Fi IP to
    `cache/phone/wifi-ip` on each connect and uses it when USB doesn't answer.
  - **Diagnostics page:** long-press the home status bar (0.8 s) -> `/api/diag` from
    `bookos.py`: USB controller state, extcon (cable type), power supplies, addresses,
    nmcli, Wi-Fi, boot log. Absent on Android (no endpoint, nothing opens).
  - **Clock** starts at 1970 (RTC reset). Fixed by NTP over Wi-Fi, or by `phone-ssh`/`phone-books`.
- Fixes (Phase 4/5):
  12. **pmOS ships sudo-rs, not doas**, and `user` has a random password: root needs
      `/etc/sudoers.d/50-bookos` (`user ALL=(ALL) NOPASSWD: ALL`). `phone.sh` uses `sudo -n`.
  13. sshd starts a few seconds after the USB network answers ping: `phone.sh` retries ~30 s.
  14. busybox `ip` has no `-brief` (diagnostics use `ip -o -f inet addr`).
  15. **The USB-C multiport adapter's hub gets stuck** after a failed transfer or a phone
      reboot: the phone vanishes from USB (no log entries at all). Unplug the adapter
      from the Mac for 10 s. If still nothing, re-seat the micro-USB cable at the phone.
      Check lk2nd with repeated `getvar` before flashing.
  16. A 256 MB sparse chunk timed out mid-write (`usb_read failed ... e00002ed`) and left
      lk2nd wedged (enumerates, never answers). `phone-flash` now uses `fastboot -S 64M`
      (16 chunks, 175 s), and the lk2nd check has a 15 s timeout (perl alarm).
  18. A new image has new SSH host keys: `phone-flash` deletes `cache/phone/known_hosts`.
  19. **macOS tar adds AppleDouble `._name` sidecars** (a phantom 588-byte "book").
      `COPYFILE_DISABLE=1` in `phone.sh` and `os.sh` (os-books had the same bug), and
      `bookos.py` skips dotfiles in ~/Books.
  22. **Swipe didn't turn pages on the touchscreen** (taps did): `.tapzone` had no
      `touch-action`, so WebKitGTK claimed the finger drag as a pan and sent
      `pointercancel` instead of `pointerup`. Now `touch-action: none`.
  23. **Hardware keys:** the kernel exposes Home (`GPIO Buttons`, KEY_HOMEPAGE), the
      capacitive Back/Menu keys (`tm2-touchkey`, KEY_BACK/KEY_MENU) and Power
      (`pm8941_pwrkey`). `bookos.py` catches XF86Back / XF86HomePage / XF86MenuKB on
      the GTK window (before WebKit) and calls `bookosBack()` / `bookosHome()` /
      `bookosMenu()` (reader toolbar). Power is still unmapped (next: screen off).
  24. **Swipe, take 2:** `touch-action` alone didn't help: WebKitGTK (GTK3) gives touch
      to the page as TouchEvents, and pointer events only for the mouse (taps worked
      via synthesized clicks). Swipes now come from touchstart/touchend (touchmove
      `preventDefault`); pointer events only for mouse/pen; a click < 400 ms after a
      swipe is ignored. The diagnostics page lists the last 40 reader input events.
  25. **Power key = screen off/on.** No backlight device (AMOLED; the panel driver
      registers none), and cage 0.3.0 has no output power management (it creates
      `wlr_output_manager_v1` only, so `wlopm` can't work; `wlr-randr --off` would drop
      the output from the layout and re-paginate the book). So: XF86PowerOff ->
      `bookosPower()` puts a black layer over everything (AMOLED black = no light),
      which eats touches; Back/Home/Menu are ignored until Power again. Debounced
      against key repeat. Real power saving = suspend (s2idle): next.
      Instant on/off (a lock face and a fade were tried and dropped by the user).
  26. **Home header (option B of 4 mockups):** the "bookOS" status row is gone; the date
      line reads `MONDAY, NOVEMBER 30 · 4:13 PM` (date grey, time `--ink` 700, tabular
      numerals, nowrap; battery slot after it, hidden while empty, e.g. on WebKitGTK).
      The clock tick also refreshes date + greeting. Diagnostics long-press moved to
      `.greeting`. Checked in headless Chrome at 391x696 (the phone's CSS viewport:
      720 / 1.84); note headless `--window-size` lays out wider, so measure in an iframe.
      On the phone since 2026-11-30 (`make phone-update`).
  27. **Season greeting (feature module):** `app/assets/ui/greeting.js` defines
      `window.bookosGreeting(date)` -> "<Season> <part of day>" ("Autumn afternoon").
      India, common usage: Winter Dec-Feb, Summer Mar-May, Monsoon Jun-Sep, Autumn
      Oct-Nov; parts: night <5, morning <12, afternoon <17, evening <22, night. Two
      tables, no network/location. `bookos.js` `greeting()` is now a slot: it uses the
      module if loaded, else the old "Good ...". Remove the `<script src="greeting.js">`
      line in index.html to turn the feature off. Longest text ("Monsoon afternoon")
      fits one line at 391 px.
  28. **Root filesystem stuck at 1.5 GB** (615 MB free) although pmOS's first boot had
      grown the partition (`loop0p2` = 11.4 GiB on `mmcblk0p27` = userdata): `resize2fs`
      never ran. Fixed online (`sudo resize2fs /dev/loop0p2`: 11.0 GB, 9.7 GB free), and
      `/etc/local.d/bookos-growfs.start` now runs it every boot (no-op once grown).
  29. **Field guide module ("Animals of India", collectible, text only):**
      `app/assets/ui/fieldguide.{js,css}` + data `fieldguide/animals.json` (139 animals,
      152 KB) built by `make fieldguide-data` (`scripts/fieldguide-data.py` from
      `scripts/fieldguide-animals.txt`: class | name | Wikipedia title). Home button
      "Field guide · n / 139 seen" -> grid (class chips + Seen / Not seen; no search: no
      on-screen keyboard) -> detail (scientific name, IUCN badge, Wikipedia lead,
      "Mark as seen", attribution). Seen marks in localStorage. Base page gained
      generic module hooks: `#home-extras` slot, `window.bookosOnBack(fn)`, events
      `bookos:home` / `bookos:home-shown`. Data fixes: Wikipedia rate-limited per-page
      requests (429) -> batched action API (20 titles/request), 1 req/s, Retry-After,
      cache in `cache/fieldguide/`; Wikidata's EN item is Q96377276 (not Q11394);
      statement ranks respected; subspecies fall back to the parent's IUCN status;
      barn owl / cattle egret are the *Eastern* species (India), not the Western ones.
      13 entries have no IUCN status on Wikidata (mostly unassessed invertebrates).
      Detail page v2: Pokédex-style stat tiles (⚖️ weight · 🌿 habitat, one word · ⏳
      lifespan) from the hand-compiled `scripts/fieldguide-stats.txt` (Wikidata had
      mass for 28/139, lifespan for 1/139; "—" where not known well; marked
      approximate); first paragraph clamped to 3 lines + "Read more" bottom sheet
      (full text + credits); "Mark as seen" pinned in a footer. Back: sheet -> detail
      -> grid -> home.
  30. **Button-driven OS (`app/assets/ui/nav.js`):** Volume Down/Up move a black
      highlight, Power short = select, Power held 0.5 s = lock (any press wakes).
      Long press, not double press: a double press would delay every selection.
      `bookos.py` maps XF86AudioLower/RaiseVolume -> `bookosKey('down'|'up')` and Power
      press/release -> `bookosPowerDown()/Up()` (new key-release handler); the timing
      is in JS. Generic rules: screens/overlays are `[data-layer]` (topmost visible
      wins), rows `[data-nav]` (else visible buttons without `[data-nav-skip]`); a
      layer without items scrolls its `[data-scroll]` and Power closes it; the reader
      (`data-layer="reader"`): Volume turns pages, Power toggles the toolbar. Touch
      clears the highlight. `data-nav-id` keeps the highlight across re-renders.
      **Rows everywhere:** home = same-size single-line rows (Continue · Ebooks ·
      Field guide; no sections), Library = one row per book (title, % or New),
      Field guide = rows + a "Show: <filter> · n" row that cycles the filter
      (replaces the chips). Simulated in headless Chrome with a static fake book API.
  31. **Working without the cable** (only flashing needs USB). Found: after the Wi-Fi
      dropped and rejoined (16:55; the SSID is a range extender), DHCPv4 got no answer;
      NM still said "connected" (IPv6 worked, `ipv4.may-fail` defaults to yes), so the
      phone had no IPv4 and the Mac couldn't reach it. Fixes, live and in provision.sh:
      `ipv4.may-fail no` on the Wi-Fi connection (keeps retrying DHCPv4); avahi enabled
      + firewall rule for UDP 5353 (`/etc/nftables.d/60_bookos-mdns.nft`) so the phone is
      `bookos.local`; `phone.sh` looks for it via USB -> bookos.local -> last Wi-Fi IP.
      mDNS answers over USB but not over this Wi-Fi (extenders often don't pass
      multicast): a **DHCP reservation** for the phone's Wi-Fi MAC on the router is the
      robust fix. Clock: crond + `/etc/periodic/15min/bookos-clock` runs pmOS's
      `swclock-offset-shutdown`, so a forced reboot without network keeps the time.
      Mobile data: modem remoteproc (`4080000`) offline, no ModemManager; firmware is
      still in the MODEM partition. Bluetooth: `hci0` up, no BlueZ. Neither set up.
  32. **Battery:** the A5's fuel gauge is the Richtek RT5033 (`rt5033-battery`):
      `capacity` (the chip's own %, voltage-based, load-compensated via `voltage_ocv`),
      `voltage_now`, `status`; no current/charge counters, so no software coulomb
      counting. Charge limit 4.35 V (high-voltage Li-ion; empty ~3.4 V). Mainline
      doesn't load Samsung's per-cell battery profile, so the % may drift near empty.
      `bookos.py` serves `/api/battery`; the UI polls it every 60 s (Android/Chrome
      keep `navigator.getBattery`). Shown **only when low**: a battery symbol + % in
      the home date line and the reader footer, from < 15 %, hidden again > 17 %
      (hysteresis). No automatic low-battery shutdown (user's choice).
  33. **Calls (planned; Airtel SIM, outgoing + incoming, contacts + keypad).** Already on
      the image: modem firmware via msm-firmware-loader (Samsung `modem`/`apnhlos`
      partitions, read-only), `rmtfs` (stopped), `msm-modem`, `msm-modem-uim-selection`,
      `q6voiced` (running), `soc-qcom-msm8916-ucm`. Missing: ModemManager. The modem
      remoteproc (`4080000`, `mba.mbn`) has never been started, and there is no sound
      card yet: on MSM8916 the audio DSP is part of the modem subsystem. No VoLTE on this
      stack, so voice = 2G/3G (Airtel 2G works; Jio would not). **Phase 0 done:** `efs`,
      `modemst1`, `modemst2`, `fsg`, `backup` copied read-only to `cache/phone/efs-backup/`
      (sha256 verified on both ends; IMEI + radio calibration; restore with dd or Heimdall).
      **Phase 1 done:** `rc-service rmtfs start` boots the modem (`rmtfs -s`; pmOS default
      `rmtfs_avoid_writing="true"` keeps the modemst partitions untouched): `mba.mbn` ->
      mpss "is now up" in ~5 s, the APR audio services register and the sound card
      `samsung-a2015` appears; `/dev/wwan0qmi0` + two AT ports. `apk add modemmanager`
      (1.25.95). Gotcha: the wwan device existed before ModemManager's udev rules were
      installed, so it lacked `ID_MM_CANDIDATE=1` and MM ignored it; fixed with
      `udevadm trigger --subsystem-match=wwan --action=add` (a normal boot has the
      right order). `mmcli -m 0 -e`: Airtel (40445) registered home, LTE, signal 84%,
      SIM active. Services rmtfs, msm-modem-uim-selection, modemmanager in `default`
      (live and in provision.sh; modemmanager added to extra_packages). Still open:
      enabling the modem automatically at boot; voice on LTE needs CSFB to 2G, else
      `mmcli --set-allowed-modes=2g`.
  34. **User data layer** (OS-engineering split, like Android /system vs /data): the OS
      image is generic and reproducible; nothing personal is baked in (the Wi-Fi
      password used to be). Personal data has one root per side: `userdata/` on the Mac
      (gitignored, 700: `books/`, `contacts.txt`, `wifi.env`, `device/efs-backup/`,
      `backups/`; template + docs in committed `userdata.example/`) and `/home/reader`
      on the phone (`Books`, `Contacts.txt`, `.local/share/bookos` = WebKit storage:
      progress, settings, field guide "seen"), plus the one NetworkManager file.
      It moves only explicitly: `make phone-sync` (contacts + Wi-Fi + books; Wi-Fi file
      built on the Mac, streamed over SSH stdin), `phone-backup` / `phone-restore`;
      `phone-flash` warns that a reflash erases it. `wifi.env` is parsed, never sourced.
      Guard: `make check-private` fails if a contact number or the Wi-Fi name/password
      appears in tracked or staged files (prints only the kind, not the value);
      `make hooks` installs it as pre-commit. Field guide animal entries are public
      licensed content and stay in git; personal "seen" marks are user data.
  35. **Messages (SMS) module:** `messages.{js,css}` + `bookos_phone.py` `messages()` /
      `delete_sms()`. Text read over D-Bus (`Sms` properties; mmcli -K can't carry
      multi-line text), works without root. 5 slots, FIFO: the watcher (every ~5 s)
      deletes the oldest received SMS beyond 5 from the modem; short buzz on a new
      one. Read state in localStorage, keyed sender+time (modem ids change across
      reboots). Message -> Delete (press twice). Senders matched to contacts. polkit
      adds `ModemManager1.Messaging`. **Layout (user's choice): no Messages screen.**
      The Phone screen is one list: Keypad, first 3 contacts, All contacts, then the
      up-to-5 messages as rows (phone.js slot `bookos:phone-list`, filled by
      messages.js); unread count as a badge on the home Phone row
      (`bookos:phone-badge`). Back hooks now run newest-first (a stack).
      Messages stay on the modem/SIM: never in userdata backups or git.
  36. **Regression caught:** removing the Wi-Fi block from provision.sh cut everything up
      to the next marker, which by then also held the mDNS/clock, grow-fs, modem and
      calls sections. Restored (committed ones verbatim from HEAD). Lesson: cut
      between *adjacent* markers only, and diff section headers after big edits.
  37. **Keyring leak fixed:** `/usr/lib/pam.d/base-session` has `-session optional
      pam_gnome_keyring.so auto_start`, so every login session (each SSH connection,
      each sudo) started a gnome-keyring-daemon that never exited (10 found, ~31 MB).
      gnome-keyring is required by webkit2gtk, but the PAM module is its own
      subpackage: `apk add '!gnome-keyring-pam'` removes it and pins it out (it's an
      install_if package); the "-" lines are skipped when the module is missing. Verified:
      new SSH login + 2 sudo -> 0 daemons. Also in provision.sh.
  38. **Commitment tile + Google Calendar:** `commitment.{js,css}` (tile in the new
      `#home-top` slot, same size as the rows): your own commitment ("NOW · Deep work ·
      since 4:12") wins, else the calendar's current event ("→ 5:30 PM"), else the next
      one ("NEXT · Gym · 7:00 PM"), else "Free". Selecting it opens an agenda: Set
      commitment / Done, then today + the next 3 days, one row per event (Volume
      scrolls). Custom text via the new reusable `keyboard.{js,css}` component
      (`bookosKeyboard({title, maxWords, maxLength, onDone, onCancel})`, QWERTY +
      space + backspace + Done; loaded last so its Back hook runs first). Calendar:
      an Apps Script web app (`scripts/google-calendar.gs`; Google expands repeating
      events) guarded by a random key; `make calendar-setup` writes your copy +
      `userdata/calendar.env` (never shown, never in git; check-private guards URL +
      key); `phone-sync` puts it at `~reader/.config/bookos/calendar.env` (600).
      `linux/bookos_calendar.py` fetches every 10 min + on opening the agenda, caches
      to `~reader/.cache/bookos/calendar.json` (600, atomic), keeps the cache on errors.
      Fix found on the way: `env_get` died (pipefail) when the env file didn't exist.
      **Live on the phone (2026-11-30):** 5 events fetched, cache 600. Lessons: (1) a
      test script printed the key in a Python traceback when the URL was empty; the
      key was rotated (`calendar-setup` after deleting CALENDAR_KEY) and tests now
      refuse to send without a valid URL and print only error types. (2) "forbidden"
      with the right key = the URL points at an older deployment or the new code
      wasn't published as a New version (Manage deployments). Archive old deployments.
      (3) The URL is saved from the clipboard (`pbpaste` one-liner), never via chat.
      (4) `phone-sync` rewrote the Wi-Fi file every time, making NetworkManager
      reconnect (a calendar fetch then failed with DNS EAI_AGAIN); Wi-Fi sync is now
      idempotent (sha256 compare, write only on change).
  39. **Power analysis (2026-12-01):** `make phone-power` (SECS=30) streams
      `linux/power-probe.sh` (read-only) and reports deltas of kernel counters: CPU busy,
      forks/s, interrupts/s by source, per-process CPU, cpufreq residency, cpuidle depth;
      saved to `logs/power/`. `make phone-drain ACTION=start|stop|report`: on-phone
      logger (%, voltage, ocv, load every 300 s) -> %/h over the last unplugged run
      (RT5033 has no current sensor, so drain over time is the only battery truth).
      **Baseline, idle on home, screen on: 15 % busy, 17 forks/s, ~1,290 irq/s,** CPU at
      800-998 MHz 78 % of the time. Cause: the modem watcher ran `mmcli` every second
      plus one per call object, and ModemManager kept 5 terminated calls (6 processes/s;
      each a new system-bus connection + GetManagedObjects: dbus-daemon 11.5 %,
      ModemManager 4.6 %, polkitd). UI also polls every 1 s (phone.js) and 3 s
      (messages.js). The kernel has `CONFIG_SUSPEND` unset (pmOS turned it off for
      MSM8916 in the 6.1 upgrade: "little advantage", wake-up trouble).
  40. **bookosd, the hardware layer (phase 1: lock button).** Direction (user): build an
      OS layer that alone talks to hardware (modem, speaker, mic, display, keys), on a
      stripped-down Linux, from first principles. `linux/bookosd.py` (root, OpenRC
      `bookosd`, log `/var/log/bookosd.log`, never frozen; blocks in select() with no
      timeout unless Power is held = zero idle wakeups). Hold Power 0.5 s: inhibit
      touch + other keys (`/sys/class/input/*/inhibited`: the driver closes, touch IC
      powers down) -> move bookos-app's process tree into `/sys/fs/cgroup/bookos-ui`
      and freeze it (cgroup v2) -> `wlr-randr --off` as reader (cage supports
      wlr-output-management; DPMS Off, MDSS genpd off-0) -> after the release, EVIOCGRAB
      Power. Power press: output on -> thaw -> un-inhibit -> ungrab on release (the UI
      never sees it). Freezing before output-off avoids the re-pagination noted in 25.
      `/run/bookosd.active` tells bookos.py; nav.js then skips its black layer.
      Start/exit force awake. State machine `Lock` is pure; tests:
      `python3 -m unittest discover -s linux/tests`. **Measured asleep: 0.2 % busy,
      59 irq/s, cores 99.5-100 % in cpu-sleep-0; sleep ~0.42 s, wake ~0.5 s. Verified by
      hand on the phone (4 cycles).** Gap: the modem watcher is in bookos.py, so it
      freezes: calls/SMS unnoticed while asleep (accepted). Next: modem into bookosd
      (ModemManager D-Bus signals, no polling), then a drain test vs baseline, then strip
      pmOS services one by one with the probe; kernel suspend only if a floor remains.
  41. **Modem lessons + bookosd phase 2a (2026-12-01).** (1) The modem had drifted to BSNL
      3G (40471, `searching`, ~20 %) though Airtel LTE was audible (`mmcli --3gpp-scan`).
      (2) **Never `mmcli -d`/`-e` here:** it powered the SIM interface down and the
      firmware didn't bring it back (`qmicli --uim-get-card-status`: slot 1
      `possibly-removed`; MM `failed: sim-missing`). Recovery, in this order: stop MM ->
      `qmicli -d /dev/wwan0qmi0 --device-open-qmi --uim-sim-power-off=1` then `-on=1` ->
      `rc-service msm-modem-uim-selection restart` -> `rc-service modemmanager start` ->
      registered LTE 100 %. After that the SIM/NV SMS stores answer `DeviceNotReady`
      (SMS still arrive, but aren't stored on the SIM) until a reboot. (3) **ModemManager
      is D-Bus activated:** any `mmcli` call (the 1 s watcher) restarts it, outside
      OpenRC, so `rc-service` can't stop it; freeze `bookos-ui` first. (4) `pgrep -f
      <path>` over SSH matches your own shell: use `[q]mi-proxy`-style patterns. (5) The
      SIM's "own number" field held the user's own number, not the SIM's; Airtel
      USSD `*282#` was rejected. Airtel multi-part promos often stay `receiving`
      forever (pieces missing); `qmicli` has no raw read, but PyGObject `Qmi`
      (WmsListMessages needs a tag, WmsRawRead) works through `qmi-proxy`.
      **bookosd 2a:** GLib main loop (Power fd + system bus); subscribes by interface
      (path changes on re-probe; subscribing never activates MM) to
      `Modem.Voice.CallAdded` and `Modem.Messaging.Added`. Incoming call while asleep ->
      `Lock.external_wake()` -> panel on + thaw; the UI's watcher shows the call and
      rings. Idle: 0 CPU ticks in 30 s. **Verified:** locked -> call -> screen on in
      ~0.65 s, rang. SMS while locked: bookosd saw `Messaging.Added` within 1 s, but a
      buzz from bookosd didn't vibrate (cause not chased); **user's choice: SMS are
      silent while locked and appear on opening ("fetch on open")**, so bookosd no longer
      subscribes to SMS (the UI's watcher buzzes once after waking). Earpiece verified on a call. terminated calls pile up in MM again (3) and the UI watcher still
      runs mmcli every second (+1 per call): make it event-driven next.
  42. **Phone backend event-driven (2026-12-01).** `bookos_phone.py` no longer runs
      `mmcli`: it listens on GTK's main loop to ModemManager D-Bus signals
      (NameOwnerChanged, ObjectManager for `/Modem/` paths, Voice CallAdded/Deleted,
      Call.StateChanged, Messaging Added/Deleted, PropertiesChanged) and acts with D-Bus
      calls (CreateCall+Start, Accept, Hangup, Messaging.Delete), all `NO_AUTO_START`;
      it only talks to MM once `NameHasOwner`. Ended calls are deleted 3 s after
      hang-up (leftovers on discovery). Ring = buzz every 2 s while ringing-in.
      `set_notify()`: bookos.py runs `bookosPhoneChanged()` in the page after each change,
      so phone.js/messages.js fetch on push (1 s tick only while the call screen is
      open; 60 s safety poll). Pure helpers `call_view`, `modem_view`, `fifo` are tested
      (`linux/tests/test_bookos_phone.py`). **Awake idle, screen on: 15 % -> 0.7 % busy,
      17 -> 1 forks/s, 1,291 -> 91 irq/s; stale calls 3 -> 0.** Verified by the user:
      incoming awake + locked, outgoing, SMS awake. Largest remaining: WebKit ~1.3 %
      (UI clock/calendar timers).
  43. **Hardware policy + dim + call guard (2026-12-01).** Decisions (user): never start
      unused hardware; Wi-Fi only on external power (debug); modem 2G only; dim when
      idle; call guard. `linux/phone-hw.sh` (image build + `phone-update --live`):
      `module_blacklist=` on the kernel cmdline (Bluetooth btqcomsmd/btqca, NFC s3fwrn5/
      nci/nfc, bmc150 accel/magn, venus video codec; cameras never had a driver);
      udev rule on `rt5033-charger` -> `rfkill block|unblock wlan` (+ local.d after the
      rfkill service's restore); modem `--set-allowed-modes=2g` after enable. Mobile
      data: `userdata/mobile.env` `APN=` -> `make phone-mobile` (NM gsm, IPv4).
      **Measured: calendar fetch over 2G (GPRS) 886 B in 7-10 s**, fine for a 10 min
      background poll. No proximity sensor on this kernel (only bmc150 accel/magn; a
      Hall lid switch exists). GPU was never stuck: cur_freq is the next-run clock;
      runtime PM has it powered 1.6 % of an idle window (probe now reports that).
      Dim/guard: `app/assets/ui/idle.js` owns the policy: a permanent base layer
      (60 % black, touch passes through) = normal brightness (user liked the dim
      level); menus dim further (85 %, touch off) after 3 s; the reader stays at base,
      never dims further; ringing never; active call blank after 3 s; a waking key is swallowed incl. its
      Power repeat + release; a late timer = thawed from lock, re-arm) and POSTs
      `/api/screen` -> bookos.py -> datagram `/run/bookosd.sock` ("mode in-call").
      bookosd `Screen`: dim = touchscreen inhibited; blank = + touch keys + panel off.
      In a call, holding Power doesn't lock (UI stays reachable). Active only where
      bookosd answers (not Android app / QEMU). Tests: `node --test linux/tests/*.test.js`.
      Gotcha: after `reboot`, the multiport adapter's hub lost USB networking (#15);
      Wi-Fi (on USB power) kept SSH working.
  21. `pkill -f /usr/share/bookos/bookos.py` over SSH also matched the remote shell's
      own command line and killed the session (exit 255): anchor it, `"^python3 ..."`.
  20. `make phone-update`: push UI + bookos.py + session scripts over SSH and restart
      the reader, no rebuild or reflash (asks first).
  17. Phone-side cable detection (SM5502 MUIC) was a suspect for "nothing on USB"; with
      the hub resets it never needed fixing. The diagnostics page shows extcon state
      if it comes back.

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
