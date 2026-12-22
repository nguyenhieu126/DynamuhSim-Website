#!/usr/bin/env python3
"""One-shot link diagnosis from the Website host (laptop) to the Jetson bridge. Read-only.

    python3 scripts/diag_link.py              # uses .env (PBL6_JETSON_BRIDGE_URL / _TOKEN)
    python3 scripts/diag_link.py --samples 50 --backend http://127.0.0.1:8000

Layers checked, bottom-up, so the verdict names the first layer that fails:
  1. Wi-Fi/IP   ICMP loss, RTT, jitter to the Jetson (and local Wi-Fi signal if nmcli/iw exist)
  2. TCP        connect time / failures to the bridge port
  3. HTTP       /health and /snapshot latency, timeouts, status codes, payload bytes (legacy vs delta)
  4. Bridge/ROS /metrics: snapshot cost, sensor ages, camera encoder, idempotent replays, host load/temp
  5. Clock      Jetson vs laptop wall-clock skew
  6. Backend    /api/health of the local backend (is it polling the bridge?)
The token is read from .env and never printed. A report is written to diag_reports/.
"""
import argparse
import gzip
import json
import re
import shutil
import socket
import statistics
import subprocess
import sys
import time
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]


def read_env(path):
    values = {}
    if path.exists():
        for line in path.read_text().splitlines():
            key, sep, value = line.strip().partition("=")
            if sep and not key.startswith("#"):
                values[key] = value.strip().strip("\"'")
    return values


def pct(values, q):
    if not values:
        return None
    ordered = sorted(values)
    return round(ordered[min(len(ordered) - 1, int(q * (len(ordered) - 1) + .5))], 1)


def run(cmd, timeout=20):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout).stdout
    except (OSError, subprocess.TimeoutExpired):
        return ""


def icmp(host, samples):
    if not shutil.which("ping"):
        return {"skipped": "ping not installed"}
    out = run(["ping", "-n", "-c", str(samples), "-i", "0.2", "-W", "1", host], timeout=samples + 10)
    rtts = [float(m) for m in re.findall(r"time=([\d.]+) ms", out)]
    loss = re.search(r"([\d.]+)% packet loss", out)
    jitter = round(statistics.mean(abs(a - b) for a, b in zip(rtts, rtts[1:])), 1) if len(rtts) > 2 else None
    return {"sent": samples, "loss_pct": float(loss.group(1)) if loss else 100.0,
            "rtt_ms": {"p50": pct(rtts, .5), "p95": pct(rtts, .95), "max": max(rtts) if rtts else None},
            "jitter_ms": jitter}


def local_wifi():
    info = {}
    if shutil.which("nmcli"):
        for line in run(["nmcli", "-t", "-f", "ACTIVE,SSID,SIGNAL,FREQ,RATE", "dev", "wifi"]).splitlines():
            if line.startswith("yes:"):
                parts = line.split(":")
                info.update(ssid_present=bool(parts[1]), signal_pct=parts[2], freq=parts[3], rate=parts[4])
    if shutil.which("iw"):
        link = run(["iw", "dev"])
        ifaces = re.findall(r"Interface (\S+)", link)
        for iface in ifaces:
            text = run(["iw", "dev", iface, "link"])
            sig = re.search(r"signal: (-?\d+) dBm", text)
            if sig:
                info["iface"], info["signal_dbm"] = iface, int(sig.group(1))
                rate = re.search(r"tx bitrate: ([\d.]+ \S+)", text)
                info["tx_bitrate"] = rate.group(1) if rate else None
                info["power_save"] = run(["iw", "dev", iface, "get", "power_save"]).strip() or None
    return info


def tcp_connect(host, port, samples):
    times, failures = [], {}
    for _ in range(samples):
        t0 = time.perf_counter()
        try:
            socket.create_connection((host, port), timeout=2).close()
            times.append((time.perf_counter() - t0) * 1000)
        except OSError as error:
            failures[type(error).__name__] = failures.get(type(error).__name__, 0) + 1
        time.sleep(.1)
    return {"ok": len(times), "failures": failures, "connect_ms": {"p50": pct(times, .5), "p95": pct(times, .95)}}


