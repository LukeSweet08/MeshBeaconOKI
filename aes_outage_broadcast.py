#!/usr/bin/env python3
"""
aes_outage_broadcast.py

Montgomery County / AES Ohio outage summary → MeshCore

Requires:
    pip install requests meshcore
"""

import asyncio
import argparse
import sys
import os
import re
from datetime import datetime

try:
    import requests
except ImportError:
    print("Missing dependency. Run: pip install requests", file=sys.stderr)
    sys.exit(1)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshcore_send import CHANNELS, MAX_MSG_LEN, connect, resolve_channel_index
from meshcore import EventType


URL = "https://poweroutage.us/area/county/408"

DEFAULT_CHANNEL = "power"
DEFAULT_DELAY = 3.0


def now_stamp() -> str:
    return datetime.now().strftime("%I:%M %p").replace(" 0", " ")


def clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def fetch_outage_page() -> str:
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    }

    r = requests.get(URL, headers=headers, timeout=15)
    r.raise_for_status()
    return r.text


def find_aes_summary(html: str) -> dict | None:
    text = clean_text(html)

    # Try to find the AES Ohio row from the rendered page text.
    patterns = [
        r"AES Ohio Updated .*? ([0-9,]+) Customers Out ([0-9,]+) Customers Tracked ([0-9.]+)% Outage Percent",
        r"AES Ohio.*?([0-9,]+)\s+Customers Out.*?([0-9,]+)\s+Customers Tracked.*?([0-9.]+)%",
    ]

    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            return {
                "customers_out": m.group(1),
                "customers_tracked": m.group(2),
                "percent": m.group(3),
            }

    return None


def find_county_summary(html: str) -> dict | None:
    text = clean_text(html)

    out = re.search(r"Customers Out\s*([0-9,]+)", text, re.IGNORECASE)
    tracked = re.search(r"Customers Tracked\s*([0-9,]+)", text, re.IGNORECASE)
    pct = re.search(r"Outage Percent\s*([0-9.]+)%", text, re.IGNORECASE)

    if out or tracked or pct:
        return {
            "customers_out": out.group(1) if out else "--",
            "customers_tracked": tracked.group(1) if tracked else "--",
            "percent": pct.group(1) if pct else "--",
        }

    return None


def build_messages(html: str) -> list[str]:
    aes = find_aes_summary(html)
    county = find_county_summary(html)

    if aes:
        out = aes["customers_out"]
        tracked = aes["customers_tracked"]
        pct = aes["percent"]

        if out in ("0", "0.0"):
            return [
                f"⚡ AES Dayton {now_stamp()}",
                "No AES outages reported",
            ]

        severity = ""
        try:
            p = float(pct)
            if p >= 10:
                severity = " 🚨 Major"
            elif p >= 2:
                severity = " ⚠️ Elevated"
        except ValueError:
            pass

        return [
            f"⚡ AES Dayton {now_stamp()}{severity}",
            f"{out} out / {tracked}",
            f"{pct}% affected",
        ]

    if county:
        return [
            f"⚡ Montgomery Power {now_stamp()}",
            f"{county['customers_out']} out / {county['customers_tracked']}",
            f"{county['percent']}% affected",
            "AES row not found",
        ]

    return [
        f"⚡ AES Dayton {now_stamp()}",
        "Outage data not found",
    ]


def bundle_lines(lines: list[str], max_len: int = MAX_MSG_LEN) -> list[str]:
    packets = []
    current = ""

    for line in lines:
        line = clean_text(line)
        if not line:
            continue

        if not current:
            current = line
        elif len(current) + 1 + len(line) <= max_len:
            current += "\n" + line
        else:
            packets.append(current[:max_len])
            current = line

    if current:
        packets.append(current[:max_len])

    return packets


async def send_messages(channel_key: str, packets: list[str], delay: float):
    if channel_key not in CHANNELS:
        print(
            f"Unknown channel '{channel_key}'. Available: {', '.join(CHANNELS)}",
            file=sys.stderr,
        )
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

        for i, packet in enumerate(packets):
            print(f"[{i + 1}/{len(packets)}]")
            print(packet)

            result = await mc.commands.send_chan_msg(idx, packet)

            if result.type == EventType.ERROR:
                print(f"  ✗ Error: {result.payload}", file=sys.stderr)
            else:
                print("  ✓ Sent")

            if i < len(packets) - 1:
                await asyncio.sleep(delay)

    finally:
        await mc.disconnect()


async def broadcast(channel_key: str, dry_run: bool, delay: float):
    print(f"\n{'=' * 56}")
    print("  MeshCore AES Outage Broadcast")
    print(f"  {datetime.now().strftime('%Y-%m-%d %I:%M %p').replace(' 0', ' ')}")
    print(f"  Source  : {URL}")
    print(f"  Channel : {channel_key.upper()}")
    print(f"  Dry run : {dry_run}")
    print(f"{'=' * 56}\n")

    try:
        html = fetch_outage_page()
    except Exception as e:
        print(f"Failed to fetch outage page: {e}", file=sys.stderr)
        sys.exit(1)

    lines = build_messages(html)
    packets = bundle_lines(lines)

    for packet in packets:
        print("----")
        print(packet)

    print(f"\n{len(packets)} MeshCore message(s) ready.\n")

    if dry_run:
        print("-- Dry run complete, nothing transmitted --")
        return

    await send_messages(channel_key, packets, delay)


def main():
    p = argparse.ArgumentParser(description="Broadcast AES Ohio outage status to MeshCore")
    p.add_argument("--channel", "-c", default=DEFAULT_CHANNEL, choices=list(CHANNELS.keys()) or None)
    p.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    p.add_argument("--dry-run", action="store_true")

    args = p.parse_args()

    asyncio.run(broadcast(
        channel_key=args.channel,
        dry_run=args.dry_run,
        delay=args.delay,
    ))


if __name__ == "__main__":
    main()