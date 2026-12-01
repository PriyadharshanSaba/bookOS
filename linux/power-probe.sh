#!/bin/sh
# bookOS power probe: where does the time (and so the battery) go?
# Streamed to the phone by `scripts/phone.sh power` (ssh ... sh -s -- SECS);
# never installed. POSIX sh + busybox awk; read-only: it only reads /proc and /sys.
#
# Method: snapshot the kernel's cumulative counters, sleep SECS, snapshot again,
# report the DIFFERENCE. Cumulative counters (ps TIME, /proc/interrupts) mix in
# everything since boot; a delta shows what the system is doing right now.
SECS="${1:-30}"
T="$(mktemp -d)"
trap 'rm -rf "$T"' EXIT INT TERM
CPUS=/sys/devices/system/cpu
BAT=/sys/class/power_supply/rt5033-battery
CHG=/sys/class/power_supply/rt5033-charger

snap() {  # $1 = output dir
  mkdir -p "$1"
  cut -d' ' -f1 /proc/uptime > "$1/uptime"
  cat /proc/stat > "$1/stat"
  cat /proc/interrupts > "$1/irq"
  # One line per process: "pid (comm) state ppid ... utime stime ..."
  cat /proc/[0-9]*/stat > "$1/pids" 2>/dev/null
  cat "$CPUS"/cpufreq/policy0/stats/time_in_state > "$1/freq" 2>/dev/null
  for c in "$CPUS"/cpu[0-9]*; do
    for s in "$c"/cpuidle/state*; do
      [ -d "$s" ] && echo "${c##*/} $(cat "$s/name") $(cat "$s/time")"
    done
  done > "$1/idle"
  # GPU runtime PM (ms): when idle the driver powers the GPU down entirely, so
  # its devfreq "cur_freq" is only the clock it would use when it next runs.
  for d in /sys/class/devfreq/*; do
    [ -r "$d/device/power/runtime_active_time" ] && \
      echo "${d##*/} $(cat "$d/device/power/runtime_active_time") $(cat "$d/device/power/runtime_suspended_time")"
  done > "$1/gpu"
}

pct() { awk -v a="$1" -v b="$2" 'BEGIN { printf "%.1f", (b > 0 ? 100 * a / b : 0) }'; }

snap "$T/a"
sleep "$SECS"
snap "$T/b"
WALL="$(awk '{ print $1 }' "$T/b/uptime")"
DT="$(awk -v a="$(cat "$T/a/uptime")" -v b="$WALL" 'BEGIN { printf "%.2f", b - a }')"
HZ=100   # USER_HZ: /proc/*/stat and /proc/stat count in 1/100 s on Linux

echo "== bookOS power probe: $(date '+%Y-%m-%d %H:%M:%S')  window ${DT}s  uptime $(awk -v u="$WALL" 'BEGIN{printf "%.1f h", u/3600}')"
echo "kernel $(uname -r)  suspend: $([ -n "$(cat /sys/power/state 2>/dev/null)" ] && cat /sys/power/state || echo 'not supported (CONFIG_SUSPEND unset)')"

echo
echo "== power"
st="$(cat "$BAT/status" 2>/dev/null)"
echo "battery ${st:-?}  $(cat "$BAT/capacity" 2>/dev/null)%  voltage $(awk '{printf "%.3f V", $1/1e6}' "$BAT/voltage_now" 2>/dev/null)  ocv $(awk '{printf "%.3f V", $1/1e6}' "$BAT/voltage_ocv" 2>/dev/null)"
if [ "$(cat "$CHG/online" 2>/dev/null)" = 1 ]; then
  echo "NOTE: on external power ($(cat "$CHG/type" 2>/dev/null)): battery numbers are skewed; CPU numbers are fine."
  echo "      For drain, use: make phone-drain (start), unplug, use the phone, then ACTION=report."
fi

echo
echo "== CPU (4 cores; 100% = all cores busy)"
awk -v hz="$HZ" -v dt="$DT" '
  FNR == 1 { f++ }
  $1 == "cpu"       { t = 0; for (i = 2; i <= 9; i++) t += $i; tot[f] = t; idle[f] = $5 + $6 }
  $1 == "ctxt"      { ctxt[f] = $2 }
  $1 == "processes" { fork[f] = $2 }
  $1 == "intr"      { intr[f] = $2 }
  END {
    dtot = tot[2] - tot[1]; didle = idle[2] - idle[1]
    printf "busy %.1f%%   forks %.1f/s   context switches %.0f/s   interrupts %.0f/s\n",
      (dtot ? 100 * (dtot - didle) / dtot : 0), (fork[2] - fork[1]) / dt,
      (ctxt[2] - ctxt[1]) / dt, (intr[2] - intr[1]) / dt
  }' "$T/a/stat" "$T/b/stat"
echo "(idle target: busy < 2%, forks ~0/s, interrupts < 200/s)"

