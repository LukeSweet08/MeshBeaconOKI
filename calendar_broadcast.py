#!/usr/bin/env python3
"""
calendar_broadcast.py - Pull upcoming Google Calendar events and broadcast to MeshCore.

Works with public Google Calendar ICS feeds.

Usage:
  python calendar_broadcast.py --calendar yourcalendar@gmail.com --dry-run
  python calendar_broadcast.py --calendar yourcalendar@gmail.com --channel calendar
  python calendar_broadcast.py --calendar yourcalendar@gmail.com --count 5 --days 7 --dry-run

For private calendars, use --ics-url with your private iCal URL.
"""

import asyncio
import argparse
import sys
import os
import re
from datetime import datetime, timedelta
from urllib.parse import quote

import pytz
import requests
from icalendar import Calendar
import recurring_ical_events

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshcore_send import CHANNELS, MAX_MSG_LEN, connect, resolve_channel_index
from meshcore import EventType


DEFAULT_CHANNEL = "calendar"
DEFAULT_DELAY = 5.0
DEFAULT_COUNT = 5
DEFAULT_DAYS = 7
DEFAULT_TZ = "America/New_York"
DEFAULT_TITLE = "DARA Upcoming"

EVENT_KEYWORD_EMOJIS = [
    (("meeting", "board", "committee", "planning"), "🧑‍💼"),
    (("net", "radio", "ham", "amateur", "repeater", "ares", "dara"), "📻"),
    (("test", "exam", "license", "ve session"), "📝"),
    (("class", "training", "workshop", "seminar"), "🎓"),
    (("lunch", "dinner", "breakfast", "cookout", "food", "pizza"), "🍽️"),
    (("party", "social", "picnic", "celebration"), "🎉"),
    (("field day", "parks on the air", "pota", "activation"), "🏕️"),
    (("weather", "skywarn", "storm", "tornado"), "🌦️"),
    (("emergency", "drill", "exercise", "public service"), "🚨"),
    (("club", "membership", "general meeting"), "🏛️"),
    (("zoom", "online", "virtual", "webinar"), "💻"),
    (("school", "library", "church", "community center"), "🏫"),
]


def google_public_ics_url(calendar_id: str) -> str:
    encoded = quote(calendar_id, safe="")
    return f"https://calendar.google.com/calendar/ical/{encoded}/public/basic.ics"


def clean_text(s: str) -> str:
    s = str(s or "")
    s = re.sub(r"\s+", " ", s).strip()
    return s


def shorten(s: str, max_len: int) -> str:
    s = clean_text(s)
    if len(s) <= max_len:
        return s
    return s[:max_len - 1].rstrip() + "…"


def event_emoji(summary: str, location: str = "") -> str:
    text = f"{summary} {location}".lower()

    for keywords, emoji in EVENT_KEYWORD_EMOJIS:
        if any(k in text for k in keywords):
            return emoji

    return "📅"


def fmt_time(dt, tz) -> str:
    if not dt:
        return "?"

    if isinstance(dt, datetime):
        local = dt.astimezone(tz) if dt.tzinfo else tz.localize(dt)

        s = local.strftime("%a %I:%M %p").replace(" 0", " ")
        return s.replace("Am", "AM").replace("Pm", "PM")

    return dt.strftime("%a all-day")


def fetch_calendar(ics_url: str) -> Calendar:
    r = requests.get(ics_url, timeout=15)
    r.raise_for_status()
    return Calendar.from_ical(r.content)


def get_upcoming_events(cal: Calendar, days: int, count: int, tz_name: str):
    tz = pytz.timezone(tz_name)
    now = datetime.now(tz)
    end = now + timedelta(days=days)

    events = recurring_ical_events.of(cal).between(now, end)
    parsed = []

    for ev in events:
        summary = clean_text(ev.get("summary", "Untitled"))
        start = ev.get("dtstart").dt
        location = clean_text(ev.get("location", ""))

        if isinstance(start, datetime):
            sort_start = start.astimezone(tz) if start.tzinfo else tz.localize(start)
        else:
            sort_start = tz.localize(datetime.combine(start, datetime.min.time()))

        if sort_start < now:
            continue

        parsed.append({
            "summary": summary,
            "start": start,
            "sort_start": sort_start,
            "location": location,
        })

    parsed.sort(key=lambda e: e["sort_start"])
    return parsed[:count]


