#!/usr/bin/env python3

import asyncio
import argparse
import sys
import os
import re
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
SOURCE_LABEL = "NPR"

NPR_FEEDS = {
    "top": "https://feeds.npr.org/1001/rss.xml",
    "news": "https://feeds.npr.org/1001/rss.xml",
    "us": "https://feeds.npr.org/1003/rss.xml",
    "world": "https://feeds.npr.org/1004/rss.xml",
    "politics": "https://feeds.npr.org/1014/rss.xml",
    "business": "https://feeds.npr.org/1006/rss.xml",
    "science": "https://feeds.npr.org/1007/rss.xml",
    "health": "https://feeds.npr.org/1128/rss.xml",
}

NEWS_KEYWORD_EMOJIS = [
    (("breaking", "urgent", "alert"), "🚨"),
    (("war", "attack", "missile", "military", "troops", "invasion"), "⚔️"),
    (("crash", "accident", "collision", "wreck", "derailment"), "🚗"),
    (("fire", "smoke", "flames", "burning", "wildfire"), "🔥"),
    (("police", "shooting", "standoff", "arrest", "suspect"), "🚔"),
    (("weather", "storm", "tornado", "hurricane", "rain", "snow", "wind", "flood"), "🌦️"),
    (("school", "students", "teacher", "campus", "university"), "🏫"),
    (("hospital", "health", "doctor", "medical", "disease", "covid", "flu"), "🏥"),
    (("election", "vote", "voters", "campaign", "president", "congress", "senate"), "🗳️"),
    (("court", "judge", "trial", "lawsuit", "supreme court", "sentenced"), "⚖️"),
    (("economy", "market", "stocks", "inflation", "tariff", "business"), "💵"),
    (("science", "space", "nasa", "climate", "research"), "🔬"),
    (("sports", "game", "football", "basketball", "baseball"), "🏟️"),
]


def clean_text(s: str) -> str:
    s = re.sub(r"<.*?>", " ", str(s or ""))
    return re.sub(r"\s+", " ", s).strip()


def shorten(s: str, max_len: int) -> str:
    s = clean_text(s)
    if len(s) <= max_len:
        return s
    return s[: max_len - 1].rstrip() + "…"


def story_emoji(title: str, desc: str = "") -> str:
    text = f"{title} {desc}".lower()

    for keywords, emoji in NEWS_KEYWORD_EMOJIS:
        if any(k in text for k in keywords):
            return emoji

    return "📰"


def fetch_npr_headlines(feed_key: str, count: int) -> list[str]:
    url = NPR_FEEDS.get(feed_key.lower(), feed_key)
    feed = feedparser.parse(url)

    headlines = []
    seen = set()

    for entry in feed.entries:
        title = clean_text(entry.get("title", ""))
        if not title:
            continue

        key = title.lower()
        if key in seen:
            continue

        seen.add(key)
        headlines.append(title)

        if len(headlines) >= count:
            break

    return headlines


def format_headline(index: int, entry) -> str:
    title = clean_text(entry.get("title", ""))
    desc = clean_text(entry.get("summary", ""))

    emoji = story_emoji(title, desc)
    prefix = f"📰 {SOURCE_LABEL}{index}: {emoji} "

    max_body_len = MAX_MSG_LEN - len(prefix)

    title_max = int(max_body_len * 0.6)
    desc_max = max_body_len - title_max - 3

    title_short = shorten(title, title_max)
    desc_short = shorten(desc, desc_max)

    if not desc_short:
        return prefix + shorten(title, max_body_len)

    return f"{prefix}{title_short} - {desc_short}"


def bundle_messages(messages: list[str], max_len: int = MAX_MSG_LEN) -> list[str]:
    bundles = []
    current = ""

    for msg in messages:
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


async def broadcast(feed_key: str, channel_key: str, count: int,
                    dry_run: bool, delay: float, bundle: bool):

    print(f"\n{'='*56}")
    print("  📰 MeshCore NPR News Broadcast")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"  Feed    : {feed_key}")
    print(f"  Channel : {channel_key.upper()}")
    print(f"  Count   : {count}")
    print(f"  Bundle  : {bundle}")
    print(f"  Dry run : {dry_run}")
    print(f"{'='*56}\n")

    headlines = fetch_npr_headlines(feed_key, count)

    if not headlines:
        print("No headlines found.")
        return

    feed = feedparser.parse(NPR_FEEDS.get(feed_key.lower(), feed_key))

    messages = [
        format_headline(i + 1, entry)
        for i, entry in enumerate(feed.entries[:count])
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
        print(f"Unknown channel '{channel_key}'. Available: {', '.join(CHANNELS)}", file=sys.stderr)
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
    p = argparse.ArgumentParser(description="Broadcast NPR headlines to MeshCore")

    p.add_argument("--channel", "-c", default=DEFAULT_CHANNEL, choices=list(CHANNELS.keys()) or None)
    p.add_argument("--feed", "-f", default="top",
                   help="top, us, world, politics, business, science, health, or full RSS URL")
    p.add_argument("--count", type=int, default=DEFAULT_COUNT)
    p.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    p.add_argument("--no-bundle", action="store_true")
    p.add_argument("--dry-run", action="store_true")

    args = p.parse_args()

    asyncio.run(broadcast(
        feed_key=args.feed,
        channel_key=args.channel,
        count=args.count,
        dry_run=args.dry_run,
        delay=args.delay,
        bundle=not args.no_bundle,
    ))


if __name__ == "__main__":
    main()