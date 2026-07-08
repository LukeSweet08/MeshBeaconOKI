#!/usr/bin/env python3
"""
traffic_broadcast.py - Dayton / ODOT OHGO traffic alerts to MeshCore.

Requires:
    pip install requests meshcore

Uses:
    traffic.keys
    meshcore.keys
"""

import asyncio
import argparse
import sys
import os
import math
import re
from datetime import datetime
from pathlib import Path

try:
    import requests
except ImportError:
    print("Missing dependency. Run: pip install requests", file=sys.stderr)
    sys.exit(1)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshcore_send import CHANNELS, MAX_MSG_LEN, connect, resolve_channel_index
from meshcore import EventType


DEFAULT_KEYS_FILE = Path(__file__).parent / "traffic.keys"
DEFAULT_CHANNEL = "traffic"
DEFAULT_DELAY = 5.0
DEFAULT_COUNT = 8

OHGO_BASE = "https://publicapi.ohgo.com/api/v1"

ENDPOINTS = [
    ("incident", "incidents"),
    ("slowdown", "dangerous-slowdowns"),
    ("delay", "travel-delays"),
    ("work", "construction"),
]


def load_config(keys_path: Path) -> dict:
    config = {
        "api_key": "",
        "area": "Dayton",
        "lat": 39.7589,
        "lon": -84.1916,
        "radius_miles": 35.0,
    }

    if not keys_path.exists():
        print(f"WARNING: Config file not found: {keys_path}", file=sys.stderr)
        print("Using Dayton defaults, but you still need OHGO_API_KEY.", file=sys.stderr)
        return config

    with open(keys_path, "r") as f:
        for ln, raw in enumerate(f, 1):
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue

            key, _, val = line.partition("=")
            key, val = key.strip().upper(), val.strip()

            if key == "OHGO_API_KEY":
                config["api_key"] = val
            elif key == "AREA":
                config["area"] = val
            elif key == "LAT":
                config["lat"] = float(val)
            elif key == "LON":
                config["lon"] = float(val)
            elif key == "RADIUS_MILES":
                config["radius_miles"] = float(val)
            else:
                print(f"Unknown key line {ln}: {key}", file=sys.stderr)

    return config


def clean_text(s: str) -> str:
    s = str(s or "")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def shorten(s: str, max_len: int) -> str:
    s = clean_text(s)
    if len(s) <= max_len:
        return s
    return s[:max_len - 1].rstrip() + "…"


def now_stamp() -> str:
    return datetime.now().strftime("%I:%M %p").lstrip("0")


def haversine_miles(lat1, lon1, lat2, lon2) -> float:
    r = 3958.8
    p1 = math.radians(lat1)
    p2 = math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)

    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def extract_items(payload):
    if isinstance(payload, list):
        return payload

    if not isinstance(payload, dict):
        return []

    for key in ("results", "Results", "items", "Items", "data", "Data", "value", "Value"):
        val = payload.get(key)
        if isinstance(val, list):
            return val

    for val in payload.values():
        if isinstance(val, list) and val and isinstance(val[0], dict):
            return val

    return []


def ohgo_get(resource: str, api_key: str) -> list[dict]:
    url = f"{OHGO_BASE}/{resource}"

    headers = {
        "Accept": "application/json",
        "Authorization": f"APIKEY {api_key}",
    }

    params = {
        "api-key": api_key,
    }

    r = requests.get(url, headers=headers, params=params, timeout=15)

    print(f"GET {resource}: HTTP {r.status_code}")

    if r.status_code == 204:
        return []

    r.raise_for_status()

    try:
        payload = r.json()
    except Exception:
        print(f"Non-JSON response from {resource}: {r.text[:200]}", file=sys.stderr)
        return []

    return extract_items(payload)


def item_lat_lon(item: dict):
    lat = item.get("Latitude") or item.get("latitude") or item.get("lat")
    lon = item.get("Longitude") or item.get("longitude") or item.get("lon") or item.get("lng")

    try:
        return float(lat), float(lon)
    except (TypeError, ValueError):
        return None, None


def item_route(item: dict) -> str:
    return clean_text(
        item.get("RouteName")
        or item.get("routeName")
        or item.get("Route")
        or item.get("route")
        or ""
    )