def http_series(host, port, token, path, samples, headers=None, timeout=3.0):
    conn = None
    times, codes, errors, wire = [], {}, {}, []
    body = None
    for _ in range(samples):
        t0 = time.perf_counter()
        sent_wall = time.time()
        try:
            if conn is None:
                conn = HTTPConnection(host, port, timeout=timeout)
            conn.request("GET", path, headers={"Authorization": "Bearer " + token, **(headers or {})})
            resp = conn.getresponse()
            raw = resp.read()
            codes[resp.status] = codes.get(resp.status, 0) + 1
            times.append((time.perf_counter() - t0) * 1000)
            wire.append(len(raw))
            if resp.status == 200:
                body = gzip.decompress(raw) if resp.getheader("Content-Encoding") == "gzip" else raw
                out_mid_wall = (sent_wall + time.time()) / 2  # NTP-style midpoint for skew
        except Exception as error:  # noqa: BLE001 - diagnosis wants every failure class
            errors[type(error).__name__] = errors.get(type(error).__name__, 0) + 1
            if conn is not None:
                conn.close()
            conn = None
        time.sleep(.25)
    if conn is not None:
        conn.close()
    out = {"ok": len(times), "status": codes, "errors": errors,
           "_mid_wall": locals().get("out_mid_wall"),
           "latency_ms": {"p50": pct(times, .5), "p95": pct(times, .95), "p99": pct(times, .99), "max": max(times) if times else None},
           "wire_bytes_avg": round(statistics.mean(wire)) if wire else None}
    return out, body


