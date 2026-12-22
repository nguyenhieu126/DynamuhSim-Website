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
# Must match the robot stack (start_web_nav.sh / start_web_robot.sh default LOCALHOST).
export ROS_AUTOMATIC_DISCOVERY_RANGE="${ROS_AUTOMATIC_DISCOVERY_RANGE:-LOCALHOST}"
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
    fi
    echo 'Live control requested. Keep a physical stop available; readiness gates still apply.'
    ;;
  *) echo 'Usage: bash jetson_bridge/start.sh [--readonly|--manual|--control]' >&2; exit 1;;
esac
exec "$DEPLOY_ROOT/.venv/bin/python" -m jetson_bridge.service
