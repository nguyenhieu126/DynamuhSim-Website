#!/usr/bin/env bash
# Start telemetry only on Jetson; existing robot bringup runs separately.
set -euo pipefail
BRIDGE_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
DEPLOY_ROOT="$(dirname -- "$BRIDGE_DIR")"
cd -- "$DEPLOY_ROOT"
[[ -f "$BRIDGE_DIR/.env" ]] || { echo 'Missing jetson_bridge/.env' >&2; exit 1; }
[[ -x "$DEPLOY_ROOT/.venv/bin/python" ]] || { echo 'Create .venv with system Python and --system-site-packages first.' >&2; exit 1; }
[[ -f backend/app/schemas/robot.py ]] || { echo 'Missing backend/app/schemas/robot.py; copy the deployment dependencies.' >&2; exit 1; }
[[ "${ROS_DISTRO:-}" == jazzy ]] || { echo 'Source ROS Jazzy and the robot workspace before starting.' >&2; exit 1; }
set -a
source "$BRIDGE_DIR/.env"
set +a
# The FastDDS profile exists only on some Hardware branches. Without the file FastDDS falls back to
# its defaults, so SYSTEM_DEFAULT would put discovery on the Wi-Fi and differ from the robot stack.
if [[ -n "${FASTRTPS_DEFAULT_PROFILES_FILE:-}" && ! -f "$FASTRTPS_DEFAULT_PROFILES_FILE" ]]; then
  echo "FastDDS profile not found, ignoring it: $FASTRTPS_DEFAULT_PROFILES_FILE" >&2
  unset FASTRTPS_DEFAULT_PROFILES_FILE
  if [[ "${ROS_AUTOMATIC_DISCOVERY_RANGE:-}" == SYSTEM_DEFAULT ]]; then
    export ROS_AUTOMATIC_DISCOVERY_RANGE=LOCALHOST
  fi
fi
# Must match the robot stack (start_web_nav.sh / start_web_robot.sh default LOCALHOST).
export ROS_AUTOMATIC_DISCOVERY_RANGE="${ROS_AUTOMATIC_DISCOVERY_RANGE:-LOCALHOST}"
# Optional mobile hotspot mode. Resolve one IPv4 address at startup only.
# Never follow an interface onto an unlisted network or bind all interfaces.
if [[ -n "${PBL6_BRIDGE_WIFI_INTERFACE:-}" ]]; then
  iface=$PBL6_BRIDGE_WIFI_INTERFACE
  [[ "$iface" =~ ^[a-zA-Z0-9_-]+$ && -d "/sys/class/net/$iface/wireless" ]] || {
    echo 'Invalid or missing bridge Wi-Fi interface' >&2; exit 1;
  }
  profile=$(nmcli -g GENERAL.CON-UUID device show "$iface")
  [[ "$profile" =~ ^[a-fA-F0-9-]{36}$ && ",${PBL6_BRIDGE_WIFI_UUIDS:-}," == *",$profile,"* ]] || {
    echo 'Bridge stopped: Wi-Fi profile is not in PBL6_BRIDGE_WIFI_UUIDS' >&2; exit 1;
  }
  host=$(ip -4 -o address show dev "$iface" scope global | awk '{split($4,a,"/"); print a[1]}')
  [[ "$host" =~ ^[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+$ && "$(nmcli -g GENERAL.CON-UUID device show "$iface")" == "$profile" ]] || {
    echo 'Bridge stopped: expected one stable IPv4 address on the selected Wi-Fi interface' >&2; exit 1;
  }
  export PBL6_BRIDGE_HOST="$host"
  echo "Laptop backend: PBL6_JETSON_BRIDGE_URL=http://$host:${PBL6_BRIDGE_PORT:-8765}"
fi
# Viewing remains the default. Manual activation is an explicit operator action.
case "${1:---readonly}" in
  --readonly)
    export PBL6_ENABLE_LIVE_CONTROL=false
    export PBL6_SAFETY_ACCEPTED=false
    export PBL6_ENABLE_NAVIGATION=false
    ;;
  --manual|--control)
    [[ "${PBL6_SAFETY_ACCEPTED:-false}" == true ]] || {
      echo 'Manual blocked: complete supervised safety acceptance and set PBL6_SAFETY_ACCEPTED=true in jetson_bridge/.env.' >&2; exit 1;
    }
    "$DEPLOY_ROOT/.venv/bin/python" -c 'from dynamuhsim_control.ros_node import CommandOwner' || {
      echo 'Source the verified robot control workspace first.' >&2; exit 1;
    }
    export PBL6_ENABLE_LIVE_CONTROL=true
    if [[ "$1" == --manual ]]; then
      export PBL6_ENABLE_NAVIGATION=false
      export PBL6_ENABLE_TRAVERSABILITY_SUPERVISOR=false
    else
      export PBL6_ENABLE_NAVIGATION=true
      # Matches the backend default: a short Wi-Fi stall must not abort a running Nav2 goal.
      export PBL6_AUTO_LEASE_MS="${PBL6_AUTO_LEASE_MS:-3000}"
    fi
    echo 'Live control requested. Keep a physical stop available; readiness gates still apply.'
    ;;
  *) echo 'Usage: bash jetson_bridge/start.sh [--readonly|--manual|--control]' >&2; exit 1;;
esac
exec "$DEPLOY_ROOT/.venv/bin/python" -m jetson_bridge.service
