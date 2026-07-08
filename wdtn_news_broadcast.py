#!/usr/bin/env python3
"""
wdtn_news_broadcast.py - Pull WDTN RSS headlines and broadcast to MeshCore.

Requires:
    pip install feedparser meshcore

Usage:
    python wdtn_news_broadcast.py --dry-run
    python wdtn_news_broadcast.py --channel news --count 5
"""

import asyncio
import argparse
import sys
import os
import re
from html import unescape
from datetime import datetime

try:
    import feedparser
except ImportError:
    print("Missing dependency. Run: pip install feedparser", file=sys.stderr)
    sys.exit(1)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshcore_send import CHANNELS, MAX_MSG_LEN, connect, resolve_channel_index
from meshcore import EventType


DEFAULT_CHANNEL = "news"
DEFAULT_DELAY = 5.0
DEFAULT_COUNT = 5
DEFAULT_FEED_URL = "https://www.wdtn.com/feed/"
SOURCE_LABEL = "WDTN"

NEWS_KEYWORD_EMOJIS = [
    (("breaking", "urgent", "alert"), "🚨"),
    (("crash", "accident", "collision", "wreck", "i-75", "i-70", "us-35"), "🚗"),
    (("fire", "smoke", "flames", "burning"), "🔥"),
    (("police", "shooting", "standoff", "arrest", "deputies", "suspect"), "🚔"),
    (("weather", "storm", "tornado", "rain", "snow", "wind", "flood"), "🌦️"),
    (("school", "students", "teacher", "district"), "🏫"),
    (("hospital", "health", "doctor", "medical"), "🏥"),
    (("election", "vote", "mayor", "governor", "lawmakers"), "🗳️"),
    (("court", "judge", "trial", "lawsuit", "sentenced"), "⚖️"),
    (("sports", "game", "football", "basketball", "baseball"), "🏟️"),
]


def clean_text(s: str) -> str:
    s = unescape(str(s or ""))
    s = re.sub(r"<.*?>", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def shorten(s: str, max_len: int) -> str:
    s = clean_text(s)
    if max_len <= 0:
        return ""
    if len(s) <= max_len:
        return s
    return s[: max_len - 1].rstrip() + "…"


def story_emoji(title: str, desc: str = "") -> str:
    text = f"{title} {desc}".lower()

    for keywords, emoji in NEWS_KEYWORD_EMOJIS:
        if any(k in text for k in keywords):
            return emoji

    return "📰"


def fetch_feed_entries(feed_url: str, count: int):
    feed = feedparser.parse(feed_url)

    if getattr(feed, "bozo", False):
        print(f"WARNING: Feed parse issue: {feed.bozo_exception}", file=sys.stderr)

    entries = []
    seen = set()

    for entry in feed.entries:
        title = clean_text(entry.get("title", ""))
        if not title:
            continue

        key = title.lower()
        if key in seen:
            continue

        seen.add(key)
        entries.append(entry)

        if len(entries) >= count:
            break

    return entries


def get_description(entry) -> str:
    return (
        entry.get("summary")
        or entry.get("description")
        or entry.get("subtitle")
        or ""
    )


def format_story(index: int, entry) -> str:
    title = clean_text(entry.get("title", ""))
    desc = clean_text(get_description(entry))

    emoji = story_emoji(title, desc)
    prefix = f"📰 {SOURCE_LABEL}{index}: {emoji} "
    separator = " - "

    max_body_len = MAX_MSG_LEN - len(prefix)

    if not desc:
        return prefix + shorten(title, max_body_len)

    title_max = min(len(title), int(max_body_len * 0.65))
    title_short = shorten(title, title_max)

    remaining = max_body_len - len(title_short) - len(separator)

    if remaining < 18:
        return prefix + shorten(title, max_body_len)

    desc_short = shorten(desc, remaining)
    return f"{prefix}{title_short}{separator}{desc_short}"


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


async def broadcast(channel_key: str, count: int,
                    dry_run: bool, delay: float, bundle: bool):

    print(f"\n{'='*56}")
    print("  📰 MeshCore WDTN News Broadcast")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"  Feed    : {DEFAULT_FEED_URL}")
    print(f"  Channel : {channel_key.upper()}")
    print(f"  Count   : {count}")
    print(f"  Bundle  : {bundle}")
    print(f"  Dry run : {dry_run}")
    print(f"{'='*56}\n")

    entries = fetch_feed_entries(DEFAULT_FEED_URL, count)

    if not entries:
        print("No headlines found.")
        return

    messages = [
        format_story(i + 1, entry)
        for i, entry in enumerate(entries)
    ]

    tx_messages = bundle_messages(messages) if bundle else messages

    for msg in tx_messages:
        print("----")
        print(msg)

    print(f"\n{len(tx_messages)} MeshCore message(s) ready.\n")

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

        for i, msg in enumerate(tx_messages):
            print(f"[{i+1}/{len(tx_messages)}]")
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
    p = argparse.ArgumentParser(description="Broadcast WDTN RSS headlines to MeshCore")

    p.add_argument("--channel", "-c", default=DEFAULT_CHANNEL, choices=list(CHANNELS.keys()) or None)
    p.add_argument("--count", type=int, default=DEFAULT_COUNT)
    p.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    p.add_argument("--no-bundle", action="store_true")
    p.add_argument("--dry-run", action="store_true")

    args = p.parse_args()

    asyncio.run(broadcast(
        channel_key=args.channel,
        count=args.count,
        dry_run=args.dry_run,
        delay=args.delay,
        bundle=not args.no_bundle,
    ))


if __name__ == "__main__":
    main()