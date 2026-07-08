#!/usr/bin/env python3
"""
potatomesh_broadcast.py - Robust Dayton PotatoMesh stats broadcast for MeshCore.

Usage:
  python potatomesh_broadcast.py --dry-run
  python potatomesh_broadcast.py --channel public
"""

import asyncio
import argparse
import sys
import os
import re
from datetime import datetime, timezone
from collections import Counter

try:
    import requests
except ImportError:
    print("Missing dependency. Run: pip install requests", file=sys.stderr)
    sys.exit(1)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshcore_send import CHANNELS, connect, resolve_channel_index
from meshcore import EventType


DEFAULT_BASE_URL = "https://potato.w8oof.net"
DEFAULT_CHANNEL = "public"
DEFAULT_DELAY = 5.0
MAX_PACKET_BYTES = 123


def clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def clean_text_preserve_newlines(s: str) -> str:
    s = str(s or "")
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\n+", "\n", s)
    return s.strip()


def utf8_len(s: str) -> int:
    return len(str(s).encode("utf-8"))


def truncate_utf8(s: str, max_bytes: int, suffix: str = "...", preserve_newlines: bool = False) -> str:
    s = clean_text_preserve_newlines(s) if preserve_newlines else clean_text(s)
    if utf8_len(s) <= max_bytes:
        return s

    budget = max(0, max_bytes - utf8_len(suffix))
    out = ""

    for ch in s:
        if utf8_len(out + ch) > budget:
            break
        out += ch

    return out.rstrip() + suffix


def get_json(base_url: str, path: str, params: dict | None = None):
    url = base_url.rstrip("/") + path
    r = requests.get(url, params=params or {}, timeout=15)
    r.raise_for_status()
    return r.json()


def as_list(data):
    if isinstance(data, list):
        return data

    if isinstance(data, dict):
        for key in ("nodes", "messages", "telemetry", "positions", "neighbors", "traces", "ingestors", "data", "results"):
            if isinstance(data.get(key), list):
                return data[key]

    return []


def pick(d: dict, *keys):
    for key in keys:
        if key in d and d[key] not in (None, ""):
            return d[key]
    return None


def pick_nested(d: dict, *keys):
    for key in keys:
        if "." in key:
            cur = d
            ok = True
            for part in key.split("."):
                if isinstance(cur, dict) and part in cur:
                    cur = cur[part]
                else:
                    ok = False
                    break
            if ok and cur not in (None, ""):
                return cur
        else:
            val = pick(d, key)
            if val not in (None, ""):
                return val
    return None


def parse_time(value):
    if not value:
        return None

    if isinstance(value, (int, float)):
        if value > 10_000_000_000:
            value = value / 1000
        return datetime.fromtimestamp(value, tz=timezone.utc)

    if isinstance(value, str):
        v = value.strip()

        if re.fullmatch(r"\d+(\.\d+)?", v):
            return parse_time(float(v))

        try:
            return datetime.fromisoformat(v.replace("Z", "+00:00"))
        except Exception:
            return None

    return None


def best_time(item: dict):
    return parse_time(pick_nested(
        item,
        "last_seen", "lastSeen", "last_heard", "lastHeard",
        "updated_at", "updatedAt", "timestamp", "time",
        "created_at", "createdAt", "rx_time", "rxTime",
    ))


def age_seconds(item: dict):
    dt = best_time(item)
    if not dt:
        return None

    return (datetime.now(timezone.utc) - dt.astimezone(timezone.utc)).total_seconds()


def active_counts(nodes: list[dict]) -> dict:
    counts = {"1h": 0, "24h": 0, "7d": 0, "30d": 0}

    for node in nodes:
        age = age_seconds(node)
        if age is None or age < 0:
            continue

        if age <= 3600:
            counts["1h"] += 1
        if age <= 86400:
            counts["24h"] += 1
        if age <= 604800:
            counts["7d"] += 1
        if age <= 2592000:
            counts["30d"] += 1

    return counts


def recent_count(items: list[dict], seconds: int) -> int:
    total = 0

    for item in items:
        age = age_seconds(item)
        if age is not None and 0 <= age <= seconds:
            total += 1

    return total


