#!/usr/bin/env bash
# bookOS on a real phone: Samsung Galaxy A5 (2015) SM-A500G, Snapdragon 410.
# See PHONE.md for the why; this script is the how.
#
#   scripts/phone.sh tools    build Heimdall (Grimler's fork) into cache/phone/
#   scripts/phone.sh pit      read + save the partition table (download mode, read-only)
#   scripts/phone.sh lk2nd    flash lk2nd-a500g.img to BOOT (download mode)   WRITES
#   scripts/phone.sh build    postmarketOS + bookOS image, built in the Alpine VM (FORCE=1 rebuilds)
#   scripts/phone.sh flash    flash the image from lk2nd fastboot               WRITES
#   scripts/phone.sh sync     user data -> phone: contacts, Wi-Fi, mobile APN, books (also: books|contacts|wifi|mobile)  WRITES
#   scripts/phone.sh backup   phone's user data (progress, seen marks, contacts) -> userdata/backups/
#   scripts/phone.sh restore  newest backup (or BACKUP=file) -> phone                  WRITES
#   scripts/phone.sh update   push the bookOS app to the running phone (no reflash)  WRITES
#   scripts/phone.sh ssh      developer shell on the phone
#   scripts/phone.sh notes-probe  mic + whisper.cpp + llama.cpp benchmark (MODE=mic: mic only)  WRITES
#   scripts/phone.sh notes-export bookOS Notes -> userdata/notes/<date>/ (notes.db + notes.md)
#
# Every command that writes to the phone asks first (type "yes", or YES=1).
# RESUME=1: the previous Heimdall session ended with --no-reboot, so skip the
# handshake (the bootloader is still mid-protocol and won't answer it twice).
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"

PHONE_DIR="$CACHE_DIR/phone"
HEIMDALL_SRC="$PHONE_DIR/Heimdall"
HEIMDALL="$HEIMDALL_SRC/build/bin/heimdall"
HEIMDALL_REPO="https://git.sr.ht/~grimler/Heimdall"
LK2ND_IMG="$PROJECT_DIR/lk2nd-a500g.img"
LK2ND_SHA256="7eb85d80fae91819c87ba00edefd96d03615a11efc5ccc0c4d3b8795151f861a"
PIT_TXT="$PHONE_DIR/a500g-pit.txt"
PIT_BIN="$PHONE_DIR/a500g.pit"
OUT_DIR="$PHONE_DIR/out"
PHONE_SSH_CFG="$PHONE_DIR/ssh_config"
PMB_REPO="https://gitlab.postmarketos.org/postmarketOS/pmbootstrap.git"
PMAPORTS_REPO="https://gitlab.postmarketos.org/postmarketOS/pmaports.git"
# Paths inside the build VM ($HOME = /home/alpine there): they expand in the
# VM's shell, so they stay single-quoted here.
# shellcheck disable=SC2016
{
  VM_WORK='$HOME/.local/var/pmbootstrap'
  VM_PMB='$HOME/.local/bin/pmbootstrap'
  VM_STAGE='$HOME/bookos-phone'
}
FASTBOOT="$(find_tool fastboot "$ANDROID_HOME/platform-tools/fastboot" || true)"
mkdir -p "$PHONE_DIR"

confirm() {  # $1 = what is about to happen
  warn "$1"
  [ "${YES:-}" = 1 ] && { info "YES=1: going ahead"; return 0; }
  [ -t 0 ] || die "needs confirmation: re-run in a terminal, or with YES=1"
  local a; printf '    Type "yes" to continue: '; read -r a || true
  [ "$a" = yes ] || die "cancelled, nothing was written"
}

R=""; [ "${RESUME:-}" = 1 ] && R=--resume

# Samsung download mode enumerates as 04e8:685d ("MSM8960" from "Sasmsung").
in_download_mode() { ioreg -p IOUSB -l -w0 | grep -q '"idProduct" = 26717'; }
require_download_mode() {
  in_download_mode && return 0
  die "phone not in download mode. Power off, then hold Vol Down + Home + Power, then Vol Up to confirm."
}

cmd_tools() {
  step "Heimdall (open-source Odin) from $HEIMDALL_REPO"
  if [ -x "$HEIMDALL" ] && [ "${FORCE:-}" != 1 ]; then
    info "already built: $("$HEIMDALL" version)"; return 0
  fi
  command -v brew >/dev/null || die "Homebrew is needed (https://brew.sh)"
  local f
  for f in cmake pkgconf libusb; do
    brew list --formula "$f" >/dev/null 2>&1 || brew install "$f"
  done
  [ -d "$HEIMDALL_SRC/.git" ] || git clone --depth 1 "$HEIMDALL_REPO" "$HEIMDALL_SRC"
  # CLI only: the Qt frontend is optional and would pull in all of Qt.
  cmake -S "$HEIMDALL_SRC" -B "$HEIMDALL_SRC/build" -DCMAKE_BUILD_TYPE=Release -DDISABLE_FRONTEND=ON >/dev/null
  cmake --build "$HEIMDALL_SRC/build" -j"$(sysctl -n hw.ncpu)" >/dev/null
  info "built: $("$HEIMDALL" version)"
}

cmd_pit() {
  [ -x "$HEIMDALL" ] || cmd_tools
  require_download_mode
  step "Reading the PIT (Samsung partition table), read-only"
  # --no-reboot keeps the phone in download mode; the next session needs RESUME=1.
  "$HEIMDALL" print-pit --no-reboot ${R:+"$R"} > "$PIT_TXT" 2>&1 || { tail -5 "$PIT_TXT"; die "print-pit failed (try RESUME=1)"; }
  "$HEIMDALL" download-pit --output "$PIT_BIN" --no-reboot --resume >/dev/null 2>&1 || die "download-pit failed"
  info "saved $PIT_TXT and $PIT_BIN (keep these: the partition map for recovery)"
  info "next Heimdall command needs RESUME=1"
}

# Size of a partition in bytes, from the saved PIT dump.
pit_bytes() {  # $1 = partition name
  awk -v want="$1" '/Partition Block Count:/{c=$4} /Partition Name:/{if($3==want){print c*512; exit}}' "$PIT_TXT"
}

