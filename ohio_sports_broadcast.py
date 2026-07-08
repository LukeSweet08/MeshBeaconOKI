#!/usr/bin/env python3
"""
ohio_sports_broadcast.py - Ohio-focused sports scores for MeshCore.
Compact emoji version with byte-safe bundling and preserved newlines.
"""

import asyncio
import argparse
import sys
import os
import re
from datetime import datetime, timedelta

try:
    import requests
except ImportError:
    print("Missing dependency. Run: pip install requests", file=sys.stderr)
    sys.exit(1)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshcore_send import CHANNELS, MAX_MSG_LEN, connect, resolve_channel_index
from meshcore import EventType


DEFAULT_CHANNEL = "sports"
DEFAULT_DELAY = 5.0
DEFAULT_COUNT = 25
DEFAULT_LOOKAROUND_DAYS = 1

PACKET_SAFETY_BYTES = 12
MAX_PACKET_BYTES = max(40, MAX_MSG_LEN - PACKET_SAFETY_BYTES)

ESPN_LEAGUES = {
    "nfl":   ("football", "nfl", "NFL"),
    "nba":   ("basketball", "nba", "NBA"),
    "ncaam": ("basketball", "mens-college-basketball", "NCAAM"),
    "nhl":   ("hockey", "nhl", "NHL"),
    "mlb":   ("baseball", "mlb", "MLB"),
}

LEAGUE_EMOJIS = {
    "NFL": "🏈",
    "NBA": "🏀",
    "NCAAM": "🏀",
    "NHL": "🏒",
    "MLB": "⚾",
    "MiLB": "⚾",
}

TEAM_EMOJIS_BY_LEAGUE = {
    "mlb": {
        "ARI": "🐍", "ATL": "🪓", "BAL": "🐦", "BOS": "🧦",
        "CHC": "🐻", "CWS": "🧦", "CIN": "🔴", "CLE": "🪽",
        "COL": "⛰️", "DET": "🐅", "HOU": "🚀", "KC": "👑",
        "LAA": "😇", "LAD": "🌴", "MIA": "🐟", "MIL": "🍺",
        "MIN": "👯", "NYM": "🍎", "NYY": "🎩", "ATH": "🅰️",
        "OAK": "🅰️", "PHI": "🔔", "PIT": "☠️", "SD": "🌊",
        "SEA": "⚓", "SF": "🌉", "STL": "🐦", "TB": "☀️",
        "TEX": "🤠", "TOR": "🐦", "WSH": "🏛️",
    },
    "nfl": {
        "CIN": "🐅", "CLE": "🟤", "DET": "🦁", "CHI": "🐻",
        "PIT": "⚙️", "BAL": "🐦‍⬛", "BUF": "🦬", "KC": "🏹",
        "DAL": "⭐", "GB": "🧀", "PHI": "🦅", "SF": "⛏️",
    },
    "nba": {
        "CLE": "⚔️", "TOR": "🦖", "BOS": "☘️", "CHI": "🐂",
        "DET": "🔩", "MIL": "🦌", "NYK": "🗽", "LAL": "🎬",
        "GSW": "🌉", "MIA": "🔥", "OKC": "⚡", "PHX": "☀️",
    },
    "nhl": {
        "CBJ": "💥", "DET": "🪽", "TOR": "🍁", "PIT": "🐧",
        "BOS": "🐻", "CHI": "🐦", "BUF": "🦬", "TB": "⚡",
    },
    "ncaam": {
        "DAY": "✈️", "CIN": "🐾", "OSU": "🌰", "OHST": "🌰",
        "XAV": "⚔️", "CSU": "🟢", "CLEV": "🟢",
    },
}

NICKNAME_EMOJIS = {
    "bengals": "🐅", "browns": "🟤", "cavaliers": "⚔️",
    "blue jackets": "💥", "reds": "🔴", "guardians": "🪽",
    "dragons": "🐉", "clippers": "🚢", "bison": "🦬", "bisons": "🦬",
    "cubs": "🐻", "tigers": "🐅", "blue jays": "🐦", "flyers": "✈️",
    "buckeyes": "🌰", "bearcats": "🐾", "musketeers": "⚔️",
    "vikings": "⚔️", "rockets": "🚀", "bobcats": "🐾", "penguins": "🐧",
}