def verdict(r):
    notes = []
    ping = r.get("icmp", {})
    if ping.get("loss_pct", 0) >= 50:
        return "WIFI/IP: Jetson unreachable at IP level (check hotspot, DHCP address, client isolation).", notes
    if ping.get("loss_pct", 0) >= 5:
        notes.append(f"Wi-Fi: {ping['loss_pct']}% ICMP loss to Jetson")
    if (ping.get("rtt_ms", {}).get("p95") or 0) > 150:
        notes.append(f"Wi-Fi: high RTT p95 {ping['rtt_ms']['p95']} ms (power save, congestion or weak signal)")
    if (ping.get("jitter_ms") or 0) > 40:
        notes.append(f"Wi-Fi: jitter {ping['jitter_ms']} ms")
    wifi = r.get("local_wifi", {})
    if isinstance(wifi.get("signal_dbm"), int) and wifi["signal_dbm"] < -70:
        notes.append(f"Laptop Wi-Fi signal weak ({wifi['signal_dbm']} dBm)")
    if "on" in str(wifi.get("power_save") or "").lower():
        notes.append("Laptop Wi-Fi power save is ON (latency spikes); see docs/NETWORK_TROUBLESHOOTING.md")
    tcp = r.get("tcp", {})
    if tcp.get("ok", 0) == 0:
        return "TCP: bridge port refuses/times out while IP works (bridge not running, wrong PBL6_BRIDGE_HOST bind, firewall).", notes
    health = r.get("http_health", {})
    if health.get("status", {}).get(401):
        return "HTTP: 401 from bridge - PBL6_JETSON_BRIDGE_TOKEN differs between laptop .env and jetson_bridge/.env.", notes
    if health.get("ok", 0) == 0:
        return "HTTP: TCP works but HTTP fails (bridge overloaded, crashed or concurrency limit).", notes
    snap = r.get("http_snapshot_delta") or r.get("http_snapshot_legacy") or {}
    if snap.get("errors"):
        notes.append(f"HTTP: /snapshot errors {snap['errors']} - large payload timing out on a weak link")
    metrics = r.get("bridge_metrics") or {}
    ages = metrics.get("sensorAgeMs") or {}
    stale = sorted(k for k, v in ages.items() if k in ("imu", "encoders", "odom", "lidar") and v > 1500)
    if stale:
        notes.append(f"ROS: stale sensors at the Jetson {stale} - not a network problem")
    skew = r.get("clock_skew_ms")
    if skew is not None and abs(skew) > 2000:
        notes.append(f"Clock: Jetson/laptop skew {skew:.0f} ms (enable NTP/chrony on both)")
    temps = (metrics.get("host") or {}).get("temperatureC") or {}
    hot = {k: v for k, v in temps.items() if v >= 85}
    if hot:
        notes.append(f"Jetson thermal: {hot}")
    if r.get("backend", {}).get("hardware_connected") is False:
        notes.append("Backend reports hardware_connected=false (check PBL6_JETSON_BRIDGE_URL in backend .env)")
    if notes:
        return "DEGRADED: " + notes[0], notes
    return "OK: no fault found at Wi-Fi/IP, TCP, HTTP, bridge or ROS freshness level during this sample.", notes


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--env", default=str(ROOT / ".env"))
    parser.add_argument("--samples", type=int, default=20)
    parser.add_argument("--backend", default=None, help="backend base URL, default http://127.0.0.1:<BACKEND_PORT>")
    args = parser.parse_args()
    env = read_env(Path(args.env))
    url = urlsplit(env.get("PBL6_JETSON_BRIDGE_URL", "http://127.0.0.1:8765"))
    token = env.get("PBL6_JETSON_BRIDGE_TOKEN", "")
    host, port = url.hostname, url.port or 80
    report = {"time": datetime.now().isoformat(timespec="seconds"), "bridge": f"{host}:{port}",
              "token_configured": len(token) >= 32}
    print(f"[1/6] ICMP to {host} ({args.samples} samples)...", file=sys.stderr)
    report["icmp"] = icmp(host, args.samples)
    report["local_wifi"] = local_wifi()
    print("[2/6] TCP connect...", file=sys.stderr)
    report["tcp"] = tcp_connect(host, port, max(5, args.samples // 2))
    if report["token_configured"]:
        print("[3/6] HTTP /health, /snapshot (legacy and delta)...", file=sys.stderr)
        report["http_health"], body = http_series(host, port, token, "/health", max(5, args.samples // 2))
        if body:
            try:
                h = json.loads(body)
                mid = report["http_health"].pop("_mid_wall", None) or time.time()
                report["clock_skew_ms"] = round((h["wallTime"] - mid) * 1000) if "wallTime" in h else None
                report["bridge_boot"] = (h.get("bootId") or "")[:8] or None
            except ValueError:
                pass
        report["http_snapshot_legacy"], _ = http_series(host, port, token, "/snapshot", 5, {"Accept-Encoding": "gzip"})
        report["http_snapshot_delta"], first = http_series(host, port, token, "/snapshot", 3,
                                                           {"Accept-Encoding": "gzip", "X-PBL6-Grid-Have": "none"})
        if first:
            try:
                versions = json.loads(first).get("gridVersions") or {}
                have = ",".join(f"{k}={v}" for k, v in versions.items()) or "none"
                report["http_snapshot_delta"], _ = http_series(host, port, token, "/snapshot", args.samples,
                                                               {"Accept-Encoding": "gzip", "X-PBL6-Grid-Have": have})
            except ValueError:
                pass
        print("[4/6] Bridge /metrics...", file=sys.stderr)
        _, metrics = http_series(host, port, token, "/metrics", 1)
        if metrics:
            try:
                report["bridge_metrics"] = json.loads(metrics)
            except ValueError:
                report["bridge_metrics"] = {"error": "unparseable (older bridge without /metrics?)"}
    else:
        report["http"] = "skipped: PBL6_JETSON_BRIDGE_TOKEN missing in .env"
    print("[6/6] Local backend /api/health...", file=sys.stderr)
    backend = args.backend or f"http://127.0.0.1:{env.get('BACKEND_PORT', '8000')}"
    b = urlsplit(backend)
    try:
        conn = HTTPConnection(b.hostname, b.port or 80, timeout=3)
        conn.request("GET", "/api/health")
        report["backend"] = json.loads(conn.getresponse().read())
        conn.close()
    except Exception as error:  # noqa: BLE001
        report["backend"] = {"error": type(error).__name__}
    report["verdict"], report["notes"] = verdict(report)
    out_dir = ROOT / "diag_reports"
    out_dir.mkdir(exist_ok=True)
    path = out_dir / f"link_{datetime.now():%Y%m%d_%H%M%S}.json"
    path.write_text(json.dumps(report, indent=1))
    print(json.dumps({k: report[k] for k in ("verdict", "notes", "icmp", "tcp") if k in report}, indent=1))
    for key in ("http_health", "http_snapshot_legacy", "http_snapshot_delta"):
        if key in report:
            print(key, json.dumps(report[key]))
    print(f"Full report: {path}")


if __name__ == "__main__":
    main()
