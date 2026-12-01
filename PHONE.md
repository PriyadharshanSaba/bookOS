# bookOS on a real phone: Samsung Galaxy A5 (2015), SM-A500G/DS

Paste into Claude Code, from the bookOS repo:

> Read CLAUDE.md, HANDOFF.md and PHONE.md. Then take bookOS onto the Galaxy A5
> plugged into this Mac, phase by phase, explaining each step. Run the commands
> yourself and fix anything that breaks. Stop and ask me before every flash.

The owner has agreed that **Android on this phone can be wiped.**

## Why this phone works
- SM-A500G = Snapdragon 410 (MSM8916), the same SoC as the SM-A500F/FU, which
  run **mainline Linux** through postmarketOS (`samsung-a5` device package,
  msm8916-mainline kernel). Display, touch, Wi-Fi, USB and battery work on that port.
- The stock Samsung bootloader can't boot mainline, so we chain-load **lk2nd**
  (msm8916-mainline/lk2nd), an open bootloader that sits in the BOOT partition
  and gives us **fastboot**. Download mode lives in the primary bootloader and is
  never touched, so Odin/Heimdall can always restore stock Android. Low brick risk.
- lk2nd had no entry for the **A500G** (it matches devices by the bootloader
  version string). `lk2nd-add-sm-a500g.patch` adds one that reuses the A500F
  device tree (`msm8916-samsung-a5u-eur`). `lk2nd-a500g.img` is built from
  lk2nd master @09fb57e with that patch
  (sha256 `7eb85d80fae91819c87ba00edefd96d03615a11efc5ccc0c4d3b8795151f861a`).
  Once verified on the phone, send the patch upstream.

## Boot chain on the phone
```
Samsung primary bootloader (download mode: Vol Down + Home + Power)
└── lk2nd in BOOT            open bootloader; fastboot when Vol Down is held at boot
    └── extlinux from the pmOS boot partition
        └── mainline kernel (linux-postmarketos-qcom-msm8916)
            └── OpenRC -> auto-login "reader" on tty1 -> cage -> bookos.py
```
The bookOS layer above the kernel is the same as the QEMU build
(`linux/provision.sh`, `bookos-session`, `bookos-app`, `bookos.py`, `app/assets/ui`).

## Phases

### 0. Identification: DONE from the download-mode screen (2026-11-30)
The phone's passcode is unknown, so adb/USB debugging is NOT available. Skip the
Android steps below and start at Phase 1. The download-mode screen showed:
PRODUCT NAME SM-A500G · CURRENT BINARY Samsung Official · SYSTEM STATUS Official ·
REACTIVATION LOCK OFF · **no FRP LOCK line** (no FRP enforcement) · WARRANTY VOID 0x0 ·
QUALCOMM SECUREBOOT ENABLE (CSB) · RP SWREV S1 T1 H1 R1 A1 P1 · SECURE DOWNLOAD ENABLE.
Flashing lk2nd will permanently flip WARRANTY VOID to 0x1 (Knox e-fuse). The owner knows.
Read the bootloader string and board-id later from lk2nd: `fastboot getvar all`.

### 0 (original, not possible here). Identify the phone (read-only, still on Android)
On the phone: Settings → About → tap *Build number* 7× → Developer options →
**USB debugging ON**, and **OEM unlock ON** if the option exists (Android 6 FRP).
Charge to >60%. Then on the Mac:
```
adb devices
adb shell getprop ro.boot.bootloader     # expect A500GXXU1...  (must start with A500G)
adb shell getprop ro.product.model       # SM-A500G
adb shell cat /sys/class/power_supply/battery/capacity
adb shell 'cat /proc/device-tree/qcom,board-id | od -An -tx4'   # record it (rev number)
```
If the board-id revision isn't 8, edit the `a5ltezh` node's `qcom,board-id`
in the patch. It's cosmetic, because the outer node covers every revision, but keep it accurate upstream.