OHIO_MAJOR_TEAMS = {
    "nfl": [
        {"abbrs": {"CIN"}, "terms": ["bengals", "cincinnati bengals"], "emoji": "🐅"},
        {"abbrs": {"CLE"}, "terms": ["browns", "cleveland browns"], "emoji": "🟤"},
    ],
    "nba": [
        {"abbrs": {"CLE"}, "terms": ["cavaliers", "cleveland cavaliers"], "emoji": "⚔️"},
    ],
    "nhl": [
        {"abbrs": {"CBJ"}, "terms": ["blue jackets", "columbus blue jackets"], "emoji": "💥"},
    ],
    "mlb": [
        {"abbrs": {"CIN"}, "terms": ["reds", "cincinnati reds"], "emoji": "🔴"},
        {"abbrs": {"CLE"}, "terms": ["guardians", "cleveland guardians"], "emoji": "🪽"},
    ],
    "ncaam": [
        {"abbrs": {"DAY"}, "terms": ["dayton flyers", "dayton"], "emoji": "✈️"},
        {"abbrs": {"CIN"}, "terms": ["cincinnati bearcats", "cincinnati"], "emoji": "🐾"},
        {"abbrs": {"OSU", "OHST"}, "terms": ["ohio state buckeyes", "ohio state"], "emoji": "🌰"},
        {"abbrs": {"XAV"}, "terms": ["xavier musketeers", "xavier"], "emoji": "⚔️"},
        {"abbrs": {"CSU", "CLEV"}, "terms": ["cleveland state vikings", "cleveland state"], "emoji": "🟢"},
    ],
}

MILB_TEAMS = [
    {"label": "🐉Dragons", "short": "DAY", "name": "Dayton Dragons", "sportId": 13},
    {"label": "🚢Clippers", "short": "CLP", "name": "Columbus Clippers", "sportId": 11},
]

MLB_STATS_BASE = "https://statsapi.mlb.com/api/v1"


def clean_text(s: str) -> str:
    s = str(s or "")
    s = re.sub(r"\s+", " ", s).strip()
    return s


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
    preserve_newlines: bool = False
) -> str:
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


def shorten(s: str, max_bytes: int = MAX_PACKET_BYTES) -> str:
    return truncate_utf8(s, max_bytes)


def today_yyyymmdd() -> str:
    return datetime.now().strftime("%Y%m%d")


def parse_date_yyyymmdd(s: str) -> datetime:
    return datetime.strptime(s, "%Y%m%d")


def bundle_messages(messages: list[str], max_bytes: int = MAX_PACKET_BYTES, max_lines: int = 3) -> list[str]:
    bundles = []
    current_lines = []
    current_size = 0

    for msg in messages:
        line = truncate_utf8(msg.strip(), max_bytes)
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


def espn_scoreboard_url(league_key: str) -> str:
    sport, league, _ = ESPN_LEAGUES[league_key]
    return f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard"


def fetch_espn_events(league_key: str, date_yyyymmdd: str, limit: int = 50) -> list[dict]:
    params = {"limit": limit, "dates": date_yyyymmdd}

    if league_key == "ncaam":
        params["groups"] = "50"

    r = requests.get(espn_scoreboard_url(league_key), params=params, timeout=10)
    r.raise_for_status()
    return r.json().get("events", [])


def get_competitors(event: dict):
    comp = event.get("competitions", [{}])[0]
    competitors = comp.get("competitors", [])

    if len(competitors) < 2:
        return None, None

    away = None
    home = None

    for c in competitors:
        if c.get("homeAway") == "away":
            away = c
        elif c.get("homeAway") == "home":
            home = c

    if away is None or home is None:
        away, home = competitors[0], competitors[1]

    return away, home


def team_abbrev(c: dict) -> str:
    team = c.get("team", {})
    return clean_text(
        team.get("abbreviation")
        or team.get("shortDisplayName")
        or team.get("displayName")
        or "???"
    ).upper()