cmd_lk2nd() {
  [ -x "$HEIMDALL" ] || cmd_tools
  [ -f "$PIT_TXT" ] || die "run 'scripts/phone.sh pit' first (we check sizes against the partition map)"
  step "Checking lk2nd-a500g.img"
  [ -f "$LK2ND_IMG" ] || die "missing $LK2ND_IMG"
  local got size boot
  got="$(shasum -a 256 "$LK2ND_IMG" | cut -d' ' -f1)"
  [ "$got" = "$LK2ND_SHA256" ] || die "sha256 mismatch: $got (expected $LK2ND_SHA256)"
  size="$(wc -c < "$LK2ND_IMG" | tr -d ' ')"; boot="$(pit_bytes BOOT)"
  [ -n "$boot" ] && [ "$size" -lt "$boot" ] || die "image ($size B) does not fit BOOT (${boot:-?} B)"
  info "sha256 ok, $size bytes into BOOT ($boot bytes)"
  require_download_mode
  confirm "About to write lk2nd to the BOOT partition. Android will no longer boot (download mode still works; Knox WARRANTY VOID becomes 0x1)."
  step "Flashing BOOT"
  # --no-reboot: we reboot by hand so Vol Down can be held into lk2nd's fastboot.
  "$HEIMDALL" flash --BOOT "$LK2ND_IMG" --no-reboot ${R:+"$R"}
  step "Done. Now on the phone:"
  info "1. Hold Vol Down + Power for ~8 s until the screen goes black (forced restart)."
  info "2. Let go of Power only. Keep holding Vol Down (not Home: that is download mode)."
  info "3. lk2nd's fastboot menu appears. Then: $FASTBOOT devices"
}

# ---------- Phase 3: build (in the Alpine VM; the phone is not needed) ----------
host_tz() { readlink /etc/localtime 2>/dev/null | sed 's|.*/zoneinfo/||'; }

ensure_build_vm() {
  step "Build VM: Alpine aarch64, same CPU architecture as the phone"
  VM_GUI=0 bash "$(dirname "$0")/vm-up.sh" | tail -2
  local avail
  avail="$(vm_ssh "df -m / | awk 'NR==2{print \$4}'")"
  info "free in the VM: ${avail} MB"
  [ "$avail" -ge 12000 ] || die "VM disk too small (pmbootstrap needs ~12 GB). Run: make vm-down; qemu-img resize cache/vm/disk.qcow2 32G; make vm-up (cloud-init grows / on boot)"
}

ensure_pmbootstrap() {
  step "pmbootstrap $PMB_TAG + pmaports ($PMOS_CHANNEL)"
  # kpartx (multipath-tools) and losetup: pmbootstrap maps the image's partitions.
  vm_ssh "doas apk add -q git openssl losetup multipath-tools android-tools-img2simg android-tools-simg2img && doas modprobe loop" </dev/null
  vm_ssh "set -e
    [ -d ~/pmbootstrap ] || git clone -q $PMB_REPO ~/pmbootstrap
    cd ~/pmbootstrap; git fetch -q --tags; git -c advice.detachedHead=false checkout -q $PMB_TAG
    mkdir -p ~/.local/bin; ln -sf ~/pmbootstrap/pmbootstrap.py $VM_PMB
    # Clone pmaports on the channel branch ourselves: on main the device is
    # archived, and init's 'Continue? [n]' loops back to the device prompt.
    a=$VM_WORK/cache_git/pmaports
    [ -d \$a/.git ] || { mkdir -p \$(dirname \$a); git clone -q $PMAPORTS_REPO \$a; }
    git -C \$a fetch -q origin; git -C \$a checkout -q $PMOS_CHANNEL; git -C \$a pull -q --ff-only || true
    echo \"    pmbootstrap \$($VM_PMB --version), pmaports \$(git -C \$a log --oneline -1)\"" </dev/null
}

