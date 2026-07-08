#!/usr/bin/env python3
"""
gas_broadcast.py - Broadcast Dayton gas prices to MeshCore.

Sources:
- AAA via Jina Reader for Dayton average prices
- Dayton 24/7 Pump Patrol via Jina Reader for cheapest stations
- Stacker fallback for cheapest stations

Requires:
  pip install requests

Usage:
  python gas_broadcast.py --dry-run
  python gas_broadcast.py --channel luketest --dry-run
  python gas_broadcast.py --channel public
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


DEFAULT_CHANNEL = "public"
DEFAULT_DELAY = 5.0

AAA_READER_URL = "https://r.jina.ai/http://https://gasprices.aaa.com/?state=OH"
CHEAP_GAS_READER_URL = "https://r.jina.ai/http://https://dayton247now.com/news/pump-patrol"
STACKER_READER_URL = "https://r.jina.ai/http://https://stacker.com/stories/ohio/dayton/cheapest-gas-stations-dayton"

TARGET_AREA = "Dayton"

PACKET_SAFETY_BYTES = 12
MAX_PACKET_BYTES = max(40, MAX_MSG_LEN - PACKET_SAFETY_BYTES)


def clean_text(s: str) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip()


def utf8_len(s: str) -> int:
    return len(str(s).encode("utf-8"))


def truncate_utf8(s: str, max_bytes: int, suffix: str = "...") -> str:
    s = str(s or "").strip()

    if utf8_len(s) <= max_bytes:
        return s

    budget = max(0, max_bytes - utf8_len(suffix))
    out = ""

    for ch in s:
        if utf8_len(out + ch) > budget:
            break
        out += ch

    return out.rstrip() + suffix


def fetch_text(url: str, label: str) -> str:
    headers = {
        "User-Agent": "Mozilla/5.0",
        "Accept": "text/plain,text/html,*/*",
    }

    r = requests.get(url, headers=headers, timeout=30)
    print(f"{label} HTTP {r.status_code}")

    if not r.ok:
        print(r.text[:1000])
        r.raise_for_status()

    return r.text


def fetch_aaa_text() -> str:
    return fetch_text(AAA_READER_URL, "AAA Reader")


def fetch_cheapest_text() -> str:
    try:
        return fetch_text(CHEAP_GAS_READER_URL, "Cheap Gas Reader")
    except Exception as e:
        print(f"Cheap Gas Reader failed: {e}")
        return fetch_text(STACKER_READER_URL, "Stacker Reader")


def parse_dayton_prices(text: str) -> dict:
    area_pattern = re.compile(
        rf"###\s+{re.escape(TARGET_AREA)}\s+(.*?)(?=\n###\s+|\Z)",
        re.IGNORECASE | re.DOTALL,
    )

    area_match = area_pattern.search(text)

    if not area_match:
        print("Could not find Dayton section. First 3000 chars:")
        print(text[:3000])
        raise RuntimeError(f"Could not find AAA section for {TARGET_AREA}")

    section = area_match.group(1)

    row_pattern = re.compile(
        r"\|\s*(Current Avg\.|Yesterday Avg\.|Week Ago Avg\.|Month Ago Avg\.|Year Ago Avg\.)\s*"
        r"\|\s*\$(\d+\.\d+)\s*"
        r"\|\s*\$(\d+\.\d+)\s*"
        r"\|\s*\$(\d+\.\d+)\s*"
        r"\|\s*\$(\d+\.\d+)\s*\|",
        re.IGNORECASE,
    )

    rows = {}

    for match in row_pattern.finditer(section):
        label = clean_text(match.group(1)).lower()
        rows[label] = {
            "regular": float(match.group(2)),
            "mid": float(match.group(3)),
            "premium": float(match.group(4)),
            "diesel": float(match.group(5)),
        }

    current = rows.get("current avg.")
    yesterday = rows.get("yesterday avg.")

    if not current:
        print("Dayton section found but Current Avg row was not parsed:")
        print(section[:2000])
        raise RuntimeError("Could not parse Current Avg row for Dayton")

    return {
        "area": TARGET_AREA,
        "regular": current.get("regular"),
        "mid": current.get("mid"),
        "premium": current.get("premium"),
        "diesel": current.get("diesel"),
        "yesterday_regular": yesterday.get("regular") if yesterday else None,
        "yesterday_mid": yesterday.get("mid") if yesterday else None,
        "yesterday_premium": yesterday.get("premium") if yesterday else None,
        "yesterday_diesel": yesterday.get("diesel") if yesterday else None,
    }


def parse_highest_prices(text: str) -> dict:
    pattern = re.compile(
        r"highest recorded average price.*?"
        r"\|\s*Regular Unleaded\s*\|.*?\|\s*\$(\d+\.\d+)\s*\|\s*(\d+/\d+/\d+)\s*\|.*?"
        r"\|\s*Diesel\s*\|.*?\|\s*\$(\d+\.\d+)\s*\|\s*(\d+/\d+/\d+)\s*\|",
        re.IGNORECASE | re.DOTALL,
    )

    m = pattern.search(text)

    if not m:
        raise RuntimeError("Could not parse highest recorded prices")

    return {
        "reg_price": float(m.group(1)),
        "reg_date": m.group(2),
        "diesel_price": float(m.group(3)),
        "diesel_date": m.group(4),
    }


def parse_cheapest_from_dayton247(text: str, limit: int = 5) -> list[dict]:
    normalized = clean_text(text)

    if "Lowest Gas Prices in Dayton" not in normalized:
        return []

    start = normalized.find("Lowest Gas Prices in Dayton")
    chunk = normalized[start:start + 8000]

    pattern = re.compile(
        r"(?P<price>\d+\.\d{2})"
        r"(?:\s+Cash)?"
        r"\*\*\[(?P<station>[^\]]+)\]\([^)]+\)\*\*\s*"
        r"(?P<address>.*?)\s*"
        r"\[(?P<city>[^\]]+)\]\([^)]+\)\s*"
        r"(?P<time>[A-Z][a-z]{2}\s+\d{1,2},\s*\d{1,2}:\d{2}\s*[AP]M)",
        re.IGNORECASE | re.DOTALL,
    )

    results = []

    for m in pattern.finditer(chunk):
        station = clean_text(m.group("station"))
        address = clean_text(m.group("address"))
        city = clean_text(m.group("city"))
        posted = clean_text(m.group("time"))

        # Filter junky captures
        if not address or len(address) > 80:
            continue

        results.append({
            "price": float(m.group("price")),
            "station": station,
            "address": address,
            "city": city,
            "posted": posted,
        })

        if len(results) >= limit:
            break

    return results


def parse_cheapest_from_stacker(text: str, limit: int = 5) -> list[dict]:
    pattern = re.compile(
        r"#\d+\.\s*(?P<station>[^\n\r#]+?)\s*"
        r"-\s*Address:\s*(?P<address>.*?)(?:,\s*(?P<city>Dayton|Huber Heights|Miamisburg|Centerville|Kettering|Beavercreek|Fairborn|Riverside|Englewood|Vandalia|Trotwood|Xenia|Springboro),\s*OH)?\s*"
        r"-\s*Price:\s*\$(?P<price>\d+\.\d{2})",
        re.IGNORECASE | re.DOTALL,
    )

    results = []

    for m in pattern.finditer(text):
        station = clean_text(m.group("station")).replace("(tie)", "").strip()
        address = clean_text(m.group("address"))
        city = clean_text(m.group("city") or "")

        results.append({
            "price": float(m.group("price")),
            "station": station,
            "address": address,
            "city": city,
        })

        if len(results) >= limit:
            break

    return results


def parse_cheapest_stations(text: str, limit: int = 5) -> list[dict]:
    stations = parse_cheapest_from_dayton247(text, limit=limit)

    if stations:
        return stations

    return parse_cheapest_from_stacker(text, limit=limit)


def fmt_price(v):
    if v is None:
        return "?"
    return f"{v:.3f}"


def fmt_change(now, then):
    if now is None or then is None:
        return ""

    diff = now - then
    arrow = "▲" if diff >= 0 else "▼"
    sign = "+" if diff >= 0 else ""

    return f" {arrow}{sign}{diff:.3f}"


def short_addr(address: str) -> str:
    address = clean_text(address)

    # Shorten common street words to save packet space
    replacements = {
        " Avenue": " Ave",
        " Boulevard": " Blvd",
        " Road": " Rd",
        " Street": " St",
        " Drive": " Dr",
        " Lane": " Ln",
        " North ": " N ",
        " South ": " S ",
        " East ": " E ",
        " West ": " W ",
    }

    for old, new in replacements.items():
        address = address.replace(old, new)

    return address


def build_current_message(text: str) -> str:
    data = parse_dayton_prices(text)

    stamp = datetime.now().strftime("%I:%M %p").lstrip("0")

    lines = [
        f"⛽ Dayton Gas AAA {stamp}",
        f"Reg ${fmt_price(data['regular'])}{fmt_change(data['regular'], data['yesterday_regular'])}",
        f"Mid ${fmt_price(data['mid'])}{fmt_change(data['mid'], data['yesterday_mid'])}",
        f"Prem ${fmt_price(data['premium'])}{fmt_change(data['premium'], data['yesterday_premium'])}",
        f"Diesel ${fmt_price(data['diesel'])}{fmt_change(data['diesel'], data['yesterday_diesel'])}",
    ]

    return truncate_utf8("\n".join(lines), MAX_PACKET_BYTES)


def build_high_message(text: str) -> str:
    try:
        data = parse_highest_prices(text)

        lines = [
            "📊 Peak Gas Records",
            f"Reg ${data['reg_price']:.3f} ({data['reg_date']})",
            f"Diesel ${data['diesel_price']:.3f} ({data['diesel_date']})",
        ]

        return truncate_utf8("\n".join(lines), MAX_PACKET_BYTES)

    except Exception as e:
        return truncate_utf8(f"📊 Peak Gas Records unavailable: {e}", MAX_PACKET_BYTES)


def build_cheapest_messages(text: str) -> list[str]:
    try:
        stations = parse_cheapest_stations(text, limit=5)

        if not stations:
            raise RuntimeError("No cheapest station rows parsed")

        lines = []

        for i, s in enumerate(stations, start=1):
            station = clean_text(s["station"])
            addr = short_addr(s["address"])

            line = f"{i} {station} ${s['price']:.2f} {addr}"

            # If one station line is still too long, shorten address first
            if utf8_len(line) > MAX_PACKET_BYTES - 30:
                line = f"{i} {station} ${s['price']:.2f}"

            lines.append(line)

        return bundle_message_lines("🏷️ Cheapest Dayton Gas", lines)

    except Exception as e:
        return [
            truncate_utf8(f"🏷️ Cheapest Dayton Gas unavailable: {e}", MAX_PACKET_BYTES)
        ]
        
def bundle_message_lines(
    title: str,
    lines: list[str],
    max_bytes: int = MAX_PACKET_BYTES,
) -> list[str]:
    packets = []
    current = title

    for line in lines:
        candidate = current + "\n" + line

        if utf8_len(candidate) <= max_bytes:
            current = candidate
        else:
            packets.append(truncate_utf8(current, max_bytes))
            current = title + " cont.\n" + line

    if current:
        packets.append(truncate_utf8(current, max_bytes))

    return packets

def build_messages() -> list[str]:
    aaa_text = fetch_aaa_text()
    cheap_text = fetch_cheapest_text()

    packets = [
        build_current_message(aaa_text),
        build_high_message(aaa_text),
    ]

    packets.extend(build_cheapest_messages(cheap_text))

    return packets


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
    print("  ⛽ MeshCore Dayton Gas Broadcast")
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
            print(
                f"Could not find channel '{desired.get('name', channel_key)}' on device.",
                file=sys.stderr,
            )
            sys.exit(1)

        print(f"Resolved '{channel_key}' → slot {idx}\n")

        for i, packet in enumerate(packets):
            packet = truncate_utf8(packet, MAX_PACKET_BYTES)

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
    p = argparse.ArgumentParser(description="Broadcast Dayton gas prices to MeshCore")

    p.add_argument("--channel", "-c", default=DEFAULT_CHANNEL)
    p.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    p.add_argument("--dry-run", action="store_true")

    args = p.parse_args()

    asyncio.run(
        broadcast(
            channel_key=args.channel,
            dry_run=args.dry_run,
            delay=args.delay,
        )
    )


if __name__ == "__main__":
    main()