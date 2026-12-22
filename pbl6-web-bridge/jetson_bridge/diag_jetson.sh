#!/usr/bin/env bash
# Read-only network/ROS/host diagnosis on the Jetson. Changes nothing (no driver, firewall or
# Wi-Fi settings). Run: bash jetson_bridge/diag_jetson.sh [BACKEND_HOST_IP] [SECONDS]
# Writes diag_reports/jetson_<time>.txt next to the bridge package and prints a verdict.
set -uo pipefail
BRIDGE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_ROOT="$(dirname -- "$BRIDGE_DIR")"
BACKEND_HOST="${1:-}"
WINDOW="${2:-10}"
OUT_DIR="$DEPLOY_ROOT/diag_reports"; mkdir -p "$OUT_DIR"
REPORT="$OUT_DIR/jetson_$(date +%Y%m%d_%H%M%S).txt"
VERDICT=()
say() { printf '%s\n' "$*" | tee -a "$REPORT"; }
section() { say ""; say "=== $* ==="; }
have() { command -v "$1" >/dev/null 2>&1; }
env_value() {  # read KEY from jetson_bridge/.env as data (never sourced, never printed for secrets)
  local file
  for file in "$BRIDGE_DIR/.env" "$BRIDGE_DIR/.env "; do
    [[ -f "$file" ]] && { grep -E "^$1=" "$file" | tail -1 | cut -d= -f2- | tr -d "\"'"; return; }
  done
}

say "Jetson link diagnosis $(date -Iseconds) host=$(hostname)"

section "1. Wi-Fi / IP"
IFACE="$(ip route show default 2>/dev/null | awk '/default/ {print $5; exit}')"
GW="$(ip route show default 2>/dev/null | awk '/default/ {print $3; exit}')"
say "default route: iface=${IFACE:-none} gateway=${GW:-none}"
[[ -z "$IFACE" ]] && VERDICT+=("WIFI_DOWN: no default route (Wi-Fi disconnected or DHCP lost)")
ip -brief addr show "${IFACE:-lo}" 2>/dev/null | tee -a "$REPORT"
if [[ -n "${IFACE:-}" ]] && have iw; then
  LINK="$(iw dev "$IFACE" link 2>/dev/null)"; say "$LINK"
  SIG="$(sed -n 's/.*signal: \(-\?[0-9]*\) dBm.*/\1/p' <<<"$LINK")"
  PS="$(iw dev "$IFACE" get power_save 2>/dev/null)"; say "${PS:-power_save: unknown}"
  [[ "$PS" == *"on"* ]] && VERDICT+=("WIFI_POWER_SAVE_ON: Wi-Fi power saving adds 100-300 ms latency spikes (see NETWORK_TROUBLESHOOTING.md to disable, needs sudo)")
  [[ -n "$SIG" && "$SIG" -lt -70 ]] && VERDICT+=("WIFI_WEAK: signal ${SIG} dBm (< -70): move hotspot closer / avoid 2.4 GHz congestion")
  grep -q "2[0-9][0-9][0-9] MHz\|freq: 24" <<<"$LINK" && say "band: 2.4 GHz"
fi
have nmcli && nmcli -t -f GENERAL.CONNECTION,IP4.ADDRESS,IP4.GATEWAY,IP4.DNS dev show "${IFACE:-}" 2>/dev/null | tee -a "$REPORT"
for target in "$GW" "$BACKEND_HOST"; do
  [[ -z "$target" ]] && continue
  OUT="$(ping -n -c 25 -i 0.2 -W 1 "$target" 2>&1 | tail -2)"; say "ping $target: $OUT"
  LOSS="$(sed -n 's/.* \([0-9.]*\)% packet loss.*/\1/p' <<<"$OUT")"
  [[ -n "$LOSS" ]] && awk -v l="$LOSS" 'BEGIN{exit !(l>=5)}' && VERDICT+=("PACKET_LOSS: ${LOSS}% to $target")