def team_text(c: dict) -> str:
    team = c.get("team", {})
    parts = [
        team.get("abbreviation", ""),
        team.get("shortDisplayName", ""),
        team.get("displayName", ""),
        team.get("name", ""),
        team.get("location", ""),
    ]
    return clean_text(" ".join(parts)).lower()


def team_score(c: dict) -> str:
    score = c.get("score")
    if score is None or score == "":
        return "-"
    return str(score)


def emoji_from_text(text: str) -> str:
    text = clean_text(text).lower()

    for nickname, emoji in NICKNAME_EMOJIS.items():
        if nickname in text:
            return emoji

    return ""


def ohio_team_match(league_key: str, competitor: dict) -> bool:
    abbr = team_abbrev(competitor)
    text = team_text(competitor)

    for team in OHIO_MAJOR_TEAMS.get(league_key, []):
        if abbr in team["abbrs"]:
            return True
        for term in team["terms"]:
            if term.lower() in text:
                return True

    return False


def get_team_emoji(league_key: str, competitor: dict) -> str:
    abbr = team_abbrev(competitor)
    text = team_text(competitor)

    league_emojis = TEAM_EMOJIS_BY_LEAGUE.get(league_key, {})
    if abbr in league_emojis:
        return league_emojis[abbr]

    for team in OHIO_MAJOR_TEAMS.get(league_key, []):
        if abbr in team["abbrs"]:
            return team.get("emoji", "")
        for term in team["terms"]:
            if term.lower() in text:
                return team.get("emoji", "")

    return emoji_from_text(text)


def decorated_abbrev(league_key: str, competitor: dict) -> str:
    emoji = get_team_emoji(league_key, competitor)
    abbr = team_abbrev(competitor)

    return f"{emoji}{abbr}" if emoji else abbr


def event_matches_ohio(league_key: str, event: dict) -> bool:
    away, home = get_competitors(event)
    if away is None or home is None:
        return False

    return ohio_team_match(league_key, away) or ohio_team_match(league_key, home)


def event_status(event: dict) -> str:
    status = event.get("status", {})
    stype = status.get("type", {})
    state = stype.get("state", "")

    if state == "post":
        return "Final"

    if state == "in":
        return (
            stype.get("shortDetail")
            or status.get("displayClock")
            or "Live"
        )

    return (
        stype.get("shortDetail")
        or stype.get("detail")
        or "Scheduled"
    )


def compact_status(status: str) -> str:
    status = clean_text(status)
    status = status.replace(" - ", "-")
    status = status.replace(" PM", "PM").replace(" AM", "AM")
    return status


def status_emoji(status: str) -> str:
    s = status.lower()

    if "final" in s:
        return "✅"
    if "halftime" in s or "half" in s:
        return "⏸️"
    if "live" in s or "q" in s or "period" in s or "inning" in s or "top" in s or "bottom" in s:
        return "🔴"
    if "postponed" in s or "delay" in s:
        return "⚠️"

    return "🕒"


def format_espn_event(league_key: str, league_label: str, event: dict) -> str | None:
    away, home = get_competitors(event)
    if away is None or home is None:
        return None

    sport_icon = LEAGUE_EMOJIS.get(league_label, "🏟️")
    away_abbr = decorated_abbrev(league_key, away)
    home_abbr = decorated_abbrev(league_key, home)
    away_score = team_score(away)
    home_score = team_score(home)

    status = compact_status(event_status(event))
    stat_icon = status_emoji(status)
    label = f"{sport_icon}{league_label}"

    if away_score == "-" and home_score == "-":
        msg = f"{label} {stat_icon}{status}: {away_abbr} @ {home_abbr}"
    else:
        msg = f"{label} {stat_icon}{status}: {away_abbr} {away_score} @ {home_abbr} {home_score}"

    return shorten(msg)