def node_name(node: dict) -> str:
    return clean_text(pick_nested(
        node,
        "short_name", "shortName", "short", "long_name", "longName",
        "name", "node_name", "nodeName", "id", "node_id", "nodeId",
    ) or "unknown")


def get_float(item: dict, *keys):
    val = pick_nested(item, *keys)
    if val is None:
        return None

    try:
        return float(str(val).replace("%", "").strip())
    except Exception:
        return None


def get_role(node: dict) -> str:
    return clean_text(pick_nested(node, "role", "user.role", "node_role", "nodeRole") or "unknown")


def get_hw(node: dict) -> str:
    return clean_text(pick_nested(node, "hw_model", "hwModel", "hardware", "hardware_model", "hardwareModel") or "unknown")


def get_position_id(item: dict):
    return pick_nested(item, "node_id", "nodeId", "from", "id", "node")


def has_position(item: dict) -> bool:
    lat = get_float(item, "latitude", "lat", "position.latitude", "position.lat")
    lon = get_float(item, "longitude", "lon", "lng", "position.longitude", "position.lon", "position.lng")
    return lat is not None and lon is not None


def avg(vals: list[float]) -> float | None:
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    return sum(vals) / len(vals)


def fmt_pct(v):
    if v is None:
        return "?"
    return f"{v:.1f}%"


def fmt_num(v, suffix=""):
    if v is None:
        return "?"
    if abs(v) >= 100:
        return f"{v:.0f}{suffix}"
    return f"{v:.1f}{suffix}"


def top_counter(counter: Counter, n: int = 2) -> str:
    parts = []
    for name, count in counter.most_common(n):
        if not name or name == "unknown":
            continue
        parts.append(f"{name}:{count}")
    return " ".join(parts) if parts else "n/a"


def fetch_all(base_url: str) -> dict:
    endpoints = {}

    for name, path, params in [
        ("nodes", "/api/nodes", {"limit": 500}),
        ("messages", "/api/messages", {"limit": 500, "encrypted": "false", "since": 0}),
        ("telemetry", "/api/telemetry", {"limit": 500}),
        ("positions", "/api/positions", {"limit": 500}),
        ("neighbors", "/api/neighbors", {"limit": 500}),
        ("traces", "/api/traces", {"limit": 500}),
        ("ingestors", "/api/ingestors", {}),
    ]:
        try:
            endpoints[name] = as_list(get_json(base_url, path, params))
        except Exception as e:
            print(f"Warning: {name} fetch failed: {e}", file=sys.stderr)
            endpoints[name] = []

    try:
        version_raw = get_json(base_url, "/version")
        if isinstance(version_raw, dict):
            endpoints["version"] = clean_text(version_raw.get("version") or version_raw.get("tag") or "")
        else:
            endpoints["version"] = clean_text(version_raw)
    except Exception:
        endpoints["version"] = ""

    return endpoints