done

section "2. Recent Wi-Fi / NetworkManager events (last 30 min)"
if have journalctl; then
  journalctl -u NetworkManager -u wpa_supplicant --since "-30min" --no-pager 2>/dev/null \
    | grep -iE "disconnect|deauth|reason|state change|dhcp|roam|CTRL-EVENT" | tail -25 | tee -a "$REPORT"
  N="$(journalctl -u NetworkManager -u wpa_supplicant --since "-30min" --no-pager 2>/dev/null | grep -ciE "deauth|CTRL-EVENT-DISCONNECTED")"
  [[ "${N:-0}" -gt 0 ]] && VERDICT+=("WIFI_DROPS: ${N} disconnect/deauth events in 30 min (real Wi-Fi loss, not an app bug)")
  journalctl -k --since "-30min" --no-pager 2>/dev/null | grep -iE "wlan|wifi|rtl|iwl|firmware|brcm" | tail -10 | tee -a "$REPORT"
fi

section "3. TCP (bridge port, retransmissions over ${WINDOW}s)"
PORT="$(env_value PBL6_BRIDGE_PORT)"; PORT="${PORT:-8765}"
BIND="$(env_value PBL6_BRIDGE_HOST)"; say "bridge bind ${BIND:-127.0.0.1}:$PORT"
[[ "${BIND:-127.0.0.1}" == 127.* ]] && VERDICT+=("BRIDGE_BIND_LOOPBACK: PBL6_BRIDGE_HOST is loopback; the laptop backend cannot reach it")
if [[ -n "${IFACE:-}" && -n "$BIND" && "$BIND" != 127.* ]]; then
  ip -4 addr show "$IFACE" | grep -q "inet $BIND/" || VERDICT+=("BRIDGE_IP_CHANGED: bridge bound to $BIND but $IFACE has $(ip -4 -brief addr show "$IFACE" | awk '{print $3}') (hotspot DHCP gave a new IP; update PBL6_BRIDGE_HOST and backend PBL6_JETSON_BRIDGE_URL)")
fi
have ss && { ss -tn state established "( sport = :$PORT )" 2>/dev/null | tail -n +2 | wc -l | xargs -I{} say "established connections on :$PORT = {}"; ss -s | head -3 | tee -a "$REPORT"; }
if have nstat; then
  nstat -n >/dev/null 2>&1; sleep "$WINDOW"
  nstat -az TcpRetransSegs TcpOutSegs TcpExtTCPTimeouts TcpEstabResets 2>/dev/null | tee -a "$REPORT"
  RET="$(nstat -az TcpRetransSegs 2>/dev/null | awk '/TcpRetransSegs/{print $2}')"
fi