def item_location(item: dict) -> str:
    return clean_text(item.get("Location") or item.get("location") or "")


def item_description(item: dict) -> str:
    return clean_text(item.get("Description") or item.get("description") or "")


def item_direction(item: dict) -> str:
    return clean_text(item.get("Direction") or item.get("direction") or "")


def normalize_direction(direction: str) -> str:
    d = clean_text(direction).lower()

    mapping = {
        "n": "North",
        "north": "North",
        "s": "South",
        "south": "South",
        "e": "East",
        "east": "East",
        "w": "West",
        "west": "West",
    }

    return mapping.get(d, clean_text(direction))


def get_delay_minutes(item: dict):
    val = item.get("DelayTime") or item.get("delayTime")
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def get_speed(item: dict):
    cur = item.get("CurrentAvgSpeed") or item.get("currentAvgSpeed")
    norm = item.get("NormalAvgSpeed") or item.get("normalAvgSpeed")

    try:
        cur = float(cur)
    except (TypeError, ValueError):
        cur = None

    try:
        norm = float(norm)
    except (TypeError, ValueError):
        norm = None

    return cur, norm


def classify_prefix(kind: str) -> str:
    if kind == "incident":
        return "🚨"
    if kind == "slowdown":
        return "⚠️"
    if kind == "delay":
        return "🐢"
    if kind == "work":
        return "🚧"
    return "🚗"


def format_traffic_item(kind: str, item: dict, distance: float) -> str:
    icon = classify_prefix(kind)

    route = item_route(item)
    direction = normalize_direction(item_direction(item))
    loc = item_location(item)
    desc = item_description(item)

    road = route or loc or "Road"

    # Avoid "SR-123 South S" or "SR-123 North N"
    if direction and direction.lower() not in road.lower():
        road = f"{road} {direction}"

    if kind == "delay":
        delay = get_delay_minutes(item)
        cur, norm = get_speed(item)

        bits = []
        if delay is not None:
            bits.append(f"{delay:.0f}m delay")
        if cur is not None:
            bits.append(f"{cur:.0f}mph")

        detail = ", ".join(bits) if bits else desc
        msg = f"{icon} {road}: {detail}"

    elif kind == "work":
        status = clean_text(item.get("Status") or item.get("status") or "")
        detail = status or desc or "construction"
        msg = f"{icon} {road}: {detail}"

    else:
        detail = desc or loc
        msg = f"{icon} {road}: {detail}"

    msg = f"{msg} ({distance:.0f}mi)"
    return shorten(msg, MAX_MSG_LEN)


def dedupe_key(message: str) -> str:
    """
    Normalize alerts so north/south versions of the same both-directions alert
    do not get sent twice.
    """
    msg = message.lower()

    # Remove emoji/prefix-ish characters by keeping normal comparison loose.
    msg = re.sub(r"[^\w\s:.,()/-]", "", msg)

    # Remove directional words/letters.
    msg = re.sub(r"\b(north|south|east|west|n|s|e|w)\b", "", msg)

    # Remove extra spaces.
    msg = re.sub(r"\s+", " ", msg).strip()

    return msg


def fetch_area_traffic(config: dict, include_work: bool, count: int) -> list[str]:
    api_key = config["api_key"]
    center_lat = config["lat"]
    center_lon = config["lon"]
    radius = config["radius_miles"]

    found = []

    endpoints = ENDPOINTS if include_work else [e for e in ENDPOINTS if e[0] != "work"]

    for kind, resource in endpoints:
        try:
            items = ohgo_get(resource, api_key)
        except Exception as e:
            print(f"{resource} failed: {e}", file=sys.stderr)
            continue

        for item in items:
            lat, lon = item_lat_lon(item)
            if lat is None or lon is None:
                continue

            dist = haversine_miles(center_lat, center_lon, lat, lon)
            if dist > radius:
                continue

            found.append({
                "kind": kind,
                "distance": dist,
                "message": format_traffic_item(kind, item, dist),
            })

    priority = {
        "incident": 0,
        "slowdown": 1,
        "delay": 2,
        "work": 3,
    }

    found.sort(key=lambda x: (priority.get(x["kind"], 9), x["distance"]))

    messages = []
    seen = set()

    for f in found:
        key = dedupe_key(f["message"])

        if key in seen:
            continue

        seen.add(key)
        messages.append(f["message"])

        if len(messages) >= count:
            break

    return messages


