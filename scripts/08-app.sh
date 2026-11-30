#!/usr/bin/env bash
# bookOS, the ebook reader app: build an APK by hand (no Gradle), install it,
# push books, and optionally make it the device's launcher.
#
#   scripts/08-app.sh build     compile + package + sign  -> cache/app/bookos.apk
#   scripts/08-app.sh install   build, then adb install + launch
#   scripts/08-app.sh books     push userdata/books/*.epub to the app's Books folder
#   scripts/08-app.sh kiosk     make bookOS the HOME app (OFF=1 restores the old one)
#
# What Gradle normally hides, step by step:
#   aapt2 compile   res/*.xml          -> compiled resources (.flat)
#   aapt2 link      manifest + res + assets -> a resources-only APK (zip)
#   javac           src/*.java against android.jar -> .class (JVM bytecode)
#   d8              .class -> classes.dex (Dalvik bytecode, what ART runs)
#   zip + zipalign  add classes.dex, align entries to 4 bytes (mmap-friendly)
#   apksigner       sign with a local debug key (Android refuses unsigned APKs)
# shellcheck source=lib.sh
source "$(dirname "$0")/lib.sh"

APP_DIR="$PROJECT_DIR/app"
OUT="$CACHE_DIR/app"
PKG="dev.bookos.reader"
ACTIVITY="$PKG/.MainActivity"
BOOKS_SRC="$BOOKS_DIR"
APP_API="${APP_API:-35}"

android_jar() { echo "$ANDROID_HOME/platforms/android-$APP_API/android.jar"; }
build_tools() {
  # newest installed build-tools
  local d
  d="$(find "$ANDROID_HOME/build-tools" -mindepth 1 -maxdepth 1 -type d 2>/dev/null | sort -V | tail -1)"
  [ -n "$d" ] && echo "$d"
}

ensure_build_sdk() {
  if [ -f "$(android_jar)" ] && [ -n "$(build_tools)" ]; then return 0; fi
  step "Installing build SDK pieces: platforms;android-$APP_API + build-tools (~150 MB)"
  local sdkm
  sdkm="$(sdkmanager_bin)" || die "sdkmanager not found. Run: make setup"
  "$sdkm" --sdk_root="$ANDROID_HOME" "platforms;android-$APP_API" "build-tools;36.1.0"
  [ -f "$(android_jar)" ] || die "android.jar still missing"
}

build() {
  ensure_build_sdk
  local BT JAR
  BT="$(build_tools)"; JAR="$(android_jar)"
  command -v javac >/dev/null || [ -x "${JAVA_HOME:-}/bin/javac" ] || die "javac not found. Run: make setup"
  local JAVAC="${JAVA_HOME:+$JAVA_HOME/bin/}javac" KEYTOOL="${JAVA_HOME:+$JAVA_HOME/bin/}keytool"

  step "Building bookOS with $(basename "$BT") against android-$APP_API"
  rm -rf "$OUT/build"; mkdir -p "$OUT/build/classes" "$OUT/build/dex"

  info "aapt2 compile + link (manifest, resources, assets/ui)"
  "$BT/aapt2" compile --dir "$APP_DIR/res" -o "$OUT/build/res.zip"
  "$BT/aapt2" link -o "$OUT/build/base.apk" -I "$JAR" \
    --manifest "$APP_DIR/AndroidManifest.xml" -A "$APP_DIR/assets" "$OUT/build/res.zip"

  info "javac -> d8 (JVM bytecode -> Dalvik dex)"
  # shellcheck disable=SC2046  # file list
  "$JAVAC" --release 17 -encoding UTF-8 -Xlint:-options -classpath "$JAR" \
    -d "$OUT/build/classes" $(find "$APP_DIR/src" -name '*.java')
  # shellcheck disable=SC2046
  "$BT/d8" --release --min-api 26 --lib "$JAR" --output "$OUT/build/dex" \
    $(find "$OUT/build/classes" -name '*.class')

  info "package + zipalign + sign"
  cp "$OUT/build/base.apk" "$OUT/build/unaligned.apk"
  (cd "$OUT/build/dex" && zip -q -X "$OUT/build/unaligned.apk" classes.dex)
  "$BT/zipalign" -f -p 4 "$OUT/build/unaligned.apk" "$OUT/build/aligned.apk"

  local KS="$OUT/debug.keystore"
  if [ ! -f "$KS" ]; then
    "$KEYTOOL" -genkeypair -keystore "$KS" -alias bookos -storepass android -keypass android \
      -keyalg RSA -keysize 2048 -validity 10000 -dname "CN=bookOS Debug" >/dev/null 2>&1 \
      || die "keytool failed"
  fi
  "$BT/apksigner" sign --ks "$KS" --ks-pass pass:android --key-pass pass:android \
    --out "$OUT/bookos.apk" "$OUT/build/aligned.apk"
  "$BT/apksigner" verify "$OUT/bookos.apk" || die "APK signature didn't verify"
  info "-> $OUT/bookos.apk ($(du -h "$OUT/bookos.apk" | awk '{print $1}'))"
}

books_dir_on_device() { echo "/sdcard/Android/data/$PKG/files/Books"; }

push_books() {
  select_emulator
  local dest n=0 f
  dest="$(books_dir_on_device)"
  # getExternalFilesDir() creates the folder on first launch; start the app once.
  "$ADB" shell am start -W -n "$ACTIVITY" >/dev/null 2>&1 || true
  dsh "mkdir -p $dest"
  step "Pushing books to $dest"
  for f in "$BOOKS_SRC"/*.epub; do
    [ -e "$f" ] || continue
    "$ADB" push "$f" "$dest/" >/dev/null && info "$(basename "$f")" && n=$((n + 1))
  done
  [ "$n" -gt 0 ] || warn "no .epub files in $BOOKS_SRC"
  # Files pushed as root can end up owned by root; hand them to the app's uid.
  if [ "$(dsh id -u)" = "0" ]; then
    dsh "u=\$(stat -c %u:%g $dest/..) && chown -R \$u $dest" || true
  fi
  # Re-render the library if the app is open.
  "$ADB" shell am start -n "$ACTIVITY" >/dev/null 2>&1 || true
}

install() {
  build
  select_emulator
  step "Installing on $ANDROID_SERIAL"
  "$ADB" install -r "$OUT/bookos.apk" | tail -1
  "$ADB" shell am start -n "$ACTIVITY" >/dev/null
  info "launched $ACTIVITY"
}

kiosk() {
  select_emulator
  local saved="$CACHE_DIR/app/previous-home"
  mkdir -p "$CACHE_DIR/app"
  if [ "${OFF:-0}" = "1" ]; then
    [ -s "$saved" ] || die "No saved launcher to restore"
    step "Restoring launcher $(cat "$saved")"
    dsh "cmd package set-home-activity $(cat "$saved")" | tail -1
  else
    local cur
    cur="$(dsh 'cmd package resolve-activity --brief -a android.intent.action.MAIN -c android.intent.category.HOME' | tail -1)"
    case "$cur" in "$PKG"/*) ;; */*) echo "$cur" > "$saved" ;; esac
    step "Making bookOS the HOME app (was: ${cur:-unknown})"
    dsh "cmd package set-home-activity $ACTIVITY" | tail -1
  fi
  "$ADB" shell input keyevent KEYCODE_HOME
}

case "${1:-install}" in
  build) build ;;
  install) install ;;
  books) push_books ;;
  kiosk) kiosk ;;
  *) die "usage: $0 {build|install|books|kiosk}" ;;
esac