def compute_stats(data: dict) -> dict:
    nodes = data["nodes"]
    messages = data["messages"]
    telemetry = data["telemetry"]
    positions = data["positions"]
    neighbors = data["neighbors"]
    traces = data["traces"]
    ingestors = data["ingestors"]

    active = active_counts(nodes)

    role_counts = Counter(get_role(n) for n in nodes)
    hw_counts = Counter(get_hw(n) for n in nodes)

    batteries = []
    voltages = []
    chan_utils = []
    air_utils = []
    temps = []
    humidities = []
    pressures = []
    low_batt_names = []

    for item in nodes + telemetry:
        batt = get_float(item, "battery", "battery_level", "batteryLevel", "battery_percent", "batteryPercent")
        volt = get_float(item, "voltage", "battery_voltage", "batteryVoltage")
        chan = get_float(item, "channel_utilization", "channelUtilization", "channel_util", "channelUtil")
        air = get_float(item, "air_util_tx", "airUtilTx", "air_utilization_tx", "airUtilizationTx")
        temp = get_float(item, "temperature", "temp")
        hum = get_float(item, "humidity")
        press = get_float(item, "pressure")

        if batt is not None:
            batteries.append(batt)
            if 0 <= batt <= 25:
                low_batt_names.append(node_name(item))
        if volt is not None:
            voltages.append(volt)
        if chan is not None:
            chan_utils.append(chan)
        if air is not None:
            air_utils.append(air)
        if temp is not None:
            temps.append(temp)
        if hum is not None:
            humidities.append(hum)
        if press is not None:
            pressures.append(press)

    gps_node_ids = set()
    for item in nodes + positions:
        if has_position(item):
            gps_node_ids.add(str(get_position_id(item) or node_name(item)))

    recent_nodes = sorted(
        [n for n in nodes if (age_seconds(n) is not None and 0 <= age_seconds(n) <= 3600)],
        key=lambda n: age_seconds(n) or 999999,
    )

    return {
        "version": data["version"],
        "nodes_total": len(nodes),
        "active_1h": active["1h"],
        "active_24h": active["24h"],
        "active_7d": active["7d"],
        "active_30d": active["30d"],

        "msgs_total": len(messages),
        "msgs_1h": recent_count(messages, 3600),
        "msgs_24h": recent_count(messages, 86400),

        "telemetry_total": len(telemetry),
        "gps_nodes": len(gps_node_ids),
        "positions_total": len(positions),
        "neighbors_total": len(neighbors),
        "traces_total": len(traces),
        "ingestors_total": len(ingestors),

        "roles": role_counts,
        "hardware": hw_counts,

        "battery_avg": avg(batteries),
        "voltage_avg": avg(voltages),
        "low_batt_count": len(set(low_batt_names)),
        "low_batt_names": list(dict.fromkeys(low_batt_names))[:3],

        "chan_avg": avg(chan_utils),
        "chan_max": max(chan_utils) if chan_utils else None,
        "air_avg": avg(air_utils),
        "air_max": max(air_utils) if air_utils else None,

        "temp_avg": avg(temps),
        "humidity_avg": avg(humidities),
        "pressure_avg": avg(pressures),

        "recent_names": [node_name(n) for n in recent_nodes[:5]],
    }


def build_packets(stats: dict) -> list[str]:
    stamp = datetime.now().strftime("%I:%M %p").lstrip("0")
    lines = [
        f"🥔 Dayton PotatoMesh {stamp}",
        f"📡 Nodes: {stats['nodes_total']} total",
        f"🟢 Active: {stats['active_1h']}h/{stats['active_24h']}d/{stats['active_7d']}w/{stats['active_30d']}m",
        f"💬 Msgs: {stats['msgs_1h']}h/{stats['msgs_24h']}d/{stats['msgs_total']} recent",
        f"📍 GPS: {stats['gps_nodes']} nodes / {stats['positions_total']} pos",
        f"🔁 Links: {stats['neighbors_total']} nbr / {stats['traces_total']} traces",
        f"📟 Roles: {top_counter(stats['roles'], 3)}",
        f"🧰 HW: {top_counter(stats['hardware'], 2)}",
    ]

    if stats["battery_avg"] is not None or stats["voltage_avg"] is not None:
        lines.append(f"🔋 Batt avg: {fmt_num(stats['battery_avg'], '%')}  V:{fmt_num(stats['voltage_avg'])}")

    if stats["low_batt_count"]:
        names = ", ".join(stats["low_batt_names"])
        lines.append(truncate_utf8(f"🪫 Low batt: {stats['low_batt_count']} {names}", 95))

    if stats["chan_avg"] is not None or stats["air_avg"] is not None:
        lines.append(f"📶 Util avg/max: Ch {fmt_pct(stats['chan_avg'])}/{fmt_pct(stats['chan_max'])}")

    if stats["air_avg"] is not None:
        lines.append(f"📡 Air avg/max: {fmt_pct(stats['air_avg'])}/{fmt_pct(stats['air_max'])}")

    env_parts = []
    if stats["temp_avg"] is not None:
        env_parts.append(f"🌡️{fmt_num(stats['temp_avg'], '°')}")
    if stats["humidity_avg"] is not None:
        env_parts.append(f"💧{fmt_num(stats['humidity_avg'], '%')}")
    if stats["pressure_avg"] is not None:
        env_parts.append(f"🧭{fmt_num(stats['pressure_avg'])}")

    if env_parts:
        lines.append(" ".join(env_parts))

    if stats["recent_names"]:
        lines.append(truncate_utf8("🟢 Recent: " + ", ".join(stats["recent_names"]), 95))

    if stats["ingestors_total"]:
        lines.append(f"🌐 Ingestors: {stats['ingestors_total']}")

    if stats["version"]:
        lines.append(f"⚙️ v{stats['version']}")

    return bundle_lines(lines)


