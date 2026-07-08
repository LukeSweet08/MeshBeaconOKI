#!/usr/bin/env python3
"""
market_broadcast.py - Broadcast market prices to MeshCore.

Requires:
  pip install requests

Usage:
  python market_broadcast.py --dry-run
  python market_broadcast.py --channel public
  python market_broadcast.py --channel solar --dry-run
"""

import asyncio
import argparse
import sys
import os
import re
from datetime import datetime
from urllib.parse import quote

try:
    import requests
except ImportError:
    print("Missing dependency. Run: pip install requests", file=sys.stderr)
    sys.exit(1)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshcore_send import CHANNELS, MAX_MSG_LEN, connect, resolve_channel_index
from meshcore import EventType


DEFAULT_CHANNEL = "public"
DEFAULT_DELAY = 5.0

PACKET_SAFETY_BYTES = 12
MAX_PACKET_BYTES = max(40, MAX_MSG_LEN - PACKET_SAFETY_BYTES)

YAHOO_CHART_URL = "https://query1.finance.yahoo.com/v8/finance/chart/{symbol}"

WATCHLIST = [
    {"label": "S&P 500", "symbol": "^GSPC", "emoji": "📊"},
    {"label": "Dow Jones", "symbol": "^DJI", "emoji": "📈"},
    {"label": "Nasdaq", "symbol": "^IXIC", "emoji": "💻"},
    {"label": "Gold", "symbol": "GC=F", "emoji": "🥇"},
    {"label": "Silver", "symbol": "SI=F", "emoji": "🥈"},
    {"label": "Bitcoin", "symbol": "BTC-USD", "emoji": "₿"},
    {"label": "Oil", "symbol": "CL=F", "emoji": "🛢️"},
    {"label": "Avg Gas", "symbol": "RB=F", "emoji": "⛽"},
]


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

    suffix_bytes = utf8_len(suffix)
    budget = max(0, max_bytes - suffix_bytes)

    out = ""
    for ch in s:
        if utf8_len(out + ch) > budget:
            break
        out += ch

    return out.rstrip() + suffix


def fmt_price(value) -> str:
    if value is None:
        return "?"

    try:
        value = float(value)
    except (TypeError, ValueError):
        return "?"

    if value >= 1000:
        return f"{value:,.0f}"

    return f"{value:,.2f}"


def fmt_change(change: float | None, pct: float | None) -> str:
    if change is None or pct is None:
        return ""

    arrow = "▲" if change >= 0 else "▼"
    sign = "+" if change >= 0 else ""

    return f" {arrow}{sign}{change:,.2f} ({sign}{pct:.2f}%)"


def fetch_yahoo_price(symbol: str) -> dict:
    encoded = quote(symbol, safe="")
    url = YAHOO_CHART_URL.format(symbol=encoded)

    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "application/json",
    }

    r = requests.get(
        url,
        params={"range": "1d", "interval": "1m"},
        headers=headers,
        timeout=10,
    )
    r.raise_for_status()

    data = r.json()
    result = data.get("chart", {}).get("result", [])
    if not result:
        raise RuntimeError(f"No chart data for {symbol}")

    meta = result[0].get("meta", {})

    price = (
        meta.get("regularMarketPrice")
        or meta.get("previousClose")
        or meta.get("chartPreviousClose")
    )

    prev = (
        meta.get("regularMarketPreviousClose")
        or meta.get("previousClose")
        or meta.get("chartPreviousClose")
    )

    change = None
    pct = None

    try:
        if price is not None and prev not in (None, 0):
            change = float(price) - float(prev)
            pct = (change / float(prev)) * 100
    except Exception:
        pass

    return {
        "symbol": symbol,
        "price": price,
        "change": change,
        "pct": pct,
        "currency": meta.get("currency", "USD"),
    }


def format_market_line(item: dict) -> str:
    try:
        data = fetch_yahoo_price(item["symbol"])
        price = fmt_price(data["price"])
        change = fmt_change(data["change"], data["pct"])
        return f"{item['emoji']}{item['label']}: {price}{change}"
    except Exception as e:
        return f"{item['emoji']}{item['label']}: unavailable"


def build_messages() -> list[str]:
    stamp = datetime.now().strftime("%I:%M %p").lstrip("0")
    lines = [f"💹 Market Watch {stamp}"]

    for item in WATCHLIST:
        lines.append(format_market_line(item))

    return bundle_lines(lines)


def bundle_lines(lines: list[str], max_bytes: int = MAX_PACKET_BYTES, max_lines: int = 5) -> list[str]:
    bundles = []
    current_lines = []
    current_size = 0

    for raw in lines:
        line = truncate_utf8(raw.strip(), max_bytes)
        if not line:
            continue

        line_size = utf8_len(line)
        new_size = current_size + (1 if current_lines else 0) + line_size

        if current_lines and (new_size > max_bytes or len(current_lines) >= max_lines):
            bundles.append(
                truncate_utf8("\n".join(current_lines), max_bytes, preserve_newlines=True)
            )
            current_lines = [line]
            current_size = line_size
        else:
            if current_lines:
                current_size += 1
            current_lines.append(line)
            current_size += line_size

    if current_lines:
        bundles.append(
            truncate_utf8("\n".join(current_lines), max_bytes, preserve_newlines=True)
        )

    return bundles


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


async def broadcast(channel_key: str, dry_run: bool, delay: float):
    print(f"\n{'=' * 56}")
    print("  💹 MeshCore Market Broadcast")
    print(f"  Channel : {channel_key.upper()}")
    print(f"  Dry run : {dry_run}")
    print(f"{'=' * 56}\n")

    packets = build_messages()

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
    p = argparse.ArgumentParser(description="Broadcast market prices to MeshCore")

    p.add_argument("--channel", "-c", default=DEFAULT_CHANNEL)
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