echo
echo "== top processes in the window (% of ONE core; utime+stime delta)"
# comm may contain spaces/parens: split at the LAST ") " and count fields from there.
awk -v hz="$HZ" -v dt="$DT" '
  function parse(line,   i, rest, a) {
    i = match(line, /\) [A-Z] /); if (!i) return 0
    P = substr(line, 1, index(line, " ") - 1)
    C = substr(line, index(line, "(") + 1, i - index(line, "(") - 1)
    rest = substr(line, i + 2); split(rest, a, " ")
    J = a[12] + a[13]; return 1    # rest: state=1 ... utime=12 stime=13
  }
  FNR == NR { if (parse($0)) t0[P] = J; next }
  { if (!parse($0)) next
    d = (P in t0) ? J - t0[P] : J; if (d <= 0) next
    printf "%6.2f%%  %6s  %s%s\n", 100 * d / hz / dt, P, C, (P in t0 ? "" : "  (new)") }
' "$T/a/pids" "$T/b/pids" | sort -rn | head -15
echo "(processes that started AND exited inside the window are not listed: see forks/s)"

echo
echo "== CPU frequency residency in the window (policy0: all 4 cores share one clock)"
awk 'FNR == NR { a[$1] = $2; next } { d = $2 - a[$1]; s += d; r[$1] = d; o[++n] = $1 }
     END { for (i = 1; i <= n; i++) printf "%5d MHz  %5.1f%%\n", o[i] / 1000, (s ? 100 * r[o[i]] / s : 0) }' \
  "$T/a/freq" "$T/b/freq"

echo
echo "== idle depth per core (% of the window; deeper = better)"
awk -v dt="$DT" 'FNR == NR { a[$1 " " $2] = $3; next }
  { d = ($3 - a[$1 " " $2]) / 1e6; line[$1] = line[$1] sprintf("  %s %5.1f%%", $2, 100 * d / dt); tot[$1] += d }
  END { for (c in line) { a = 100 - 100 * tot[c] / dt; printf "%s%s  | awake %5.1f%%\n", c, line[c], (a < 0 ? 0 : a) } }' \
  "$T/a/idle" "$T/b/idle" | sort

echo
echo "== top interrupt sources in the window (per second; each one wakes a core)"
awk -v dt="$DT" '
  NR == FNR { if (FNR > 1) { s = 0; for (i = 2; i <= 5; i++) s += $i; a[$1] = s }; next }
  FNR > 1 { s = 0; for (i = 2; i <= 5; i++) s += $i; d = s - a[$1]; if (d <= 0) next
            name = ""; for (i = 6; i <= NF; i++) name = name " " $i
            printf "%8.1f/s  %-6s%s\n", d / dt, $1, name }' "$T/a/irq" "$T/b/irq" | sort -rn | head -10

echo
echo "== devices"
awk 'FNR == NR { a[$1] = $2; s[$1] = $3; next }
  { da = $2 - a[$1]; ds = $3 - s[$1]; t = da + ds
    printf "gpu %s: powered %.1f%% of the window (%d ms on, %d ms off)\n", $1, (t ? 100 * da / t : 0), da, ds }' \
  "$T/a/gpu" "$T/b/gpu"
for d in /sys/class/devfreq/*; do
  [ -d "$d" ] && echo "gpu ${d##*/}: $(cat "$d/governor"), clock when running $(awk '{printf "%d MHz", $1/1e6}' "$d/cur_freq")"
done
for c in /sys/class/drm/card*-*; do
  [ -f "$c/dpms" ] && echo "display ${c##*/}: $(cat "$c/status"), dpms $(cat "$c/dpms")"
done
echo "wlan0: $(cat /sys/class/net/wlan0/operstate 2>/dev/null || echo absent)"
for r in /sys/class/rfkill/rfkill*; do
  [ -d "$r" ] && echo "rfkill $(cat "$r/type") $(cat "$r/name"): soft=$(cat "$r/soft") hard=$(cat "$r/hard")"
done
if command -v mmcli >/dev/null 2>&1; then
  mmcli -m any -K 2>/dev/null | awk -F': ' '/modem.generic.state |modem.generic.power-state|signal-quality.value|access-technologies.value\[1\]/ {
    sub(/^modem\.generic\./, "", $1); gsub(/ +$/, "", $1); printf "modem %s=%s  ", $1, $2 } END { print "" }'
fi

echo
echo "== everything running (user-space processes by memory; CPU = seconds since each started)"
# cat, not awk on the files: busybox awk aborts when a /proc entry vanishes mid-read.
cat /proc/[0-9]*/status 2>/dev/null | awk -v hz="$HZ" '
  FILENAME ~ /pids$/ { i = match($0, /\) [A-Z] /); if (!i) next
    split(substr($0, i + 2), a, " "); cpu[substr($0, 1, index($0, " ") - 1)] = (a[12] + a[13]) / hz; next }
  /^Name:/ { n = $2 } /^Pid:/ { p = $2 }
  /^VmRSS:/ { printf "%7.1f MB  %8.0f s cpu  %6s  %s\n", $2 / 1024, cpu[p], p, n }
' "$T/b/pids" - | sort -rn | head -25
set -- /proc/[0-9]*
echo "total tasks (incl. kernel threads): $#"