def fetch_ohio_major_scores(date_yyyymmdd: str, count: int) -> list[str]:
    messages = []

    for league_key in ESPN_LEAGUES:
        _, _, league_label = ESPN_LEAGUES[league_key]

        print(f"Fetching {league_label}... ", end="", flush=True)
        try:
            events = fetch_espn_events(league_key, date_yyyymmdd, limit=80)
        except Exception as e:
            print(f"FAILED: {e}")
            continue

        found = 0
        for event in events:
            if not event_matches_ohio(league_key, event):
                continue

            msg = format_espn_event(league_key, league_label, event)
            if msg:
                messages.append(msg)
                found += 1

        print(f"{found} Ohio game(s)")

        if len(messages) >= count:
            break

    return messages[:count]


def statsapi_get(path: str, params: dict) -> dict:
    url = f"{MLB_STATS_BASE}{path}"
    r = requests.get(url, params=params, timeout=10)
    r.raise_for_status()
    return r.json()


def discover_milb_team_id(team_name: str) -> int | None:
    data = statsapi_get("/teams", {
        "sportIds": "11,12,13,14",
        "activeStatus": "Y",
    })

    want = team_name.lower()

    for team in data.get("teams", []):
        name = clean_text(team.get("name", "")).lower()
        team_name_full = clean_text(team.get("teamName", "")).lower()
        club_name = clean_text(team.get("clubName", "")).lower()

        haystack = " ".join([name, team_name_full, club_name])
        if want in haystack:
            return team.get("id")

    return None


def fetch_milb_schedule_for_team(team_id: int, sport_id: int, start_date: str, end_date: str) -> list[dict]:
    data = statsapi_get("/schedule", {
        "teamId": str(team_id),
        "sportId": str(sport_id),
        "startDate": start_date,
        "endDate": end_date,
        "hydrate": "linescore",
    })

    games = []
    for date_block in data.get("dates", []):
        games.extend(date_block.get("games", []))

    return games


def short_milb_name(name: str) -> str:
    name = clean_text(name)

    aliases = {
        "Dayton Dragons": "🐉DAY",
        "Columbus Clippers": "🚢CLP",
    }

    if name in aliases:
        return aliases[name]

    lower = name.lower()
    emoji = emoji_from_text(lower)

    parts = name.split()
    abbr = parts[-1][:3].upper() if len(parts) >= 2 else name[:3].upper()

    return f"{emoji}{abbr}" if emoji else abbr


def fmt_local_game_time(game_dt: str) -> str:
    if not game_dt:
        return "TBD"

    try:
        dt = datetime.fromisoformat(game_dt.replace("Z", "+00:00"))
        local = dt.astimezone()
        return local.strftime("%a %I:%M%p").replace(" 0", " ")
    except Exception:
        return "TBD"


def milb_status(game: dict) -> str:
    abstract = game.get("status", {}).get("abstractGameState", "")

    if abstract == "Final":
        return "Final"

    if abstract == "Live":
        linescore = game.get("linescore", {})
        inning = linescore.get("currentInningOrdinal")
        half = linescore.get("inningHalf")
        if inning and half:
            return f"{half} {inning}"
        return "Live"

    return fmt_local_game_time(game.get("gameDate"))


def format_milb_game(label: str, short: str, game: dict) -> str:
    teams = game.get("teams", {})
    away = teams.get("away", {})
    home = teams.get("home", {})

    away_name = away.get("team", {}).get("name", "Away")
    home_name = home.get("team", {}).get("name", "Home")

    away_abbr = short_milb_name(away_name)
    home_abbr = short_milb_name(home_name)

    away_score = away.get("score")
    home_score = home.get("score")

    status = compact_status(milb_status(game))
    stat_icon = status_emoji(status)

    if away_score is None or home_score is None:
        msg = f"⚾MiLB {stat_icon}{status}: {away_abbr} @ {home_abbr}"
    else:
        msg = f"⚾MiLB {stat_icon}{status}: {away_abbr} {away_score} @ {home_abbr} {home_score}"

    return shorten(msg)