def bundle_lines(lines: list[str], max_bytes: int = MAX_PACKET_BYTES, max_lines: int = 4) -> list[str]:
    packets = []
    current = []
    current_size = 0

    for raw in lines:
        line = truncate_utf8(raw, max_bytes)
        line_size = utf8_len(line)
        new_size = current_size + (1 if current else 0) + line_size

        if current and (new_size > max_bytes or len(current) >= max_lines):
            packets.append(truncate_utf8("\n".join(current), max_bytes, preserve_newlines=True))
            current = [line]
            current_size = line_size
        else:
            if current:
                current_size += 1
            current.append(line)
            current_size += line_size

    if current:
        packets.append(truncate_utf8("\n".join(current), max_bytes, preserve_newlines=True))

    return packets


def resolve_desired_channel(channel_key: str) -> dict:
    key = clean_text(channel_key).lower().replace(" ", "").replace("-", "")

    if key == "public":
        return {"name": "Public"}

    if key not in CHANNELS:
        print(f"Unknown channel '{channel_key}'. Available: public, {', '.join(CHANNELS)}", file=sys.stderr)
        sys.exit(1)

    return CHANNELS[key]


async def broadcast(base_url: str, channel_key: str, dry_run: bool, delay: float):
    print(f"\n{'=' * 56}")
    print("  🥔 MeshCore PotatoMesh Stats Broadcast")
    print(f"  Server  : {base_url}")
    print(f"  Channel : {channel_key.upper()}")
    print(f"  Dry run : {dry_run}")
    print(f"{'=' * 56}\n")

    data = fetch_all(base_url)
    stats = compute_stats(data)
    packets = build_packets(stats)

    for packet in packets:
        print("----")
        print(packet)

    print(f"\n{len(packets)} MeshCore message(s) ready.\n")

    if dry_run:
        print("-- Dry run complete, nothing transmitted --")
        return

    mc = await connect()

    try:
        desired = resolve_desired_channel(channel_key)
        idx = await resolve_channel_index(mc, desired)

        if idx is None:
            print(f"Could not find channel '{desired.get('name', channel_key)}' on device.", file=sys.stderr)
            sys.exit(1)

        print(f"Resolved '{channel_key}' → slot {idx}\n")

        for i, packet in enumerate(packets):
            packet = truncate_utf8(packet, MAX_PACKET_BYTES, preserve_newlines=True)

            print(f"[{i + 1}/{len(packets)}]")
            print(packet)

            res = await mc.commands.send_chan_msg(idx, packet)

            if res.type == EventType.ERROR:
                print(f"  ✗ Error: {res.payload}", file=sys.stderr)
            else:
                print("  ✓ Sent")

            if i < len(packets) - 1:
                await asyncio.sleep(delay)

    finally:
        await mc.disconnect()


def main():
    p = argparse.ArgumentParser(description="Broadcast PotatoMesh dashboard stats to MeshCore")

    p.add_argument("--base-url", default=DEFAULT_BASE_URL)
    p.add_argument("--channel", "-c", default=DEFAULT_CHANNEL)
    p.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    p.add_argument("--dry-run", action="store_true")

    args = p.parse_args()

    asyncio.run(broadcast(
        base_url=args.base_url,
        channel_key=args.channel,
        dry_run=args.dry_run,
        delay=args.delay,
    ))


if __name__ == "__main__":
    main()