def simplify_location(loc: str) -> str:
    loc = clean_text(loc)
    if not loc:
        return ""

    parts = [p.strip() for p in loc.split(",")]
    return parts[0] if parts else loc


def bundle_lines(lines: list[str], max_len: int = MAX_MSG_LEN) -> list[str]:
    bundles = []
    current = ""

    for line in lines:
        if not current:
            current = line
        elif len(current) + 1 + len(line) <= max_len:
            current += "\n" + line
        else:
            bundles.append(current)
            current = line

    if current:
        bundles.append(current)

    return bundles


def format_calendar_bulletin(
    events: list[dict],
    tz_name: str,
    title: str = DEFAULT_TITLE
) -> list[str]:
    lines = [f"📅 {title}:"]

    for event in events:
        tz = pytz.timezone(tz_name)
        time_part = fmt_time(event["start"], tz)
        summary = shorten(event["summary"], 38)
        loc = simplify_location(event.get("location", ""))
        emoji = event_emoji(event["summary"], loc)

        line = f"{emoji} {time_part} — {summary}"
        if loc:
            line += f" @ {loc}"

        lines.append(line)

    return bundle_lines(lines)


async def broadcast(calendar_id: str, ics_url: str, channel_key: str,
                    count: int, days: int, tz_name: str, title: str,
                    dry_run: bool, delay: float):

    if not ics_url:
        ics_url = google_public_ics_url(calendar_id)

    print(f"\n{'='*56}")
    print("  📅 MeshCore Calendar Broadcast")
    print(f"  Calendar: {calendar_id or 'custom ICS URL'}")
    print(f"  Channel : {channel_key.upper()}")
    print(f"  Window  : next {days} day(s)")
    print(f"  Count   : {count}")
    print(f"  Dry run : {dry_run}")
    print(f"{'='*56}\n")

    try:
        cal = fetch_calendar(ics_url)
        events = get_upcoming_events(cal, days, count, tz_name)
    except Exception as e:
        print(f"Calendar fetch failed: {e}", file=sys.stderr)
        sys.exit(1)

    if not events:
        tx_messages = bundle_lines([f"📅 {title}:", f"😴 No events in next {days}d"])
    else:
        tx_messages = format_calendar_bulletin(events, tz_name, title)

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
    p = argparse.ArgumentParser(description="Broadcast upcoming Google Calendar events to MeshCore")

    p.add_argument("--calendar", help="Google Calendar email/calendar ID")
    p.add_argument("--ics-url", help="Full private/public ICS URL instead of calendar email")
    p.add_argument("--channel", "-c", default=DEFAULT_CHANNEL, choices=list(CHANNELS.keys()) or None)
    p.add_argument("--count", type=int, default=DEFAULT_COUNT)
    p.add_argument("--days", type=int, default=DEFAULT_DAYS)
    p.add_argument("--tz", default=DEFAULT_TZ)
    p.add_argument("--title", default=DEFAULT_TITLE)
    p.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    p.add_argument("--dry-run", action="store_true")

    args = p.parse_args()

    if not args.calendar and not args.ics_url:
        p.error("Provide --calendar calendar@email.com or --ics-url URL")

    asyncio.run(broadcast(
        calendar_id=args.calendar,
        ics_url=args.ics_url,
        channel_key=args.channel,
        count=args.count,
        days=args.days,
        tz_name=args.tz,
        title=args.title,
        dry_run=args.dry_run,
        delay=args.delay,
    ))


if __name__ == "__main__":
    main()