section "4. Bridge (/health, /metrics)"
TOKEN="$(env_value PBL6_BRIDGE_TOKEN)"
if [[ ${#TOKEN} -ge 32 ]] && have curl; then
  URL="http://${BIND:-127.0.0.1}:$PORT"
  H="$(curl -s -m 3 -w ' http=%{http_code} t=%{time_total}s' -H "Authorization: Bearer $TOKEN" "$URL/health")"; say "health: $H"
  [[ "$H" != *"http=200"* ]] && VERDICT+=("BRIDGE_DOWN: /health failed ($H)")
  M="$(curl -s -m 5 -H "Authorization: Bearer $TOKEN" "$URL/metrics")"
  if [[ -n "$M" ]]; then
    printf '%s\n' "$M" > "${REPORT%.txt}_metrics.json"
    python3 - "$M" <<'PY' | tee -a "$REPORT"
import json, sys
m = json.loads(sys.argv[1])
print("uptime_s", m.get("uptimeS"), "boot", (m.get("bootId") or "")[:8], "idempotent_replays", m.get("idempotentReplays"))
print("snapshot", m.get("snapshot"))
for route, row in sorted((m.get("routes") or {}).items()):
    print(f"  {route:24s} req={row['requests']:6d} err={row['errors']:4d} bytes={row['bytes']:10d} ms_ewma={row['ms_ewma']} ms_max={row['ms_max']}")
ages = m.get("sensorAgeMs") or {}
print("sensor_age_ms", {k: ages[k] for k in sorted(ages)})
stale = [k for k in ("imu", "encoders", "odom", "lidar", "diagnostics") if ages.get(k, 0) > 1500]
if stale:
    print("ROS_STALE", stale)
print("camera", m.get("camera"))
print("control", m.get("control"))
print("host", m.get("host"))
PY
    grep -q "ROS_STALE" "$REPORT" && VERDICT+=("ROS_STALE: sensors stale at the Jetson itself (driver/micro-ROS/CPU), not the Wi-Fi")
  else
    say "metrics unavailable (bridge older than this script?)"
  fi
else
  say "skipped: PBL6_BRIDGE_TOKEN not set in jetson_bridge/.env or curl missing"
fi

section "5. ROS 2 / DDS scope"
declare -A RANGES DOMAINS
NPROC=0
for pid in $(pgrep -u "$(id -u)" -f "ros2|_node|micro_ros_agent|jetson_bridge|slam_toolbox|nav2|bt_navigator|controller_server|realsense2" 2>/dev/null); do
  [[ -r /proc/$pid/environ ]] || continue
  E="$(tr '\0' '\n' </proc/$pid/environ 2>/dev/null)"
  R="$(sed -n 's/^ROS_AUTOMATIC_DISCOVERY_RANGE=//p' <<<"$E")"; D="$(sed -n 's/^ROS_DOMAIN_ID=//p' <<<"$E")"
  RANGES["${R:-UNSET_SUBNET}"]=1; DOMAINS["${D:-UNSET_0}"]=1; NPROC=$((NPROC + 1))
done
say "ROS-related processes inspected: $NPROC"
say "discovery ranges in running ROS processes: ${!RANGES[*]:-none found}"
say "ROS_DOMAIN_IDs in running ROS processes: ${!DOMAINS[*]:-none found}"
[[ ${#RANGES[@]} -gt 1 ]] && VERDICT+=("DDS_SCOPE_MISMATCH: processes use different ROS_AUTOMATIC_DISCOVERY_RANGE (${!RANGES[*]}); use the same value everywhere")
[[ ${#DOMAINS[@]} -gt 1 ]] && VERDICT+=("DDS_DOMAIN_MISMATCH: processes use different ROS_DOMAIN_ID (${!DOMAINS[*]})")
[[ $NPROC -gt 0 && -n "${RANGES[UNSET_SUBNET]:-}${RANGES[SUBNET]:-}" ]] && VERDICT+=("DDS_ON_WIFI: some ROS processes discover over the subnet (Wi-Fi); any ROS host on the hotspot can pull topics over the air")

section "6. Host resources"
uptime | tee -a "$REPORT"; free -m | tee -a "$REPORT"
for z in /sys/class/thermal/thermal_zone*; do
  [[ -r $z/temp ]] && say "$(cat "$z/type" 2>/dev/null): $(( $(cat "$z/temp") / 1000 )) C"
done
have tegrastats && timeout 3 tegrastats --interval 1000 2>/dev/null | tail -1 | tee -a "$REPORT"
grep -h -i "under-voltage\|throttl" <(journalctl -k --since "-30min" --no-pager 2>/dev/null) | tail -3 | tee -a "$REPORT"

section "VERDICT"
if [[ ${#VERDICT[@]} -eq 0 ]]; then say "OK: no Wi-Fi, TCP, bridge, ROS freshness or DDS-scope fault seen in this sample."; else printf ' - %s\n' "${VERDICT[@]}" | tee -a "$REPORT"; fi
say "report: $REPORT"