### 1. Heimdall on the Mac
Heimdall speaks Samsung's download-mode protocol (the open Odin). On Apple
Silicon, build Grimler's maintained fork from source (git.sr.ht/~grimler/Heimdall,
cmake + libusb from brew). Test with the phone in download mode:
`heimdall print-pit --no-reboot`. Save that PIT dump to `cache/phone/`
(it's the partition map, useful for recovery).

### 2. Flash lk2nd (ASK FIRST)
Phone off → hold **Vol Down + Home + Power** → Vol Up to confirm download mode.
```
heimdall flash --BOOT lk2nd-a500g.img
```
Reboot holding **Vol Down**: lk2nd's fastboot menu should appear and
`fastboot devices` should list it. If the screen says the device is
unknown, the A500G match failed: check `fastboot getvar all` (the bootloader string)
and fix the patch.

### 3. Build postmarketOS + bookOS (in the Alpine VM, no USB needed)
pmbootstrap needs Linux. Reuse `make vm-up` (aarch64 Alpine, so it builds natively).
Inside: `doas apk add pmbootstrap`, then:
```
pmbootstrap init        # vendor samsung, device a5, UI: none, kernel: mainline
                        # (pick the non-modem kernel: no SIM needed)
pmbootstrap install --add cage,wlr-randr,seatd,eudev,py3-gobject3,webkit2gtk-4.1,mesa-dri-gallium,font-noto,tzdata,hyphen-en
```
Then apply bookOS on top. The simplest route is `pmbootstrap chroot -r` to run
`linux/provision.sh` with a **PHONE=1** mode:
- no fw_cfg: write `/etc/bookos/screen` = `720x1280` and the zoom directly.
  The A5 panel is 5.0" 720x1280, about 294 ppi, so zoom = 294/160 ≈ **1.84**
  (160 CSS px per inch, same rule as `os.sh`). Make `bookos-app` read
  `/etc/bookos/*` when `/run/bookos/*` is absent.
- the GRUB edits don't apply (lk2nd + extlinux). Put `quiet loglevel=3` into the
  pmOS kernel cmdline through deviceinfo or extlinux instead.
- try `WLR_RENDERER=gles2` here: the Adreno 306 has a real GPU driver (freedreno),
  unlike the VM. Fall back to pixman if it's glitchy.
Export with `pmbootstrap export`. Images are `samsung-a5.img` (rootfs) and the boot image.
Copy them to the Mac (`scp` from the VM).

Add Makefile targets as you go, following the repo conventions (bash 3.2,
idempotent, `FORCE=1` for destructive redo): `phone-build`, `phone-flash`,
`phone-books`, `phone-ssh`.

### 4. Flash the OS (ASK FIRST)
Phone in lk2nd fastboot (hold Vol Down at power-on). Check the samsung-a5
deviceinfo for the partition names (`deviceinfo_flash_fastboot_partition_*`);
rootfs normally goes to **userdata** and the kernel to the lk2nd boot slot:
```
fastboot flash userdata samsung-a5.img   # = make phone-flash
fastboot reboot
```
Do **not** flash boot.img: the mainline kernel + initramfs (~20 MiB) don't fit
lk2nd's 12.5 MiB `boot` slot, and aren't needed. lk2nd reads the msdos table inside
userdata and boots `extlinux.conf` from the pmOS_boot partition.

### 5. Verify, then fill the gaps
- Boots to the bookOS home screen without boot text. Taps and swipes turn pages
  (WebKitGTK gets touch through cage/libinput; check that swipe still works,
  since mouse dragging was the only thing tested in QEMU).
- Books: pmOS gives SSH over USB networking at **172.16.42.1**.
  `make phone-sync` copies your user data (`userdata/`: contacts, Wi-Fi, books) to the phone;
  the OS image itself carries none of it. `make phone-backup` / `phone-restore` save and
  restore the phone's reading progress, settings, field guide marks and contacts.
- Lock: hold Power 0.5 s = real sleep through `bookosd` (panel off, UI frozen, touch
  off); Power wakes. Power analysis: `make phone-power`, `make phone-drain`.
- Next: modem into bookosd (calls/SMS while asleep), a release build without sshd.

## Recovery
- Stuck anywhere: download mode always works (Vol Down + Home + Power).
- Back to Android: flash stock A500G firmware (Android 6.0.1, `A500GXXU1CQ..`,
  region INS/INU) with Heimdall or Odin.
- Never flash anything except BOOT from download mode. Never touch `aboot`/`sbl1`.