def bundle_messages(messages: list[str], max_len: int = MAX_MSG_LEN) -> list[str]:
    bundles = []
    current = ""

    for msg in messages:
        msg = msg.strip()
        if not msg:
            continue

        if not current:
            current = msg
        elif len(current) + 1 + len(msg) <= max_len:
            current += "\n" + msg
        else:
            bundles.append(current)
            current = msg

    if current:
        bundles.append(current)

    return bundles


async def broadcast(config: dict, channel_key: str, count: int,
                    dry_run: bool, delay: float, include_work: bool):

    print(f"\n{'=' * 56}")
    print("  MeshCore Dayton Traffic Broadcast  (OHGO / ODOT)")
    print(f"  {datetime.now().strftime('%Y-%m-%d %I:%M %p').lstrip('0')}")
    print(f"  Area    : {config['area']}")
    print(f"  Radius  : {config['radius_miles']:.0f} mi")
    print(f"  Channel : {channel_key.upper()}")
    print(f"  Count   : {count}")
    print(f"  Dry run : {dry_run}")
    print(f"{'=' * 56}\n")

    messages = fetch_area_traffic(config, include_work=include_work, count=count)

    if not messages:
        messages = [
            f"🚗 {config['area']} Traffic {now_stamp()}\n"
            f"No major ODOT issues within {config['radius_miles']:.0f}mi"
        ]
    else:
        messages.insert(0, f"🚗 {config['area']} Traffic {now_stamp()}")

    tx_messages = bundle_messages(messages)

    for msg in tx_messages:
        print("----")
        print(msg)

    print(f"\n{len(tx_messages)} MeshCore message(s) ready.\n")

    if dry_run:
        print("-- Dry run complete, nothing transmitted --")
        return

    if channel_key not in CHANNELS:
        print(f"Unknown channel '{channel_key}'. Available: {', '.join(CHANNELS)}", file=sys.stderr)
        sys.exit(1)

    print("Connecting to radio...")
    mc = await connect()

    try:
        desired = CHANNELS[channel_key]
        idx = await resolve_channel_index(mc, desired)

        if idx is None:
            print(f"Could not find channel '{desired['name']}' on device.", file=sys.stderr)
            sys.exit(1)

        print(f"Resolved '{channel_key}' → slot {idx}\n")

        for i, msg in enumerate(tx_messages):
            print(f"[{i + 1}/{len(tx_messages)}]")
            print(msg)

            result = await mc.commands.send_chan_msg(idx, msg)

            if result.type == EventType.ERROR:
                print(f"  ✗ Error: {result.payload}", file=sys.stderr)
            else:
                print("  ✓ Sent")

            if i < len(tx_messages) - 1:
                await asyncio.sleep(delay)

    finally:
        await mc.disconnect()


def main():
    p = argparse.ArgumentParser(description="Broadcast Dayton-area OHGO traffic to MeshCore")

    p.add_argument("--channel", "-c", default=DEFAULT_CHANNEL, choices=list(CHANNELS.keys()) or None)
    p.add_argument("--keys", "-k", type=Path, default=DEFAULT_KEYS_FILE)
    p.add_argument("--count", type=int, default=DEFAULT_COUNT)
    p.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    p.add_argument("--include-work", action="store_true", help="Include construction/work-zone items")
    p.add_argument("--dry-run", action="store_true")

    args = p.parse_args()
    config = load_config(args.keys)

    if not config["api_key"]:
        print(
            f"ERROR: OHGO_API_KEY not configured. Edit {args.keys}.",
            file=sys.stderr,
        )
        sys.exit(1)

    asyncio.run(broadcast(
        config=config,
        channel_key=args.channel,
        count=args.count,
        dry_run=args.dry_run,
        delay=args.delay,
        include_work=args.include_work,
    ))


if __name__ == "__main__":
    main()