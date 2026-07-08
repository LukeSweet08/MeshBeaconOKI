#!/usr/bin/env python3
"""
Broadcast Dayton / OKI MeshCore info to a MeshCore channel.

Usage:
  python dayton_mesh_broadcast.py --dry-run
  python dayton_mesh_broadcast.py --channel public
  python dayton_mesh_broadcast.py --channel daytonmesh
"""

import asyncio
import argparse
import sys

from meshcore_send import CHANNELS, connect, resolve_channel_index
from meshcore import EventType


DEFAULT_CHANNEL = "public"
DEFAULT_DELAY = 5.0
MAX_PACKET_BYTES = 220


MESSAGES = [
    """📡 Dayton MeshCore Hub
🌐 Website: daytonmesh.org
📖 Wiki: daytonmesh.wiki
💬 Discord: discord.gg/NPqrxUtxvq""",

"""👋 First time here?

Please set your Companion to:
Settings → Experimental Settings →
Default Path Hash Size →
2 byte (max 32 hops)""",

    """📡 OKI Mesh
🌐 Website: okimesh.org
📖 Wiki: docs.okimesh.org
💬 Discord: discord.okimesh.org""",

    """🔑 DaytonMesh Private Key:
7fb4dd29f852600f8e31056bb0d2e985""",

    """📡 Feeds:
#dara #daytonnews #hamradio #news
#ohiosports #skywarn #solar
#sportscores #traffic #weather #finance
#potato #gas""",

    """🎥 Tutorials:
youtube.com/@lukesweet08"""
]


def utf8_len(s: str) -> int:
    return len(str(s).encode("utf-8"))


def split_message(msg: str, max_bytes: int = MAX_PACKET_BYTES) -> list[str]:
    lines = msg.strip().split("\n")
    packets = []
    current = ""

    i = 0
    while i < len(lines):
        line = lines[i]

        # Keep private key blocks together
        if "Private Key:" in line and i + 1 < len(lines):
            block = f"{line}\n{lines[i + 1]}"
            i += 2
        else:
            block = line
            i += 1

        candidate = f"{current}\n{block}".strip() if current else block

        if utf8_len(block) > max_bytes:
            if current:
                packets.append(current)
                current = ""
            packets.append(block)
            continue

        if utf8_len(candidate) <= max_bytes:
            current = candidate
        else:
            if current:
                packets.append(current)
            current = block

    if current:
        packets.append(current)

    return packets


def build_packets() -> list[str]:
    packets = []

    for msg in MESSAGES:
        packets.extend(split_message(msg))

    return packets


async def broadcast(channel_key: str, dry_run: bool, delay: float):
    channel_key = channel_key.lower().strip()

    print(f"\n{'='*56}")
    print("  📡 Dayton / OKI MeshCore Info Broadcast")
    print(f"  Channel : {channel_key.upper()}")
    print(f"  Dry run : {dry_run}")
    print(f"{'='*56}\n")

    packets = build_packets()

    for i, packet in enumerate(packets):
        byte_count = utf8_len(packet)
        print("----")
        print(f"[{i+1}/{len(packets)}] {byte_count}/{MAX_PACKET_BYTES} bytes")
        print(packet)

        if byte_count > MAX_PACKET_BYTES:
            print(f"WARNING: packet exceeds {MAX_PACKET_BYTES} bytes!", file=sys.stderr)

    print(f"\n{len(packets)} MeshCore message(s) ready.\n")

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

        for i, packet in enumerate(packets):
            print(f"[{i+1}/{len(packets)}]")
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
    p = argparse.ArgumentParser(description="Broadcast Dayton / OKI MeshCore info")

    p.add_argument(
        "--channel",
        "-c",
        default=DEFAULT_CHANNEL,
        choices=list(CHANNELS.keys()) or None,
        help=f"Target MeshCore channel. Default: {DEFAULT_CHANNEL}",
    )

    p.add_argument(
        "--delay",
        type=float,
        default=DEFAULT_DELAY,
        help=f"Seconds between packets. Default: {DEFAULT_DELAY}",
    )

    p.add_argument(
        "--dry-run",
        action="store_true",
        help="Preview without transmitting",
    )

    args = p.parse_args()

    asyncio.run(broadcast(
        channel_key=args.channel,
        dry_run=args.dry_run,
        delay=args.delay,
    ))


if __name__ == "__main__":
    main()