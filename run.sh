#!/usr/bin/env bash
# PBL6 project manager. All Docker actions are scoped to this Compose project.
set -uo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd -- "$ROOT" || exit 1
trap 'printf "\nInterrupted. Project data and volumes are preserved.\n"; exit 130' INT TERM

error() { printf 'ERROR: %s\n' "$*" >&2; }
need() { command -v "$1" >/dev/null 2>&1 || { error "Missing $1. See README.md for installation."; return 1; }; }
configuration() {
  local file
  for file in compose.yaml frontend/Dockerfile backend/Dockerfile .env.example; do
    [[ -f "$ROOT/$file" ]] || { error "Missing configuration: $file"; return 1; }
  done
  if [[ ! -f .env ]]; then cp -- .env.example .env || return; printf 'Created .env from safe demo defaults.\n'; fi
}
docker_ready() {
  configuration || return
  need docker || return
  docker compose version >/dev/null 2>&1 || { error 'Docker Compose v2 is missing (docker compose).'; return 1; }
  docker info >/dev/null 2>&1 || { error 'Docker daemon unavailable or access denied. Start Docker and verify your user permissions.'; return 1; }
  docker compose config -q || { error 'Invalid Compose or .env configuration.'; return 1; }
}
config_value() {
  # Read .env as data, never source/eval credentials as shell code.
  need python3 || return
  python3 - "$1" "$2" "$ROOT/.env" <<'PYCONFIG'
import os, pathlib, sys
key, default, env_path = sys.argv[1:]
value = os.environ.get(key)
path = pathlib.Path(env_path)
if value is None and path.exists():
    for line in path.read_text().splitlines():
        k, sep, v = line.strip().partition('=')
        if sep and k == key:
            value = v.strip().strip("\"'")
print(value or default)
PYCONFIG
}
port_value() {
  local value
  value="$(config_value "$1" "$2")" || return
  [[ "$value" =~ ^[0-9]{1,5}$ ]] && (( 10#$value >= 1 && 10#$value <= 65535 )) || {
    error "Invalid port $1; expected 1–65535"; return 1;
  }
  printf '%s\n' "$((10#$value))"
}
bind_host() {
  local value
  value="$(config_value "$1" 127.0.0.1)" || return
  python3 - "$value" <<'PYHOST'
import ipaddress, sys
try:
    ipaddress.IPv4Address(sys.argv[1])
except ValueError:
    sys.exit('ERROR: Bind host must be an IPv4 address (127.0.0.1, LAN IP or 0.0.0.0).')
print(sys.argv[1])
PYHOST
}
connection_host() {
  local host; host="$(bind_host "$1")" || return
  [[ "$host" != 0.0.0.0 ]] || host=127.0.0.1
  printf '%s\n' "$host"
}
free_port() {
  need python3 || return
  python3 - "$1" "${2:-127.0.0.1}" <<'PY'
import socket, sys
with socket.socket() as s:
    try: s.bind((sys.argv[2], int(sys.argv[1])))
    except OSError: sys.exit(f'ERROR: Port {sys.argv[1]} is occupied. Stop its owner or change the port in .env.')
PY
}
stack_ports() {
  local fp bp service port host
  fp="$(port_value FRONTEND_PORT 8080)" || return
  bp="$(port_value BACKEND_PORT 8000)" || return
  [[ "$fp" != "$bp" ]] || { error 'Frontend and backend ports must differ.'; return 1; }
  for service in frontend backend; do
    port="$fp"; host="$(bind_host FRONTEND_BIND_HOST)" || return
    if [[ "$service" == backend ]]; then port="$bp"; host="$(bind_host BACKEND_BIND_HOST)" || return; fi
    if [[ -z "$(docker compose ps --status running -q "$service")" ]]; then free_port "$port" "$host" || return; fi
  done
}
start_stack() {
  docker_ready || return
  stack_ports || return
  case "$1" in
    build)
      printf 'Building frontend and backend from current source...\n'
      # Finish both builds before replacing running containers. Recreate both so
      # Nginx also reconnects to the current backend container after a rebuild.
      docker compose build frontend backend || { error 'Build failed. Containers were not recreated.'; return 1; }
      printf 'Recreating frontend and backend with the built images (preserving data)...\n'
      docker compose up -d --no-build --pull never --force-recreate --wait --wait-timeout 120 frontend backend || return
      ;;
    quick) docker compose up -d --no-build --pull never --wait --wait-timeout 120 || { error 'Quick start failed. Use option 1 if project images have not been built.'; return 1; } ;;
    recreate) docker compose up -d --no-build --pull never --force-recreate --wait --wait-timeout 120 || return ;;
  esac
  printf 'Website: http://%s:%s\nAPI docs: http://%s:%s/docs\n' "$(connection_host FRONTEND_BIND_HOST)" "$(port_value FRONTEND_PORT 8080)" "$(connection_host BACKEND_BIND_HOST)" "$(port_value BACKEND_PORT 8000)"
}
frontend_dev() {
  need node || return; need npm || return
  [[ -f frontend/package-lock.json ]] || { error 'Missing frontend/package-lock.json'; return 1; }
  local port backend_port backend_host host data_mode
  port="$(port_value DEV_FRONTEND_PORT 5173)" || return
  backend_port="$(port_value BACKEND_PORT 8000)" || return
  backend_host="$(connection_host BACKEND_BIND_HOST)" || return
  host="$(bind_host FRONTEND_BIND_HOST)" || return
  data_mode="$(config_value VITE_DATA_MODE demo)" || return
  free_port "$port" "$host" || return
  (
    cd -- "$ROOT/frontend" || exit 1
    [[ -d node_modules ]] || npm ci --no-audit --no-fund || exit 1
    printf 'Starting Vite; API proxy: http://%s:%s. Sign-in requires a backend. Ctrl+C stops Vite.\n' "$backend_host" "$backend_port"
    PBL6_DEV_API_TARGET="http://$backend_host:$backend_port" VITE_DATA_MODE="$data_mode" npm run dev -- --host "$host" --port "$port" --strictPort
  )
}
backend_dev() {
  need python3 || return
  local port host; port="$(port_value BACKEND_PORT 8000)" || return
  host="$(bind_host BACKEND_BIND_HOST)" || return
  free_port "$port" "$host" || return
  (
    cd -- "$ROOT/backend" || exit 1
    [[ -x "$ROOT/.venv/bin/python" ]] || python3 -m venv "$ROOT/.venv" || exit 1
    env -u PYTHONPATH "$ROOT/.venv/bin/python" -c 'import fastapi, uvicorn, pydantic_settings, sqlalchemy, psycopg, alembic, argon2' >/dev/null 2>&1 || env -u PYTHONPATH "$ROOT/.venv/bin/python" -m pip install -r requirements.txt || exit 1
    printf 'Starting FastAPI with root .env and auto-reload. API docs host: %s:%s/docs\n' "$host" "$port"
    local -a backend_env_args=()
    [[ ! -f "$ROOT/.env" ]] || backend_env_args=(--env-file "$ROOT/.env")
    "$ROOT/.venv/bin/python" -m uvicorn app.main:app "${backend_env_args[@]}" --host "$host" --port "$port" --reload
  )
}
status() {
  docker_ready || return
  docker compose ps -a || return
  local port host; port="$(port_value BACKEND_PORT 8000)" || return
  host="$(connection_host BACKEND_BIND_HOST)" || return
  if command -v curl >/dev/null; then curl -fsS --max-time 3 "http://$host:$port/api/health" || printf 'API health unavailable.\n'; printf '\n'; fi
}
logs() {
  docker_ready || return
  local choice; read -r -p 'Logs [1] Frontend [2] Backend [3] All (default): ' choice || return
  case "$choice" in 1) docker compose logs --tail 100 -f frontend;; 2) docker compose logs --tail 100 -f backend;; 3|'') docker compose logs --tail 100 -f;; *) error 'Invalid log choice.'; return 1;; esac
}
checks() {
  need curl || return; need python3 || return
  local fp bp fh bh route code; fp="$(port_value FRONTEND_PORT 8080)" || return; bp="$(port_value BACKEND_PORT 8000)" || return
  fh="$(connection_host FRONTEND_BIND_HOST)" || return; bh="$(connection_host BACKEND_BIND_HOST)" || return
  curl -fsS --max-time 5 "http://$bh:$bp/api/health" | python3 -c 'import json,sys; d=json.load(sys.stdin); assert d["status"]=="ok" and isinstance(d["physical_control_enabled"], bool); print("PASS API health; physical_control_enabled=" + str(d["physical_control_enabled"]))' || return
  curl -fsS --max-time 5 "http://$fh:$fp/api/health" | python3 -c 'import json,sys; assert json.load(sys.stdin)["status"] == "ok"; print("PASS Nginx API proxy")' || return
  code="$(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' "http://$fh:$fp/api/robot/telemetry")" || return
  [[ "$code" == 401 ]] || { error 'Telemetry must require a signed-in session'; return 1; }
  printf 'PASS anonymous telemetry access denied\n'
  for route in /login / /manual-control /mapping-navigation /ai-monitoring /sensors-telemetry /settings; do
    curl -fsS --max-time 5 "http://$fh:$fp$route" | python3 -c 'import sys; assert "id=\"root\"" in sys.stdin.read()' || { error "Route failed: $route"; return 1; }
    printf 'PASS SPA direct route %s\n' "$route"
  done
  code="$(curl -sS --max-time 5 -o /dev/null -w '%{http_code}' -X POST "http://$fh:$fp/api/robot/move")" || return
  [[ "$code" == 404 ]] || { error 'Unexpected physical movement endpoint exposed'; return 1; }
  printf 'PASS no unverified movement endpoint\n'
}
stop_services() { docker_ready && docker compose stop; }
clean_project() {
  docker_ready || return
  local answer; read -r -p 'Remove only PBL6 project containers and its network? Volumes and images are preserved. Type CLEAN: ' answer || return
  [[ "$answer" == CLEAN ]] || { printf 'Cleanup canceled.\n'; return 0; }
  docker compose down # Deliberately no -v, --rmi, or global prune.
}
development_menu() {
  local choice
  while true; do
    cat <<'DEV'

PBL6 DEVELOPMENT - local processes with auto-reload (no Docker)
[1] Frontend: Vite UI (requires a backend for sign-in)
[2] Backend: FastAPI API (.venv; root .env configuration)
[0] Back / exit
DEV
    read -r -p 'Development action [1]: ' choice || return 0
    case "$choice" in
      1|'') frontend_dev; return $?;;
      2) backend_dev; return $?;;
      0) return 0;;
      *) error 'Invalid development action.';;
    esac
  done
}
diagnostics_menu() {
  local choice
  while true; do
    cat <<'DIAGNOSTICS'

PBL6 DIAGNOSTICS - inspect the system without rebuilding
[1] Status: Docker containers and API health
[2] Logs: follow frontend / backend / all logs (Ctrl+C exits)
[3] Checks: verify API, proxy, sign-in requirement and page routes
[0] Back / exit
DIAGNOSTICS
    read -r -p 'Diagnostics action [1]: ' choice || return 0
    case "$choice" in
      1|'') status; return $?;;
      2) logs; return $?;;
      3) checks; return $?;;
      0) return 0;;
      *) error 'Invalid diagnostics action.';;
    esac
  done
}
# Metro runs independently. Account login requires a reachable backend.
mobile_ready() {
  need node || return; need npm || return; need npx || return; need python3 || return
  if ! node -e 'const [major, minor] = process.versions.node.split(".").map(Number); process.exit(major > 22 || (major === 22 && minor >= 13) ? 0 : 1)'; then
    error "Mobile requires Node.js 22.13+; found $(node --version). Run: nvm install 22 && nvm use 22"
    return 1
  fi
  [[ -f "$ROOT/mobile/package.json" && -f "$ROOT/mobile/package-lock.json" ]] || { error 'Missing mobile application or package-lock.json.'; return 1; }
  if [[ ! -x "$ROOT/mobile/node_modules/.bin/expo" ]]; then
    printf 'Installing mobile dependencies from package-lock.json...\n'
    (cd -- "$ROOT/mobile" && npm ci --no-audit --no-fund) || return
  fi
}
mobile_port() {
  local port="${MOBILE_PORT:-8081}"
  [[ "$port" =~ ^[0-9]{1,5}$ ]] || { error 'MOBILE_PORT must be an integer from 1 to 65535.'; return 1; }
  (( 10#$port >= 1 && 10#$port <= 65535 )) || { error 'MOBILE_PORT must be from 1 to 65535.'; return 1; }
  printf '%s\n' "$((10#$port))"
}
mobile_port_free() {
  node - "$1" <<'JS'
const net = require('node:net');
const port = Number(process.argv[2]);
const server = net.createServer();
server.once('error', () => {
  console.error(`ERROR: Mobile port ${port} is busy. Stop the other Metro server or choose another MOBILE_PORT.`);
  process.exitCode = 1;
});
server.listen({port, host:'0.0.0.0', exclusive:true}, () => server.close());
JS
}
mobile_adb() {
  local candidate
  if command -v adb >/dev/null 2>&1; then command -v adb; return; fi
  for candidate in "${ANDROID_HOME:-}/platform-tools/adb" "${ANDROID_SDK_ROOT:-}/platform-tools/adb" "${HOME:-}/Android/Sdk/platform-tools/adb"; do
    [[ -x "$candidate" ]] && { printf '%s\n' "$candidate"; return; }
  done
  error 'ADB not found. Install Android SDK Platform-Tools or set ANDROID_HOME.'
  return 1
}
mobile_device() {
  local adb="$1" output serial state rest selected
  local -a devices=()
  output="$("$adb" devices)" || return
  while read -r serial state rest; do
    [[ "$state" == device && "$serial" != emulator-* ]] && devices+=("$serial")
  done <<< "$output"
  if (( ${#devices[@]} == 0 )); then
    error 'No authorized Android phone. Connect USB, enable USB debugging and accept the authorization prompt.'
    printf '%s\n' "$output" >&2
    return 1
  fi
  if (( ${#devices[@]} == 1 )); then printf '%s\n' "${devices[0]}"; return; fi
  printf 'Choose the Android phone:\n' >&2
  select selected in "${devices[@]}"; do
    [[ -n "$selected" ]] && { printf '%s\n' "$selected"; return; }
    error 'Invalid device selection.'
  done
  return 1
}
mobile_usb_forward() {
  local adb="$1" serial="$2" metro_port="$3" api_port web_port forward_port host_key host
  api_port="$(port_value BACKEND_PORT 8000)" || return
  web_port="$(port_value FRONTEND_PORT 8080)" || return
  [[ "$metro_port" != "$api_port" && "$metro_port" != "$web_port" && "$api_port" != "$web_port" ]] || {
    error 'Metro, backend and frontend ports must differ.'; return 1;
  }
  for host_key in BACKEND_BIND_HOST FRONTEND_BIND_HOST; do
    host="$(bind_host "$host_key")" || return
    [[ "$host" == 127.0.0.1 || "$host" == 0.0.0.0 ]] || {
      error "USB localhost forwarding requires $host_key=127.0.0.1 or 0.0.0.0; see docs/network-setup.md."; return 1;
    }
  done
  for forward_port in "$metro_port" "$api_port" "$web_port"; do
    "$adb" -s "$serial" reverse "tcp:$forward_port" "tcp:$forward_port" || return
  done
  printf 'USB API URL: http://127.0.0.1:%s (set on app Login or mobile/.env.local).\n' "$api_port"
  printf 'Backend must already be running on this computer. Web/email origin must match PBL6_PUBLIC_WEB_URL.\n'
}
mobile_run() (
  local mode="$1" port adb serial app_id installed
  mobile_ready || return
  port="$(mobile_port)" || return
  mobile_port_free "$port" || return
  cd -- "$ROOT/mobile" || return
  if [[ "$mode" == qr ]]; then
    printf '\nQR / Expo Go: install an SDK-compatible Expo Go client on Android.\n'
    printf 'Connect the phone and computer to the same Wi-Fi, then scan the QR code.\n'
    printf 'This opens the mobile UI inside Expo Go; it does not install a standalone APK.\n'
    printf 'Login requires a LAN-reachable backend URL, not the phone localhost. See docs/network-setup.md.\n'
    printf 'Save code to refresh; press r to reload. Ctrl+C stops Metro.\n\n'
    npx --no-install expo start --go --lan --port "$port"
    return
  fi
  adb="$(mobile_adb)" || return
  serial="$(mobile_device "$adb")" || return
  if [[ "$mode" == usb-install ]]; then
    need java || { error 'Install a JDK and configure Android SDK in Android Studio before building.'; return 1; }
    printf '\nBuild and install/update the Android debug app on %s.\n' "$serial"
    printf 'Android SDK and a JDK are required. Metro stays running after installation.\n'
    printf 'Use this again after native dependency or app configuration changes.\n\n'
    mobile_usb_forward "$adb" "$serial" "$port" || return
    ANDROID_SERIAL="$serial" npx --no-install expo run:android --device "$serial" --port "$port"
  elif [[ "$mode" == usb-update ]]; then
    app_id="$(node -p 'JSON.parse(require("node:fs").readFileSync("app.json", "utf8")).expo.android.package')" || return
    [[ "$app_id" =~ ^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z][A-Za-z0-9_]*)+$ ]] || { error 'Invalid Android package in mobile/app.json.'; return 1; }
    installed="$("$adb" -s "$serial" shell pm path "$app_id")" || return
    [[ "$installed" == *package:* ]] || { error 'PBL6 app is not installed. Use --mobile-usb to build and install it first.'; return 1; }
    mobile_usb_forward "$adb" "$serial" "$port" || return
    printf '\nUSB JavaScript update on %s (no APK rebuild).\n' "$serial"
    printf 'When Metro is ready, open the installed PBL6 app on your phone; press r to reload.\n'
    printf 'This requires the debug app installed with --mobile-usb. Native changes require another build.\n'
    printf 'Use the same MOBILE_PORT as the original USB build; rebuild if the app points to a different port.\n'
    printf 'Ctrl+C stops Metro.\n\n'
    ANDROID_SERIAL="$serial" npx --no-install expo start --localhost --port "$port"
  else
    error 'Unknown mobile action.'; return 1
  fi
)
mobile_menu() {
  local choice
  while true; do
    cat <<'MOBILE'

PBL6 MOBILE - Metro runs independently; login requires a backend
[1] QR: open / update UI in Expo Go (same Wi-Fi)
[2] USB: build and install / update Android debug app
[3] USB: update JavaScript in installed debug app (no rebuild)
[0] Back / exit
MOBILE
    read -r -p 'Mobile action [1]: ' choice || return 0
    case "$choice" in
      1|'') mobile_run qr; return $?;;
      2) mobile_run usb-install; return $?;;
      3) mobile_run usb-update; return $?;;
      0) return 0;;
      *) error 'Invalid mobile action.';;
    esac
  done
}
help_text() {
  cat <<'HELP'
Usage: ./run.sh [option]
Main menu (renumbered from the previous 12-item menu):
  1 / --build        Build current source and recreate frontend + backend
  2 / --quick        Start existing Docker images; does not build source changes
  3 / --dev          Local development submenu (Vite / FastAPI, auto-reload)
  4 / --recreate     Reload Docker runtime .env using existing images; no build
  5 / --diagnostics  Diagnostics submenu (status / logs / checks)
  6 / --stop         Stop Docker services; preserve containers and data
  7 / --mobile       Independent mobile submenu (QR / USB)
  0                 Exit the interactive menu; services keep running
Direct commands:
  --frontend        Local Vite frontend (Node.js 20.19+ or 22+); API needed for sign-in
  --backend         Local FastAPI backend (.venv, Python 3.12+, root .env)
  --status          Project container and API status
  --logs            Choose and follow frontend / backend / all Docker logs
  --check           API, proxy, sign-in requirement and page-route smoke checks
  --clean           Advanced: confirm CLEAN to remove project containers/network;
                    preserve images and volumes. Not needed before rebuilding.
  --mobile-qr       Open/update UI via Expo Go QR on the same Wi-Fi
  --mobile-usb      Build and install/update Android debug app via USB
  --mobile-usb-update  Serve JavaScript to an installed debug app via USB
  --help            Show this help
Mobile requires Node.js 22.13+. USB requires ADB; building also needs Android SDK/JDK.
MOBILE_PORT defaults to 8081 (example: MOBILE_PORT=8082 ./run.sh --mobile-qr).
LAN / Jetson / mobile IP setup: docs/network-setup.md.
Without an option, display the interactive management menu.
HELP
}
dispatch() {
  case "$1" in
    1|--build|'') start_stack build;;
    2|--quick) start_stack quick;;
    3|--dev) development_menu;;
    4|--recreate) start_stack recreate;;
    5|--diagnostics) diagnostics_menu;;
    6|--stop) stop_services;;
    7|--mobile) mobile_menu;;
    --frontend) frontend_dev;;
    --backend) backend_dev;;
    --status) status;;
    --logs) logs;;
    --check) checks;;
    --clean) clean_project;;
    --mobile-qr) mobile_run qr;;
    --mobile-usb) mobile_run usb-install;;
    --mobile-usb-update) mobile_run usb-update;;
    --help|-h) help_text;; *) error 'Unknown option. Use --help.'; return 1;;
  esac
}
if (( $# )); then dispatch "$1"; exit $?; fi
while true; do
  cat <<'MENU'

========================================
 PBL6 - ROBOT CONTROL & MONITORING
========================================
[1] Build current source + recreate Docker stack (default)
[2] Quick start Docker stack (existing images, no build)
[3] Development: local Frontend / Backend with auto-reload
[4] Reload Docker .env / recreate containers (no build)
[5] Diagnostics: status / logs / system checks
[6] Stop Docker services (preserve data)
[7] Mobile app (independent QR / USB)
[0] Exit menu (services keep running)
MENU
  read -r -p 'Select [1]: ' selection || exit 0
  [[ "$selection" == 0 ]] && exit 0
  if ! dispatch "$selection"; then printf 'Action failed. See the error above; no data cleanup was performed.\n' >&2; fi
done
