#!/usr/bin/env python3
"""
hamvention_schedule_broadcast.py - Compact Dayton Hamvention schedule broadcast for MeshCore.

Sends schedule info only, formatted as 3-4 readable MeshCore transmissions.

Usage:
  python hamvention_schedule_broadcast.py --dry-run
  python hamvention_schedule_broadcast.py --channel public
  python hamvention_schedule_broadcast.py --day fri --dry-run
  python hamvention_schedule_broadcast.py --day sat
  python hamvention_schedule_broadcast.py --day sun
"""

import argparse
import asyncio
import os
import re
import sys
from datetime import datetime, date
from zoneinfo import ZoneInfo

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from meshcore_send import CHANNELS, connect, resolve_channel_index
from meshcore import EventType


DEFAULT_CHANNEL = "public"
DEFAULT_DELAY = 5.0

# Bumped up because your client is clearly displaying more than 123 bytes.
# Lower this if your device/network starts truncating again.
MAX_PACKET_BYTES = 210

TZ = ZoneInfo("America/New_York")

FAIRGROUNDS = "Greene County Fairgrounds / Expo Center"
FAIRGROUNDS_ADDR = "120 Fairground Rd, Xenia, OH 45385"

EXAM_LOCATION = "Memorial United Presbyterian Church"
EXAM_ADDR = "343 W Ankeney Mill Rd, Xenia, OH"

SCHEDULE = {
    "fri": [
        {
            "time": "9:15",
            "title": "HamSCI Forum / RFI / Elecraft K4 / TAPR",
            "location": "Forum Stage / Expo Center",
        },
        {
            "time": "11:00",
            "title": "Portable Antenna Forum + high-altitude radio",
            "location": "Forum Stage / Expo Center",
        },
        {
            "time": "12:30",
            "title": "SOTA + CW journeys",
            "location": "Forum Stage / Expo Center",
        },
        {
            "time": "2:00",
            "title": "Antenna Forum + FreeDV RADE",
            "location": "Forum Stage / Expo Center",
        },
        {
            "time": "3:00",
            "title": "Linux + Ham Law + Hackers in Ham Radio",
            "location": "Forum Stage / Expo Center",
        },
        {
            "time": "10-2",
            "title": "Free license exams",
            "location": EXAM_LOCATION,
            "address": EXAM_ADDR,
        },
        {
            "time": "Show hrs",
            "title": "W8BI Special Event Station",
            "location": "Tesla Building E2, spaces 2706/2707",
        },
    ],
    "sat": [
        {
            "time": "All day",
            "title": "Forums, flea market, indoor exhibits, vendor demos",
            "location": FAIRGROUNDS,
        },
        {
            "time": "10-2",
            "title": "Free license exams",
            "location": EXAM_LOCATION,
            "address": EXAM_ADDR,
        },
        {
            "time": "12-1",
            "title": "Youth Social Hour",
            "location": "YOTA booth 4303",
        },
        {
            "time": "Show hrs",
            "title": "W8BI Special Event Station",
            "location": "Tesla Building E2, spaces 2706/2707",
        },
    ],
    "sun": [
        {
            "time": "9-1",
            "title": "Final show day, exhibits + flea market close early",
            "location": FAIRGROUNDS,
        },
        {
            "time": "AM",
            "title": "Last-chance deals + quick booth visits",
            "location": FAIRGROUNDS,
        },
        {
            "time": "No exams",
            "title": "License testing was Fri/Sat only",
            "location": EXAM_LOCATION,
        },
        {
            "time": "Show hrs",
            "title": "W8BI Special Event Station until close",
            "location": "Tesla Building E2, spaces 2706/2707",
        },
    ],
}


def clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def clean_text_preserve_newlines(s: str) -> str:
    s = str(s or "")
    s = re.sub(r"[ \t\r\f\v]+", " ", s)
    s = re.sub(r"\n+", "\n", s)
    return s.strip()


def utf8_len(s: str) -> int:
    return len(str(s).encode("utf-8"))


