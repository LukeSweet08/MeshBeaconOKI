#!/usr/bin/env python3
"""
Broadcast Dayton MeshCore Hamvention welcome/help message.

Usage:
  python hamvention_welcome_broadcast.py --dry-run
  python hamvention_welcome_broadcast.py --channel public
"""

import asyncio
import argparse
import sys

from meshcore_send import CHANNELS, connect, resolve_channel_index
from meshcore import EventType


DEFAULT_CHANNEL = "public"
DEFAULT_DELAY = 5.0

PACKETS = [
    """👋 Welcome to Dayton MeshCore @ Hamvention!

📍 Greene County Fairgrounds / Xenia
📅 May 15–17, 2026

Local mesh visitors: say hi on #public!""",

    """📡 New to MeshCore?

For local Dayton info, feeds, setup help, links & keys:
click → #info ← to auto join.""",

    """📲 Join #info manually:

Add Channel → Join Hashtag Channel
Channel Name: info → Continue""",

    """🕘 Hamvention hours:

Fri 9–5
Sat 9–5
Sun 9–1

Keep nodes charged & antennas vertical-ish 😄""",

    """🤝 Dayton MeshCore tip:

Use #public for chat.
Use #info for setup, links, local feeds & help."""
]


async def broadcast(channel_key: str, dry_run: bool, delay: float):
    channel_key = channel_key.lower().strip()

    print(f"\n{'='*56}")
    print("  📡 Dayton MeshCore Hamvention Welcome")
    print(f"  Channel : {channel_key.upper()}")
    print(f"  Dry run : {dry_run}")
    print(f"{'='*56}\n")

    for packet in PACKETS:
        print("----")
        print(packet)

    print(f"\n{len(PACKETS)} MeshCore message(s) ready.\n")

    if dry_run:
        print("-- Dry run complete, nothing transmitted --")
        return

    if channel_key not in CHANNELS:
        print(
            f"Unknown channel '{channel_key}'. Available: {', '.join(CHANNELS)}",
            file=sys.stderr,
        )
        sys.exit(1)

    mc = await connect()

    try:
        desired = CHANNELS[channel_key]
        idx = await resolve_channel_index(mc, desired)

        if idx is None:
            print(f"Could not find channel '{desired['name']}' on device.", file=sys.stderr)
            sys.exit(1)

        print(f"Resolved '{channel_key}' → slot {idx}\n")

        for i, packet in enumerate(PACKETS):
            print(f"[{i+1}/{len(PACKETS)}]")
            print(packet)

            res = await mc.commands.send_chan_msg(idx, packet)

            if res.type == EventType.ERROR:
                print(f"  ✗ Error: {res.payload}", file=sys.stderr)
            else:
                print("  ✓ Sent")

            if i < len(PACKETS) - 1:
                await asyncio.sleep(delay)

    finally:
        await mc.disconnect()


def main():
    p = argparse.ArgumentParser(description="Broadcast Dayton MeshCore Hamvention welcome message")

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