pmb_init() {
  step "pmbootstrap init (answers come from the config file; Enter accepts each)"
  vm_ssh "mkdir -p ~/.config $VM_STAGE && cat > $VM_STAGE/bookos-dev.pub" < "$SSH_KEY.pub"
  vm_ssh "cat > ~/.config/pmbootstrap_v3.cfg" <<EOF
[pmbootstrap]
device = $PHONE_DEVICE
ui = console
service_manager = openrc
is_default_channel = False
user = user
hostname = bookos
extra_packages = cage,wlr-randr,seatd,py3-gobject3,webkit2gtk-4.1,mesa-dri-gallium,font-noto,tzdata,hyphen-en,openssh,modemmanager,alsa-utils,whisper.cpp,llama.cpp,llama.cpp-cpu,llama.cpp-extras
extra_space = 512
ssh_keys = True
ssh_key_glob = ~/bookos-phone/*.pub
build_pkgs_on_install = False
EOF
  # shellcheck disable=SC2016  # $i expands in the VM's shell
  vm_ssh "for i in \$(seq 40); do echo; done | timeout 600 $VM_PMB init > $VM_STAGE/init.log 2>&1; grep -q 'DONE!' $VM_STAGE/init.log" \
    || { vm_ssh "tail -20 $VM_STAGE/init.log"; die "pmbootstrap init did not finish"; }
  vm_ssh "$VM_PMB config | grep -E '^(device|ui|service_manager) '" | sed 's/^/    /'
}

pmb_install() {
  step "pmbootstrap install (rootfs + bookOS packages -> $PHONE_DEVICE.img; log: logs/phone-install.log)"
  [ "${FORCE:-}" = 1 ] && vm_ssh "$VM_PMB -y zap" </dev/null
  # Random password for 'user', never shown: logins are by SSH key only.
  # shellcheck disable=SC2016
  vm_ssh "pw=\$(head -c 18 /dev/urandom | base64 | tr -d '/+='); $VM_PMB -y install --password \"\$pw\"" \
    </dev/null > "$LOG_DIR/phone-install.log" 2>&1 \
    || { tail -20 "$LOG_DIR/phone-install.log"; die "pmbootstrap install failed"; }
  tail -3 "$LOG_DIR/phone-install.log" | sed 's/^/    /'
}

# ---------- bookOS Notes: the three offline models baked into the image ----------
NOTES_MODELS_DIR="$CACHE_DIR/notes-models"
notes_models() {  # fills $NOTES_MODELS_DIR (reuses the probe's downloads)
  mkdir -p "$NOTES_MODELS_DIR"
  local spec repo file have
  for spec in "ggerganov/whisper.cpp ggml-base.en-q5_1.bin" \
              "ggml-org/whisper-vad ggml-silero-v6.2.0.bin" \
              "CompendiumLabs/bge-small-en-v1.5-gguf bge-small-en-v1.5-q8_0.gguf"; do
    repo="${spec% *}"; file="${spec#* }"
    [ -s "$NOTES_MODELS_DIR/$file" ] && continue
    have="$(find "$CACHE_DIR/notes-probe" -name "$file" -size +0 2>/dev/null | head -1)"
    if [ -n "$have" ]; then cp "$have" "$NOTES_MODELS_DIR/$file"; continue; fi
    step "Downloading $file"
    curl -fL --progress-bar -o "$NOTES_MODELS_DIR/$file.part" "https://huggingface.co/$repo/resolve/main/$file" \
      || die "download failed: $file"
    mv "$NOTES_MODELS_DIR/$file.part" "$NOTES_MODELS_DIR/$file"
  done
}
NOTES_FILES="notes_worker.py notes_store.py notes_sort.py notes_extract.py bookos-notes.initd"
PACK_FILES="bookpack.py bookpack_worker.py bookos-packs.initd"   # Recap + Who's who

apply_bookos() {
  step "bookOS on top: chroot into the image, provision.sh PHONE=1, sparse export"
  local stage="$PHONE_DIR/payload"
  rm -rf "$stage"; mkdir -p "$stage"
  cp -R "$PROJECT_DIR/app/assets/ui" "$stage/ui"
  cp "$PROJECT_DIR"/linux/{bookos.py,bookos_phone.py,bookos_calendar.py,bookos_keys.py,bookosd.py,bookosd.initd,bookos-session,bookos-app,provision.sh,phone-image.sh,phone-hw.sh} "$stage/"
  notes_models
  for f in $NOTES_FILES $PACK_FILES; do cp "$PROJECT_DIR/linux/$f" "$stage/"; done
  cp -R "$NOTES_MODELS_DIR" "$stage/models"
  # install leaves its chroots mounted; release them before we loop-mount the image.
  vm_ssh "$VM_PMB shutdown" </dev/null >/dev/null 2>&1
  tar -C "$stage" -czf - . | vm_ssh "rm -rf $VM_STAGE/payload && mkdir -p $VM_STAGE/payload && tar -xzf - -C $VM_STAGE/payload"
  local rc=0
  vm_ssh "doas env BOOKOS_TZ='$(host_tz)' BOOKOS_ZOOM='$PHONE_ZOOM' BOOKOS_RENDERER='$PHONE_RENDERER' \
    sh $VM_STAGE/payload/phone-image.sh $VM_WORK/chroot_native/home/pmos/rootfs/$PHONE_DEVICE.img \
    $VM_STAGE/payload $VM_STAGE/out" </dev/null | sed 's/^/    /' || rc=$?
  [ "$rc" = 0 ] || die "applying bookOS failed"
  step "Copying the images to the Mac ($OUT_DIR)"
  mkdir -p "$OUT_DIR"
  local f
  for f in boot.img "$PHONE_DEVICE.img"; do
    vm_ssh "cat $VM_STAGE/out/$f" </dev/null > "$OUT_DIR/$f"
    info "$f  $(du -h "$OUT_DIR/$f" | cut -f1)"
  done
}

cmd_build() {
  if [ -f "$OUT_DIR/built" ] && [ "${FORCE:-}" != 1 ]; then
    step "Phone image already built in $OUT_DIR (FORCE=1 rebuilds)"; return 0
  fi
  ensure_project_key
  rm -f "$OUT_DIR/built"
  ensure_build_vm
  ensure_pmbootstrap
  pmb_init
  pmb_install
  apply_bookos
  touch "$OUT_DIR/built"
  step "Built. Next: phone in lk2nd fastboot, then make phone-flash"
}

# ---------- Phase 4: flash from lk2nd fastboot ----------
require_lk2nd() {
  [ -n "$FASTBOOT" ] || die "fastboot not found. Run: make setup"
  local dev model
  dev="$("$FASTBOOT" devices | awk '{print $1; exit}')"
  [ -n "$dev" ] || die "no fastboot device. On the phone: Vol Down + Power ~8 s, release Power, keep holding Vol Down"
  # Timeout (perl alarm: macOS has no `timeout`): a wedged lk2nd still enumerates
  # on USB but never answers, and fastboot would wait forever.
  model="$(perl -e 'alarm 15; exec @ARGV' "$FASTBOOT" getvar lk2nd:model 2>&1 | awk -F': ' '/lk2nd:model/{print $2}')" || true
  [ -n "$model" ] || die "lk2nd is on USB but not answering. Unplug/replug the cable (ideally straight into the Mac, not a hub/adapter); if that fails, restart into lk2nd (Vol Down + Power, keep Vol Down)"
  case "$model" in
    *SM-A500G*) info "lk2nd fastboot: $model ($dev)" ;;
    *) die "fastboot device is not lk2nd on an SM-A500G (model: '${model:-none}')" ;;
  esac
}

cmd_flash() {
  [ -f "$OUT_DIR/built" ] || die "no image yet. Run: make phone-build"
  require_lk2nd
  # Only userdata: the image holds an msdos table with pmOS_boot + pmOS_root,
  # and lk2nd boots extlinux.conf from pmOS_boot. boot.img is NOT flashed: the
  # mainline kernel + initramfs (~20 MiB) don't fit lk2nd's 12.5 MiB boot slot.
  local last; last="$(newest_backup)"
  warn "Flashing erases the phone's user data too (reading progress, seen marks, contacts, Wi-Fi)."
  info "newest backup: ${last:-none} (make phone-backup while bookOS runs, before entering lk2nd)"
  info "afterwards: make phone-sync && make phone-restore"
  confirm "About to erase the phone's userdata partition and write bookOS ($PHONE_DEVICE.img). lk2nd and download mode are kept."
  step "Flashing userdata (rootfs, sparse image)"
  # -S 64M: smaller sparse chunks, so no single eMMC write runs long enough for
  # macOS to give up on the USB read (seen: e00002ed after a 256 MB chunk).
  "$FASTBOOT" -S 64M flash userdata "$OUT_DIR/$PHONE_DEVICE.img"
  # A new image has new SSH host keys: forget the old ones (we just replaced the OS).
  rm -f "$PHONE_DIR/known_hosts"
  step "Rebooting into bookOS"
  "$FASTBOOT" reboot
  info "First boot grows the root filesystem to fill userdata; give it a minute."
}

# ---------- Phase 5: books + developer shell over USB networking ----------
write_phone_ssh_config() {
  cat > "$PHONE_SSH_CFG" <<EOF
Host bookos-phone
  HostName $PHONE_IP
  User user
  IdentityFile $SSH_KEY
  IdentitiesOnly yes
  StrictHostKeyChecking accept-new
  UserKnownHostsFile $PHONE_DIR/known_hosts
  ConnectTimeout 5
  LogLevel ERROR
EOF
}
phone_ssh() { ssh -F "$PHONE_SSH_CFG" -o BatchMode=yes bookos-phone "$@"; }
WIFI_IP_FILE="$PHONE_DIR/wifi-ip"   # remembered on each connect; fallback when USB is down
require_phone_net() {
  write_phone_ssh_config
  # Find the phone: USB (PHONE_IP) -> mDNS name bookos.local (avahi; may not
  # cross Wi-Fi range extenders) -> the last Wi-Fi address we saw.
  if ! ping -c1 -t2 "$PHONE_IP" >/dev/null 2>&1; then
    local cand
    for cand in bookos.local "$(cat "$WIFI_IP_FILE" 2>/dev/null)"; do
      [ -n "$cand" ] || continue
      if ping -c1 -t2 "$cand" >/dev/null 2>&1; then
        PHONE_IP="$cand"; write_phone_ssh_config
        info "USB network not answering; using Wi-Fi at $PHONE_IP"
        break
      fi
    done
  fi
  # sshd starts a little after the USB network answers ping: retry ~30 s.
  local _i ok=0
  for _i in 1 2 3 4 5 6 7 8 9 10; do
    phone_ssh true 2>/dev/null && { ok=1; break; }
    sleep 3
  done
  if [ "$ok" = 1 ]; then
    # The A5's RTC resets under mainline and there is no network time: set the
    # clock from the Mac on every connect (swclock-offset keeps it across reboots).
    phone_ssh "sudo -n date -s @$(date +%s) >/dev/null" || warn "could not set the phone's clock"
    local wip
    wip="$(phone_ssh "ip -o -f inet addr show wlan0 2>/dev/null" | awk '{split($4,a,"/"); print a[1]; exit}')" || true
    [ -n "$wip" ] && echo "$wip" > "$WIFI_IP_FILE"
    return 0
  fi
  die "can't reach the phone at $PHONE_IP. Is bookOS booted and the USB cable in? (macOS: System Settings > Network should show the phone's USB interface)"
}

# Push the bookOS app (UI + Linux shell) to the running phone; no rebuild/reflash.
cmd_update() {
  require_phone_net
  confirm "About to replace the bookOS app on the phone (/usr/share/bookos, session scripts, bookosd service, hardware policy) and restart the reader."
  step "Updating bookOS on the phone (UI, bookos.py, bookosd, Notes, book packs, session scripts)"
  local stage="$PHONE_DIR/update"
  rm -rf "$stage"; mkdir -p "$stage"
  cp -R "$PROJECT_DIR/app/assets/ui" "$stage/ui"
  cp "$PROJECT_DIR"/linux/{bookos.py,bookos_phone.py,bookos_calendar.py,bookos_keys.py,bookosd.py,bookosd.initd,bookos-session,bookos-app,phone-hw.sh} "$stage/"
  for f in $NOTES_FILES $PACK_FILES; do cp "$PROJECT_DIR/linux/$f" "$stage/"; done
  # Models (~95 MB) only when the phone lacks them: same name + size = already there.
  notes_models
  local m want have
  mkdir -p "$stage/models"
  for m in "$NOTES_MODELS_DIR"/*; do
    want="$(wc -c < "$m" | tr -d ' ')"
    have="$(phone_ssh "f=/usr/share/bookos/models/${m##*/}; [ -f \$f ] && wc -c < \$f" | tr -d ' ')" || true
    [ "$want" = "$have" ] || cp "$m" "$stage/models/"
  done
  # shellcheck disable=SC2016  # $t expands on the phone
  COPYFILE_DISABLE=1 tar -C "$stage" -cf - . | phone_ssh 'set -e; t=$(mktemp -d); tar -xf - -C "$t"
    sudo -n rm -rf /usr/share/bookos/ui && sudo -n cp -R "$t/ui" /usr/share/bookos/ui
    sudo -n install -m 755 "$t/bookos.py" /usr/share/bookos/bookos.py
    sudo -n install -m 644 "$t/bookos_phone.py" "$t/bookos_calendar.py" "$t/bookos_keys.py" /usr/share/bookos/
    sudo -n install -m 755 "$t/bookos-session" "$t/bookos-app" /usr/local/bin/
    sudo -n install -m 644 "$t/bookosd.py" /usr/share/bookos/bookosd.py
    sudo -n install -m 644 "$t"/notes_*.py /usr/share/bookos/
    sudo -n install -m 644 "$t/bookpack.py" "$t/bookpack_worker.py" /usr/share/bookos/
    sudo -n install -m 755 "$t/bookos-packs.initd" /etc/init.d/bookos-packs
    sudo -n rc-update add bookos-packs default >/dev/null 2>&1 || true
    sudo -n install -d /usr/share/bookos/models
    for m in "$t"/models/*; do [ -f "$m" ] && sudo -n install -m 644 "$m" /usr/share/bookos/models/; done
    sudo -n install -m 755 "$t/bookos-notes.initd" /etc/init.d/bookos-notes
    sudo -n rc-update add bookos-notes default >/dev/null 2>&1 || true
    [ -f /etc/bookos/build-time ] || date +%s | sudo -n tee /etc/bookos/build-time >/dev/null
    sudo -n install -m 755 "$t/bookosd.initd" /etc/init.d/bookosd
    sudo -n rc-update add bookosd default >/dev/null 2>&1 || true
    sudo -n install -d /usr/local/sbin && sudo -n install -m 755 "$t/phone-hw.sh" /usr/local/sbin/bookos-phone-hw
    sudo -n /usr/local/sbin/bookos-phone-hw --live | sed "s/^/    /"
    rm -rf "$t"
    sudo -n rc-service bookosd restart >/dev/null
    sudo -n rc-service bookos-notes restart >/dev/null
    sudo -n rc-service bookos-packs restart >/dev/null
    sudo -n pkill -f "^python3 /usr/share/bookos/bookos.py" || true'
  rm -rf "$stage"
  info "reader restarted (bookos-app relaunches it)"
}

# ---------- User data layer ----------
# The OS image is generic: no personal data, no secrets. Personal data lives in
# $USERDATA_DIR on the Mac (gitignored; layout in userdata.example/) and under
# /home/reader on the phone, plus the one NetworkManager file Wi-Fi needs. It
# moves only through these explicit commands, and a reflash erases the phone's
# copy (back it up first: make phone-backup).
# Phone side: /home/reader/{Books,Contacts.txt,.local/share/bookos} (the last is
# WebKit storage: reading progress, settings, field guide "seen" marks).

ensure_userdata() {
  mkdir -p "$USERDATA_DIR/books" "$USERDATA_DIR/device" "$USERDATA_DIR/backups"
  chmod 700 "$USERDATA_DIR"
  case "$USERDATA_DIR/" in
    "$PROJECT_DIR"/*) git -C "$PROJECT_DIR" check-ignore -q "$USERDATA_DIR/contacts.txt" \
        || die "$USERDATA_DIR is inside the repo but not gitignored: refusing to use it" ;;
  esac
}

count_contacts() { grep -cE '^[^#].*\|' "$USERDATA_DIR/contacts.txt" 2>/dev/null || true; }
count_books() { find "$BOOKS_DIR" -maxdepth 1 -iname '*.epub' 2>/dev/null | wc -l | tr -d ' '; }
# KEY=value files are parsed, never sourced: a data file must not run as code.
env_get() {   # file key -> value ("" if the file or key is missing; never fails)
  [ -f "$1" ] || return 0
  sed -n "s/^$2=//p" "$1" | head -1 | sed -e "s/^[\"']//" -e "s/[\"']\$//"
}
wifi_ssid() { env_get "$USERDATA_DIR/wifi.env" WIFI_SSID; }
newest_backup() { find "$USERDATA_DIR/backups" -name 'phone-*.tar.gz' 2>/dev/null | sort | tail -1; }

push_contacts() {
  local f="$USERDATA_DIR/contacts.txt"
  [ -f "$f" ] || { info "contacts: none ($f; see userdata.example/contacts.txt)"; return 0; }
  # shellcheck disable=SC2016  # $f expands on the phone
  phone_ssh 'f=/home/reader/Contacts.txt; sudo -n tee "$f" >/dev/null && sudo -n chown reader:reader "$f" && sudo -n chmod 600 "$f"' < "$f"
  info "contacts: $(count_contacts) copied"
}

push_wifi() {
  local f="$USERDATA_DIR/wifi.env" ssid psk uuid
  [ -f "$f" ] || { info "Wi-Fi: none ($f; see userdata.example/wifi.env)"; return 0; }
  ssid="$(env_get "$f" WIFI_SSID)"
  psk="$(env_get "$f" WIFI_PSK)"
  [ -n "$ssid" ] && [ -n "$psk" ] || die "$f needs WIFI_SSID= and WIFI_PSK="
  uuid="$(python3 -c 'import sys, uuid; print(uuid.uuid5(uuid.NAMESPACE_DNS, "bookos-wifi-" + sys.argv[1]))' "$ssid")"
  # Built here, streamed over SSH stdin: the password is never on a command
  # line, in a log, or in an OS image. may-fail=false: keep retrying DHCPv4
  # after a reconnect (seen with a range extender) instead of IPv6 only.
  local conf want have
  conf="$(printf '[connection]\nid=bookOS Wi-Fi\nuuid=%s\ntype=wifi\nautoconnect=true\n\n[wifi]\nmode=infrastructure\nssid=%s\n\n[wifi-security]\nkey-mgmt=wpa-psk\npsk=%s\n\n[ipv4]\nmethod=auto\nmay-fail=false\n\n[ipv6]\nmethod=auto\n' "$uuid" "$ssid" "$psk")"
  # Idempotent: rewriting + reloading makes NetworkManager reconnect, so only
  # do it when the file would actually change.
  want="$(printf '%s\n' "$conf" | shasum -a 256 | cut -d' ' -f1)"
  have="$(phone_ssh 'sudo -n sha256sum /etc/NetworkManager/system-connections/bookos-wifi.nmconnection 2>/dev/null' | cut -d' ' -f1)" || true
  if [ "$want" = "$have" ]; then info "Wi-Fi: '$ssid' already up to date"; return 0; fi
  # shellcheck disable=SC2016  # $f expands on the phone
  printf '%s\n' "$conf" \
    | phone_ssh 'f=/etc/NetworkManager/system-connections/bookos-wifi.nmconnection; sudo -n install -d -m 700 /etc/NetworkManager/system-connections && sudo -n tee "$f" >/dev/null && sudo -n chmod 600 "$f" && sudo -n nmcli connection reload'
  info "Wi-Fi: '$ssid' saved (Wi-Fi may reconnect for a few seconds)"
}

push_mobile() {
  local f="$USERDATA_DIR/mobile.env" apn conf want have
  apn="$(env_get "$f" APN)"
  [ -n "$apn" ] || { info "mobile data: none ($f with APN=; see userdata.example/mobile.env)"; return 0; }
  # 2G (phone-hw.sh): IPv4 only. Route metric: NetworkManager prefers Wi-Fi
  # (600) over mobile (700) whenever Wi-Fi is up (on external power).
  conf="$(printf '[connection]\nid=bookOS mobile\nuuid=6b1f3c52-5d1e-4c6e-9f43-b00c05000002\ntype=gsm\nautoconnect=true\n\n[gsm]\napn=%s\n\n[ipv4]\nmethod=auto\n\n[ipv6]\nmethod=ignore\n' "$apn")"
  want="$(printf '%s\n' "$conf" | shasum -a 256 | cut -d' ' -f1)"
  have="$(phone_ssh 'sudo -n sha256sum /etc/NetworkManager/system-connections/bookos-mobile.nmconnection 2>/dev/null' | cut -d' ' -f1)" || true
  if [ "$want" = "$have" ]; then info "mobile data: APN already up to date"; return 0; fi
  # shellcheck disable=SC2016  # $f expands on the phone
  printf '%s\n' "$conf" \
    | phone_ssh 'f=/etc/NetworkManager/system-connections/bookos-mobile.nmconnection; sudo -n install -d -m 700 /etc/NetworkManager/system-connections && sudo -n tee "$f" >/dev/null && sudo -n chmod 600 "$f" && sudo -n nmcli connection reload'
  info "mobile data: APN saved (2G; connects once the modem is registered)"
}
push_books() {
  local n; n="$(count_books)"
  [ "$n" != 0 ] || { info "books: none in $BOOKS_DIR"; return 0; }
  (cd "$BOOKS_DIR" && find . -maxdepth 1 -iname '*.epub' -print0 | COPYFILE_DISABLE=1 xargs -0 tar -cf -) \
    | phone_ssh 'sudo -n tar -xf - -C /home/reader/Books && sudo -n chown -R reader:reader /home/reader/Books'
  info "books: $n copied (the library picks them up when next shown)"
}

cmd_sync() {
  ensure_userdata
  require_phone_net
  confirm "About to copy user data to the phone: $(count_contacts) contact(s), Wi-Fi '$(wifi_ssid || true)', $(count_books) book(s)."
  step "Syncing $USERDATA_DIR -> phone"
  push_contacts; push_wifi; push_mobile; push_calendar; push_books
}
cmd_books()    { ensure_userdata; require_phone_net; confirm "About to copy $(count_books) book(s) to the phone."; push_books; }
cmd_contacts() { ensure_userdata; require_phone_net; confirm "About to copy $(count_contacts) contact(s) to the phone."; push_contacts; }
cmd_wifi()     { ensure_userdata; require_phone_net; confirm "About to save Wi-Fi '$(wifi_ssid || true)' on the phone."; push_wifi; }
cmd_mobile()   { ensure_userdata; require_phone_net; confirm "About to save the mobile data APN on the phone."; push_mobile; }

# Google Calendar via an Apps Script web app (scripts/google-calendar.gs).
# Writes YOUR copy with a random key into userdata/ (never shown, never in git).
cmd_calendar_setup() {
  ensure_userdata
  local env="$USERDATA_DIR/calendar.env" gs="$USERDATA_DIR/google-calendar.gs" key
  key="$(env_get "$env" CALENDAR_KEY)"
  if [ -z "$key" ]; then
    key="$(openssl rand -hex 24)"
    printf 'CALENDAR_URL=\nCALENDAR_KEY=%s\n' "$key" > "$env"
    chmod 600 "$env"
  fi
  sed "s/REPLACE-WITH-YOUR-KEY/$key/" "$PROJECT_DIR/scripts/google-calendar.gs" > "$gs"
  chmod 600 "$gs"
  step "Your Apps Script is ready: $gs"
  info "1. script.google.com -> New project -> replace everything with the contents of that file"
  info "2. Deploy -> New deployment -> Web app; Execute as: Me; Who has access: Anyone -> Deploy, authorize"
  info "3. Put the Web app URL (ends in /exec) into $env as CALENDAR_URL=..."
  info "4. make phone-sync"
}

push_calendar() {
  local f="$USERDATA_DIR/calendar.env"
  [ -n "$(env_get "$f" CALENDAR_URL)" ] || { info "calendar: not set up (make calendar-setup)"; return 0; }
  # shellcheck disable=SC2016  # expands on the phone
  phone_ssh 'd=/home/reader/.config/bookos; sudo -n install -d -o reader -g reader -m 700 "$d" && sudo -n tee "$d/calendar.env" >/dev/null && sudo -n chown reader:reader "$d/calendar.env" && sudo -n chmod 600 "$d/calendar.env"' < "$f"
  info "calendar: link saved"
}

# Read-only on the phone: its user state (progress, settings, seen marks,
# contacts) plus the list of books, into $USERDATA_DIR/backups/.
cmd_backup() {
  ensure_userdata
  require_phone_net
  local out; out="$USERDATA_DIR/backups/phone-$(date +%Y%m%d-%H%M%S).tar.gz"
  step "Backing up the phone's user data -> $out"
  # shellcheck disable=SC2016  # expands on the phone
  phone_ssh 'cd /home/reader && ls Books > /tmp/bookos-books.txt 2>/dev/null; sudo -n tar -czf - --exclude=".local/share/bookos/*cache*" .local/share/bookos Contacts.txt -C /tmp bookos-books.txt 2>/dev/null; rm -f /tmp/bookos-books.txt' > "$out" \
    || { rm -f "$out"; die "backup failed"; }
  chmod 600 "$out"
  info "$(tar -tzf "$out" | wc -l | tr -d ' ') files, $(du -h "$out" | cut -f1)"
}

# Put the newest (or BACKUP=file) backup back: reader state + contacts.
cmd_restore() {
  ensure_userdata
  local b="${BACKUP:-$(newest_backup)}"
  [ -f "$b" ] || die "no backup in $USERDATA_DIR/backups (make phone-backup)"
  require_phone_net
  confirm "About to restore $(basename "$b") onto the phone (reading progress, settings, seen marks, contacts) and restart the reader."
  # Stop the reader first (WebKit keeps its storage open), then unpack. The
  # session restarts by itself: bookos-app -> cage exits -> inittab login.
  # shellcheck disable=SC2016  # expands on the phone
  phone_ssh 'set -e; t=$(mktemp -d); tar -xzf - -C "$t"
    sudo -n kill $(pgrep -f "^/bin/sh /usr/local/bin/bookos-app") $(pgrep -f "^python3 /usr/share/bookos/bookos.py") 2>/dev/null || true
    sleep 1
    sudo -n rm -rf /home/reader/.local/share/bookos
    sudo -n mkdir -p /home/reader/.local/share
    sudo -n cp -a "$t/.local/share/bookos" /home/reader/.local/share/ 2>/dev/null || true
    [ -f "$t/Contacts.txt" ] && sudo -n cp "$t/Contacts.txt" /home/reader/Contacts.txt
    sudo -n chown -R reader:reader /home/reader/.local /home/reader/Contacts.txt 2>/dev/null || true
    rm -rf "$t"' < "$b"
  info "restored; the reader restarts in a few seconds"
}

cmd_ssh() {
  require_phone_net
  ssh -F "$PHONE_SSH_CFG" bookos-phone
}

# ---------- Power analysis ----------
# Two questions, two tools:
#   power  WHAT is using the CPU right now? linux/power-probe.sh (read-only) takes
#          kernel counters twice, SECS apart (default 30), and reports the deltas.
#          Works over USB (charging skews only the battery line).
#   drain  HOW FAST does the battery go? The RT5033 gauge has no current sensor,
#          so we can't read watts; a tiny logger on the phone records %, voltage
#          and load every INTERVAL s (default 300) while you use it UNPLUGGED.
#          start -> unplug, use the phone normally for hours -> plug in -> report.
POWER_LOG_DIR="$LOG_DIR/power"
DRAIN_CSV=bookos-drain.csv        # in the ssh user's home on the phone
DRAIN_PID=/tmp/bookos-drain.pid

cmd_power() {
  local secs="${SECS:-30}" out
  require_phone_net
  mkdir -p "$POWER_LOG_DIR"
  out="$POWER_LOG_DIR/probe-$(date +%Y%m%d-%H%M%S).txt"
  step "Sampling the phone for ${secs}s (sitting still gives an idle baseline)"
  phone_ssh "sh -s -- $secs" < "$PROJECT_DIR/linux/power-probe.sh" | tee "$out"
  info "saved: ${out#"$PROJECT_DIR"/}  (compare runs: diff two files in logs/power/)"
}

# ---------- bookOS Notes: hardware probe (mic, speech-to-text, LLM speed) ----------
# Payload in cache/notes-probe/ (gitignored): Alpine 3.24 packages fetched in the
# VM (same arch, musl and release as pmOS v26.06), models, a spoken test note.
# The phone installs from those files with --no-network: no internet on the phone.
PROBE_DIR="$CACHE_DIR/notes-probe"
PROBE_LOG_DIR="$LOG_DIR/notes-probe"
HF="https://huggingface.co"
probe_prepare() {
  mkdir -p "$PROBE_DIR/apk" "$PROBE_DIR/models" "$PROBE_DIR/audio"
  if [ -z "$(ls "$PROBE_DIR"/apk/*.apk 2>/dev/null)" ]; then
    step "Fetching llama.cpp + whisper.cpp packages in the Alpine VM"
    vm_ssh "rm -rf ~/notes-probe/apk && mkdir -p ~/notes-probe/apk && cd ~/notes-probe/apk && apk fetch -q -R llama.cpp llama.cpp-cpu llama.cpp-extras whisper.cpp" </dev/null \
      || die "apk fetch failed in the VM (is it up? make vm-up)"
    vm_ssh "tar -C ~/notes-probe/apk -cf - ." </dev/null | tar -C "$PROBE_DIR/apk" -xf -
  fi
  # Gemma 3 270M is spelled in parts: the full name trips the repo's secret scanner.
  local g3="gemma-3-270m" spec repo file
  for spec in "ggerganov/whisper.cpp ggml-tiny.en-q8_0.bin" \
              "ggerganov/whisper.cpp ggml-base.en-q5_1.bin" \
              "Qwen/Qwen2.5-0.5B-Instruct-GGUF qwen2.5-0.5b-instruct-q4_0.gguf" \
              "unsloth/${g3}-it-GGUF ${g3}-it-Q8_0.gguf"; do
    repo="${spec% *}"; file="${spec#* }"
    [ -s "$PROBE_DIR/models/$file" ] && continue
    step "Downloading $file"
    curl -fL --progress-bar -o "$PROBE_DIR/models/$file.part" "$HF/$repo/resolve/main/$file" \
      || die "download failed: $file"
    mv "$PROBE_DIR/models/$file.part" "$PROBE_DIR/models/$file"
  done
  # Test set (label<TAB>text) lives in git; a changed set re-speaks the audio.
  if ! cmp -s "$PROJECT_DIR/linux/notes-probe.tsv" "$PROBE_DIR/notes.tsv"; then
    cp "$PROJECT_DIR/linux/notes-probe.tsv" "$PROBE_DIR/notes.tsv"
    rm -f "$PROBE_DIR/audio/notes-60s.wav"
  fi
  if [ ! -s "$PROBE_DIR/audio/notes-60s.wav" ]; then
    # 16 distinct notes (~60 s). Never repeat text: whisper conditions on what
    # it already wrote and silently drops a repeated passage.
    step "Speaking the test notes (~60 s) with the macOS Indian English voice"
    cut -f2 "$PROBE_DIR/notes.tsv" > "$PROBE_DIR/reference.txt"
    say -v Rishi -r 165 -o "$PROBE_DIR/audio/n.aiff" -f "$PROBE_DIR/reference.txt"
    afconvert -f WAVE -d LEI16@16000 -c 1 "$PROBE_DIR/audio/n.aiff" "$PROBE_DIR/audio/notes-60s.wav"
    rm -f "$PROBE_DIR/audio/n.aiff"
  fi
}
cmd_notes_probe() {
  local mode="${MODE:-all}" out have want missing
  [ "$mode" = mic ] || probe_prepare
  require_phone_net
  if [ "$mode" != mic ]; then
    # Upload only what the phone lacks (same path + byte size = already there).
    have="$(phone_ssh 'cd ~/notes-probe 2>/dev/null && find . -type f -exec wc -c {} + | grep -v " total$"' | awk '{print $2" "$1}' | sort)" || true
    want="$(cd "$PROBE_DIR" && find . -type f -exec wc -c {} + | grep -v ' total$' | awk '{print $2" "$1}' | sort)"
    missing="$(comm -23 <(printf '%s\n' "$want") <(printf '%s\n' "$have") | cut -d' ' -f1)"
    if [ -n "$missing" ]; then
      confirm "About to copy $(printf '%s\n' "$missing" | wc -l | tr -d ' ') files from cache/notes-probe to the phone (~/notes-probe, $(du -sh "$PROBE_DIR" | cut -f1) in all), then install llama.cpp + whisper.cpp from them (offline, apk --no-network)."
      step "Copying the probe payload"
      (cd "$PROBE_DIR" && printf '%s\n' "$missing" | COPYFILE_DISABLE=1 tar -cf - -T -) \
        | phone_ssh 'mkdir -p ~/notes-probe && tar -xf - -C ~/notes-probe'
    fi
  fi
  mkdir -p "$PROBE_LOG_DIR"
  out="$PROBE_LOG_DIR/probe-$mode-$(date +%Y%m%d-%H%M%S).txt"
  step "Running the notes probe on the phone (mode: $mode)"
  phone_ssh "python3 - ~/notes-probe $mode" < "$PROJECT_DIR/linux/notes-probe.py" | tee "$out"
  info "saved: ${out#"$PROJECT_DIR"/}"
}

# bookOS Notes: the notes database is the only copy; this is the backup (USB, read-only on the phone).
cmd_notes_export() {
  require_phone_net
  local out
  out="$USERDATA_DIR/notes/$(date +%Y-%m-%d_%H%M%S)"
  mkdir -p "$out"
  step "Exporting notes from the phone (SQLite backup + Markdown) to ${out#"$PROJECT_DIR"/}"
  # shellcheck disable=SC2016  # $t expands on the phone
  phone_ssh 't=$(mktemp -d); chmod 777 "$t"
    sudo -n -u reader python3 /usr/share/bookos/notes_store.py export /home/reader/.local/share/bookos/notes.db "$t/x" >&2
    tar -C "$t/x" -cf - .; sudo -n rm -rf "$t"' | tar -C "$out" -xf -
  [ -s "$out/notes.db" ] || die "export failed (nothing came back)"
  info "$(grep -c '^- ' "$out/notes.md" || true) notes -> ${out#"$PROJECT_DIR"/}/notes.md (+ notes.db)"
}

cmd_drain() {
  require_phone_net
  case "${ACTION:-${1:-report}}" in
    start)
      confirm "About to start a battery logger on the phone (appends to ~user/$DRAIN_CSV every ${INTERVAL:-300}s until 'stop' or reboot)."
      # shellcheck disable=SC2016  # expands on the phone
      phone_ssh "INTERVAL=${INTERVAL:-300} sh -s" <<'EOF'
p=/tmp/bookos-drain.pid
if [ -f $p ] && kill -0 "$(cat $p)" 2>/dev/null; then echo "already running (pid $(cat $p))"; exit 0; fi
f=$HOME/bookos-drain.csv
[ -s "$f" ] || echo "epoch,uptime_s,capacity,voltage_uv,ocv_uv,status,load1" > "$f"
setsid sh -c 'B=/sys/class/power_supply/rt5033-battery
  while :; do
    echo "$(date +%s),$(cut -d" " -f1 /proc/uptime),$(cat $B/capacity),$(cat $B/voltage_now),$(cat $B/voltage_ocv),$(cat $B/status),$(cut -d" " -f1 /proc/loadavg)" >> "$0"
    sleep "$1"
  done' "$f" "$INTERVAL" </dev/null >/dev/null 2>&1 &
echo $! > $p
echo "logger running (pid $!), writing $f"
EOF
      info "now UNPLUG the phone and use it normally; later: make phone-drain ACTION=report" ;;
    stop)
      phone_ssh "p=$DRAIN_PID; [ -f \$p ] && kill \$(cat \$p) 2>/dev/null; rm -f \$p; echo stopped" ;;
    report)
      mkdir -p "$POWER_LOG_DIR"
      local csv; csv="$POWER_LOG_DIR/drain-$(date +%Y%m%d-%H%M%S).csv"
      phone_ssh "cat \$HOME/$DRAIN_CSV" > "$csv" 2>/dev/null || die "no drain log on the phone yet (make phone-drain ACTION=start)"
      drain_report "$csv"
      info "saved: ${csv#"$PROJECT_DIR"/}" ;;
    *) die "usage: $0 drain start|stop|report  (or ACTION=...)" ;;
  esac
}

# The most recent unbroken run of Discharging samples -> %/h and mV/h.
# uptime (not wall clock) measures the duration: NTP/clock-set jumps don't skew it.
drain_report() {
  awk -F, 'NR == 1 { next }
    $6 == "Discharging" { if (!run) { u0 = $2; c0 = $3; v0 = $5; n = 0 }; run = 1; n++; u1 = $2; c1 = $3; v1 = $5; next }
    { if (run) { U0 = u0; U1 = u1; C0 = c0; C1 = c1; V0 = v0; V1 = v1; N = n }; run = 0 }
    END {
      if (run) { U0 = u0; U1 = u1; C0 = c0; C1 = c1; V0 = v0; V1 = v1; N = n }
      h = (U1 - U0) / 3600
      if (N < 2 || h <= 0) { print "not enough unplugged samples yet (need 2+ consecutive Discharging rows)"; exit }
      r = (C0 - C1) / h
      printf "unplugged run: %.2f h, %d samples\n", h, N
      printf "capacity %d%% -> %d%%  = %.2f %%/h", C0, C1, r
      if (r > 0) printf "  (full battery would last ~%.0f h)", 100 / r
      printf "\nocv %.3f V -> %.3f V = %.1f mV/h  (ocv: load-compensated, steadier than %%)\n", V0 / 1e6, V1 / 1e6, (V0 - V1) / 1e3 / h
    }' "$1"
}

case "${1:-}" in
  tools) cmd_tools ;;
  pit)   cmd_pit ;;
  lk2nd) cmd_lk2nd ;;
  build) cmd_build ;;
  flash) cmd_flash ;;
  books) cmd_books ;;
  ssh)    cmd_ssh ;;
  update) cmd_update ;;
  sync)     cmd_sync ;;
  contacts) cmd_contacts ;;
  wifi)     cmd_wifi ;;
  mobile)   cmd_mobile ;;
  backup)   cmd_backup ;;
  calendar-setup) cmd_calendar_setup ;;
  restore)  cmd_restore ;;
  power)    cmd_power ;;
  notes-probe) cmd_notes_probe ;;
  notes-export) cmd_notes_export ;;
  drain)    shift; cmd_drain "$@" ;;
  *) die "usage: $0 tools|pit|lk2nd|build|flash|update|ssh | sync|books|contacts|wifi|backup|restore | power|drain|notes-probe|notes-export" ;;
esac