def truncate_utf8(
    s: str,
    max_bytes: int,
    suffix: str = "...",
    preserve_newlines: bool = False,
) -> str:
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


def current_event_day() -> str:
    today = datetime.now(TZ).date()

    mapping = {
        date(2026, 5, 15): "fri",
        date(2026, 5, 16): "sat",
        date(2026, 5, 17): "sun",
    }

    return mapping.get(today, "fri")


def event_line(item: dict) -> str:
    return f"{item['time']}: {item['title']}"


def location_line(item: dict) -> str:
    loc = item.get("location")
    addr = item.get("address")

    if loc and addr:
        return f"Location: {loc}, {addr}"

    if loc:
        return f"Location: {loc}"

    return ""


def make_packet(lines: list[str]) -> str:
    return truncate_utf8(
        "\n".join(lines),
        MAX_PACKET_BYTES,
        preserve_newlines=True,
    )


def build_schedule_packets(day_key: str | None = None) -> list[str]:
    day_key = (day_key or current_event_day()).lower()

    if day_key not in SCHEDULE:
        day_key = "fri"

    label = {
        "fri": "Fri",
        "sat": "Sat",
        "sun": "Sun",
    }[day_key]

    items = SCHEDULE[day_key]
    packets = []

    # Packet 1: general location + first event
    if items:
        packets.append(
            make_packet([
                f"🗓️ Hamvention {label} Schedule (1/4)",
                f"Main site: {FAIRGROUNDS}",
                FAIRGROUNDS_ADDR,
                event_line(items[0]),
            ])
        )

    # Packet 2: next two events + shared location
    if len(items) > 2:
        packets.append(
            make_packet([
                f"🗓️ Hamvention {label} Schedule (2/4)",
                event_line(items[1]),
                event_line(items[2]),
                location_line(items[1]),
            ])
        )

    # Packet 3: next two events + shared location
    if len(items) > 4:
        packets.append(
            make_packet([
                f"🗓️ Hamvention {label} Schedule (3/4)",
                event_line(items[3]),
                event_line(items[4]),
                location_line(items[3]),
            ])
        )

    # Packet 4: exams / special station / leftovers
    final_lines = [f"🗓️ Hamvention {label} Schedule (4/4)"]

    for item in items[5:]:
        final_lines.append(event_line(item))
        loc = location_line(item)
        if loc:
            final_lines.append(loc)

    if len(final_lines) > 1:
        packets.append(make_packet(final_lines))

    return [p for p in packets if p.strip()]


def resolve_desired_channel(channel_key: str) -> dict:
    key = clean_text(channel_key).lower().replace(" ", "").replace("-", "")

    if key == "public":
        return {"name": "Public"}

    if key not in CHANNELS:
        print(
            f"Unknown channel '{channel_key}'. Available: public, {', '.join(CHANNELS)}",
            file=sys.stderr,
        )
        sys.exit(1)

    return CHANNELS[key]


async def broadcast(channel_key: str, day: str | None, dry_run: bool, delay: float):
    print(f"\n{'=' * 56}")
    print("  📡 Dayton MeshCore Hamvention Schedule Broadcast")
    print(f"  Channel : {channel_key.upper()}")
    print(f"  Day     : {day or 'auto'}")
    print(f"  Dry run : {dry_run}")
    print(f"{'=' * 56}\n")

    packets = build_schedule_packets(day)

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
            print(
                f"Could not find channel '{desired.get('name', channel_key)}' on device.",
                file=sys.stderr,
            )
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
    p = argparse.ArgumentParser(
        description="Broadcast compact Hamvention schedule info to MeshCore"
    )

    p.add_argument("--channel", "-c", default=DEFAULT_CHANNEL)
    p.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument(
        "--day",
        choices=["fri", "sat", "sun"],
        default=None,
        help="Schedule day. Defaults to current Hamvention day, or Friday outside event dates.",
    )

    args = p.parse_args()

    asyncio.run(
        broadcast(
            channel_key=args.channel,
            day=args.day,
            dry_run=args.dry_run,
            delay=args.delay,
        )
    )


if __name__ == "__main__":
    main()