def fetch_ohio_milb_scores(date_yyyymmdd: str, lookaround_days: int) -> list[str]:
    messages = []

    center = parse_date_yyyymmdd(date_yyyymmdd)
    start = (center - timedelta(days=lookaround_days)).strftime("%Y-%m-%d")
    end = (center + timedelta(days=lookaround_days)).strftime("%Y-%m-%d")

    for team in MILB_TEAMS:
        print(f"Fetching MiLB {team['label']}... ", end="", flush=True)

        try:
            team_id = discover_milb_team_id(team["name"])
            if not team_id:
                print("FAILED: team ID not found")
                continue

            games = fetch_milb_schedule_for_team(team_id, team["sportId"], start, end)
        except Exception as e:
            print(f"FAILED: {e}")
            continue

        target_date = center.strftime("%Y-%m-%d")
        today_games = [
            g for g in games
            if clean_text(g.get("officialDate", "")) == target_date
        ]

        chosen = today_games or games[:1]

        for game in chosen:
            messages.append(format_milb_game(team["label"], team["short"], game))

        print(f"{len(chosen)} game(s)")

    return messages


async def broadcast(channel_key: str, date_yyyymmdd: str, count: int,
                    dry_run: bool, delay: float, bundle: bool,
                    include_major: bool, include_milb: bool,
                    lookaround_days: int):

    print(f"\n{'='*56}")
    print("  🏟️ MeshCore Ohio Sports Broadcast")
    print(f"  {datetime.now().strftime('%Y-%m-%d %H:%M')}")
    print(f"  Date    : {date_yyyymmdd}")
    print(f"  Channel : {channel_key.upper()}")
    print(f"  Count   : {count}")
    print(f"  Major   : {include_major}")
    print(f"  MiLB    : {include_milb}")
    print(f"  Bundle  : {bundle}")
    print(f"  Dry run : {dry_run}")
    print(f"{'='*56}\n")

    messages = []

    header_date = (
        datetime.strptime(date_yyyymmdd, "%Y%m%d").strftime("%b %-d")
        if os.name != "nt"
        else datetime.strptime(date_yyyymmdd, "%Y%m%d").strftime("%b %#d")
    )
    messages.append(f"🏟️ Ohio Sports {header_date}")

    if include_major:
        messages.extend(fetch_ohio_major_scores(date_yyyymmdd, count))

    if include_milb and len(messages) < count:
        messages.extend(fetch_ohio_milb_scores(date_yyyymmdd, lookaround_days))

    messages = messages[:count]

    if len(messages) <= 1:
        messages = [f"🏟️ Ohio Sports: No Ohio games found for {date_yyyymmdd}"]

    tx_messages = (
        bundle_messages(messages, max_lines=3)
        if bundle
        else [truncate_utf8(m, MAX_PACKET_BYTES) for m in messages]
    )

    print()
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

        print(f"Resolved '{channel_key}' → slot {idx}\n")

        for i, msg in enumerate(tx_messages):
            msg = truncate_utf8(msg, MAX_PACKET_BYTES, preserve_newlines=True)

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
    p = argparse.ArgumentParser(description="Broadcast Ohio sports scores to MeshCore")

    p.add_argument("--channel", "-c", default=DEFAULT_CHANNEL, choices=list(CHANNELS.keys()) or None)
    p.add_argument("--date", default=today_yyyymmdd(), help="Date as YYYYMMDD. Default: today")
    p.add_argument("--count", type=int, default=DEFAULT_COUNT)
    p.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    p.add_argument("--lookaround-days", type=int, default=DEFAULT_LOOKAROUND_DAYS,
                   help="For MiLB only: search +/- N days if no game today")
    p.add_argument("--major-only", action="store_true")
    p.add_argument("--milb-only", action="store_true")
    p.add_argument("--no-bundle", action="store_true")
    p.add_argument("--dry-run", action="store_true")

    args = p.parse_args()

    include_major = not args.milb_only
    include_milb = not args.major_only

    asyncio.run(broadcast(
        channel_key=args.channel,
        date_yyyymmdd=args.date,
        count=args.count,
        dry_run=args.dry_run,
        delay=args.delay,
        bundle=not args.no_bundle,
        include_major=include_major,
        include_milb=include_milb,
        lookaround_days=args.lookaround_days,
    ))


if __name__ == "__main__":
    main()