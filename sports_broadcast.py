#!/usr/bin/env python3
"""
sports_broadcast.py - Fetch sports scores from ESPN scoreboard endpoints
                      and broadcast compact updates to a MeshCore channel.

Compact emoji version with byte-safe multi-line bundling.
Defaults to leagues currently in season, unless --league is supplied.
"""

import asyncio
import argparse
import sys
import os
import re
from datetime import datetime
from pathlib import Path

try:
    import requests
except ImportError:
    print("Missing dependency. Run: pip install requests", file=sys.stderr)
    sys.exit(1)

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from meshcore_send import CHANNELS, MAX_MSG_LEN, connect, resolve_channel_index
from meshcore import EventType


DEFAULT_KEYS_FILE = Path(__file__).parent / "sports.keys"
DEFAULT_CHANNEL = "sports"
DEFAULT_DELAY = 5.0

PACKET_SAFETY_BYTES = 12
MAX_PACKET_BYTES = max(40, MAX_MSG_LEN - PACKET_SAFETY_BYTES)

ESPN_LEAGUES = {
    "nfl": ("football", "nfl", "NFL"),
    "ncaaf": ("football", "college-football", "NCAAF"),
    "nba": ("basketball", "nba", "NBA"),
    "ncaam": ("basketball", "mens-college-basketball", "NCAAM"),
    "wnba": ("basketball", "wnba", "WNBA"),
    "mlb": ("baseball", "mlb", "MLB"),
    "nhl": ("hockey", "nhl", "NHL"),
}


def active_leagues_today() -> list[str]:
    now = datetime.now()
    month = now.month
    day = now.day

    active = []

    # MLB: late March through October/early November
    if month in (3, 4, 5, 6, 7, 8, 9, 10) or (month == 11 and day <= 5):
        active.append("mlb")

    # NBA: October through June
    if month in (10, 11, 12, 1, 2, 3, 4, 5, 6):
        active.append("nba")

    # NHL: October through June
    if month in (10, 11, 12, 1, 2, 3, 4, 5, 6):
        active.append("nhl")

    # WNBA: May through October
    if month in (5, 6, 7, 8, 9, 10):
        active.append("wnba")

    # NFL: September through February
    if month in (9, 10, 11, 12, 1, 2):
        active.append("nfl")

    # NCAAF: late August through early January
    if month in (9, 10, 11, 12) or (month == 8 and day >= 20) or (month == 1 and day <= 15):
        active.append("ncaaf")

    # NCAAM: November through early April
    if month in (11, 12, 1, 2, 3) or (month == 4 and day <= 10):
        active.append("ncaam")

    return active


LEAGUE_EMOJIS = {
    "NFL": "🏈",
    "NCAAF": "🏈",
    "NBA": "🏀",
    "NCAAM": "🏀",
    "WNBA": "🏀",
    "MLB": "⚾",
    "NHL": "🏒",
}

TEAM_EMOJIS_BY_LEAGUE = {
    "nfl": {
        "ARI": "🐦", "ATL": "🦅", "BAL": "🐦‍⬛", "BUF": "🦬",
        "CAR": "🐆", "CHI": "🐻", "CIN": "🐅", "CLE": "🟤",
        "DAL": "⭐", "DEN": "🐴", "DET": "🦁", "GB": "🧀",
        "HOU": "🐂", "IND": "🐎", "JAX": "🐆", "KC": "🏹",
        "LV": "☠️", "LAC": "⚡", "LAR": "🐏", "MIA": "🐬",
        "MIN": "⚔️", "NE": "🇺🇸", "NO": "⚜️", "NYG": "🗽",
        "NYJ": "✈️", "PHI": "🦅", "PIT": "⚙️", "SF": "⛏️",
        "SEA": "🦅", "TB": "🏴‍☠️", "TEN": "⚔️", "WAS": "🏛️",
    },
    "nba": {
        "ATL": "🦅", "BOS": "☘️", "BKN": "🌉", "CHA": "🐝",
        "CHI": "🐂", "CLE": "⚔️", "DAL": "🐴", "DEN": "⛰️",
        "DET": "🔩", "GS": "🌉", "GSW": "🌉", "HOU": "🚀",
        "IND": "🏁", "LAC": "⛵", "LAL": "🎬", "MEM": "🐻",
        "MIA": "🔥", "MIL": "🦌", "MIN": "🐺", "NO": "🪽",
        "NOP": "🪽", "NY": "🗽", "NYK": "🗽", "OKC": "⚡",
        "ORL": "✨", "PHI": "🔔", "PHX": "☀️", "POR": "🔥",
        "SAC": "👑", "SA": "⚙️", "SAS": "⚙️", "TOR": "🦖",
        "UTA": "🎷", "WAS": "🧙",
    },
    "wnba": {
        "ATL": "🦅", "CHI": "🌌", "CONN": "☀️", "CON": "☀️",
        "DAL": "🪽", "GS": "🌉", "GSW": "🌉", "IND": "🔥",
        "LA": "⭐", "LAS": "⭐", "LVA": "♠️", "MIN": "🐺",
        "NY": "🗽", "NYL": "🗽", "PHX": "☀️", "SEA": "🌊",
        "WAS": "🧙",
    },
    "nhl": {
        "ANA": "🦆", "ARI": "🐺", "BOS": "🐻", "BUF": "🦬",
        "CAR": "🌀", "CBJ": "💥", "CGY": "🔥", "CHI": "🐦",
        "COL": "🏔️", "DAL": "⭐", "DET": "🪽", "EDM": "🛢️",
        "FLA": "🐆", "LA": "👑", "LAK": "👑", "MIN": "🌲",
        "MTL": "🇨🇦", "NJ": "😈", "NJD": "😈", "NSH": "🐯",
        "NYI": "🏝️", "NYR": "🗽", "OTT": "🏛️", "PHI": "✈️",
        "PIT": "🐧", "SEA": "🦑", "SJ": "🦈", "SJS": "🦈",
        "STL": "🎵", "TB": "⚡", "TBL": "⚡", "TOR": "🍁",
        "UTA": "🏔️", "VAN": "🐋", "VGK": "⚔️", "WSH": "🦅",
        "WPG": "✈️",
    },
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
    "ncaam": {
        "DAY": "✈️", "CIN": "🐾", "OSU": "🌰", "OHST": "🌰",
        "XAV": "⚔️", "CSU": "🟢", "CLEV": "🟢",
        "AKR": "🦘", "BGSU": "🟠", "M-OH": "🦅", "MIAOH": "🦅",
        "OHIO": "🐾", "TOL": "🚀", "WRST": "🐺", "YSU": "🐧",
        "DUKE": "😈", "UNC": "🐏", "UK": "🐱", "KU": "🐦",
        "UCONN": "🐺", "CONN": "🐺", "PUR": "🚂", "MSU": "⚔️",
        "MICH": "〽️", "IU": "🔴", "TENN": "🍊", "AUB": "🐅",
        "ALA": "🐘", "ARIZ": "🐱", "GONZ": "🐶", "HOU": "🐾",
    },
    "ncaaf": {
        "OSU": "🌰", "OHST": "🌰", "CIN": "🐾", "M-OH": "🦅",
        "MIAOH": "🦅", "OHIO": "🐾", "TOL": "🚀", "BGSU": "🟠",
        "AKR": "🦘", "KENT": "⚡", "MICH": "〽️", "MSU": "⚔️",
        "ND": "☘️", "PSU": "🦁", "ALA": "🐘", "AUB": "🐅",
        "UGA": "🐶", "TENN": "🍊", "TEX": "🤘", "OU": "🛻",
        "OKLA": "🛻", "USC": "⚔️", "ORE": "🦆", "WASH": "🐺",
        "LSU": "🐅", "FLA": "🐊", "FSU": "🍢", "MIA": "🌀",
    },
}

NICKNAME_EMOJIS = {
    "bengals": "🐅", "browns": "🟤", "cavaliers": "⚔️",
    "blue jackets": "💥", "reds": "🔴", "guardians": "🪽",
    "dragons": "🐉", "clippers": "🚢", "bison": "🦬", "bisons": "🦬",
    "cubs": "🐻", "tigers": "🐅", "blue jays": "🐦", "flyers": "✈️",
    "buckeyes": "🌰", "bearcats": "🐾", "musketeers": "⚔️",
    "vikings": "⚔️", "rockets": "🚀", "bobcats": "🐾", "penguins": "🐧",
    "hawks": "🦅", "eagles": "🦅", "falcons": "🦅", "panthers": "🐆",
    "lions": "🦁", "bears": "🐻", "wolves": "🐺", "wildcats": "🐱",
    "cardinals": "🐦", "orioles": "🐦", "pirates": "☠️", "raiders": "☠️",
    "kings": "👑", "royals": "👑", "knights": "⚔️", "warriors": "🌉",
    "raptors": "🦖", "bulls": "🐂", "bucks": "🦌", "heat": "🔥",
    "magic": "✨", "thunder": "⚡", "lightning": "⚡", "stars": "⭐",
    "mariners": "⚓", "sharks": "🦈", "ducks": "🦆", "devils": "😈",
    "hurricanes": "🌀", "avalanche": "🏔️", "maple leafs": "🍁",
    "rangers": "🗽", "islanders": "🏝️", "senators": "🏛️",
    "capitals": "🦅", "jets": "✈️", "canucks": "🐋", "predators": "🐯",
    "bruins": "🐻", "sabres": "🦬", "flames": "🔥", "oilers": "🛢️",
    "marlins": "🐟", "dodgers": "🌴", "angels": "😇", "yankees": "🎩",
    "mets": "🍎", "astros": "🚀", "padres": "🌊",
    "giants": "🌉", "athletics": "🅰️", "white sox": "🧦", "red sox": "🧦",
    "brewers": "🍺", "twins": "👯", "diamondbacks": "🐍",
    "braves": "🪓", "rockies": "⛰️", "nationals": "🏛️",
    "chiefs": "🏹", "cowboys": "⭐", "broncos": "🐴", "packers": "🧀",
    "texans": "🐂", "colts": "🐎", "jaguars": "🐆", "chargers": "⚡",
    "rams": "🐏", "dolphins": "🐬", "patriots": "🇺🇸",
    "saints": "⚜️", "seahawks": "🦅", "buccaneers": "🏴‍☠️",
    "titans": "⚔️", "commanders": "🏛️", "wizards": "🧙",
    "celtics": "☘️", "nets": "🌉", "hornets": "🐝", "mavericks": "🐴",
    "nuggets": "⛰️", "pistons": "🔩", "pacers": "🏁", "lakers": "🎬",
    "grizzlies": "🐻", "pelicans": "🪽", "knicks": "🗽", "suns": "☀️",
    "trail blazers": "🔥", "jazz": "🎷", "spurs": "⚙️",
    "aces": "♠️", "liberty": "🗽", "fever": "🔥", "lynx": "🐺",
    "storm": "🌊", "mercury": "☀️", "sparks": "⭐", "wings": "🪽",
}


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


def shorten(s: str, max_len: int = MAX_PACKET_BYTES) -> str:
    return truncate_utf8(s, max_len)


def compact_status(status: str) -> str:
    status = clean_text(status)
    status = status.replace(" - ", "-")
    status = status.replace(" PM", "PM").replace(" AM", "AM")
    return status


def load_config(keys_path: Path) -> dict:
    config = {"leagues": [], "teams": [], "limit": 12}

    if not keys_path.exists():
        print(f"WARNING: Config file not found: {keys_path}", file=sys.stderr)
        print(f"  Using active leagues: {', '.join(active_leagues_today()).upper()}", file=sys.stderr)
        config["leagues"] = active_leagues_today()
        return config

    with open(keys_path, "r") as f:
        for ln, raw in enumerate(f, 1):
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue

            key, _, val = line.partition("=")
            key, val = key.strip().upper(), val.strip()

            if key == "LEAGUE":
                league = val.lower()
                if league in ESPN_LEAGUES:
                    config["leagues"].append(league)
                else:
                    print(f"Bad LEAGUE on line {ln}: {val}", file=sys.stderr)

            elif key == "TEAM":
                config["teams"].append(val.upper())

            elif key == "LIMIT":
                try:
                    config["limit"] = int(val)
                except ValueError:
                    print(f"Bad LIMIT on line {ln}", file=sys.stderr)

    if not config["leagues"]:
        config["leagues"] = active_leagues_today()

    return config


def scoreboard_url(league_key: str) -> str:
    sport, league, _ = ESPN_LEAGUES[league_key]
    return f"https://site.api.espn.com/apis/site/v2/sports/{sport}/{league}/scoreboard"


def fetch_scoreboard(league_key: str, limit: int = 12) -> list[dict]:
    params = {"limit": limit}

    if league_key in ("ncaaf", "ncaam"):
        params["groups"] = "100"

    r = requests.get(scoreboard_url(league_key), params=params, timeout=10)
    r.raise_for_status()
    return r.json().get("events", [])


def get_competitors(event: dict):
    comp = event.get("competitions", [{}])[0]
    competitors = comp.get("competitors", [])

    if len(competitors) < 2:
        return None, None, comp

    away = None
    home = None

    for c in competitors:
        if c.get("homeAway") == "away":
            away = c
        elif c.get("homeAway") == "home":
            home = c

    if away is None or home is None:
        away, home = competitors[0], competitors[1]

    return away, home, comp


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


def get_team_emoji(league_key: str, competitor: dict) -> str:
    abbr = team_abbrev(competitor)
    text = team_text(competitor)

    league_emojis = TEAM_EMOJIS_BY_LEAGUE.get(league_key, {})
    if abbr in league_emojis:
        return league_emojis[abbr]

    return emoji_from_text(text)


def decorated_abbrev(league_key: str, competitor: dict) -> str:
    emoji = get_team_emoji(league_key, competitor)
    abbr = team_abbrev(competitor)
    return f"{emoji}{abbr}" if emoji else abbr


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


def event_status(event: dict) -> tuple[str, bool]:
    status = event.get("status", {})
    stype = status.get("type", {})
    short = stype.get("shortDetail") or status.get("displayClock") or ""
    state = stype.get("state") or ""

    if state == "post":
        return "Final", True

    if state == "in":
        return short or "Live", False

    return stype.get("shortDetail") or stype.get("detail") or "Scheduled", False


def format_game_message(league_key: str, league_label: str, event: dict) -> str | None:
    away, home, _ = get_competitors(event)
    if away is None or home is None:
        return None

    sport_icon = LEAGUE_EMOJIS.get(league_label, "🏟️")
    label = f"{sport_icon}{league_label}"

    away_abbr = decorated_abbrev(league_key, away)
    home_abbr = decorated_abbrev(league_key, home)
    away_score = team_score(away)
    home_score = team_score(home)

    status, _ = event_status(event)
    status = compact_status(status)
    stat_icon = status_emoji(status)

    if away_score == "-" and home_score == "-":
        msg = f"{label} {stat_icon}{status}: {away_abbr} @ {home_abbr}"
    else:
        msg = f"{label} {stat_icon}{status}: {away_abbr} {away_score} @ {home_abbr} {home_score}"

    return shorten(msg)


def event_matches_teams(event: dict, wanted: set[str]) -> bool:
    if not wanted:
        return True

    away, home, _ = get_competitors(event)
    if away is None or home is None:
        return False

    return team_abbrev(away) in wanted or team_abbrev(home) in wanted


def bundle_messages(
    messages: list[tuple[str, str]],
    max_bytes: int = MAX_PACKET_BYTES,
    max_lines: int = 3
) -> list[str]:
    bundles = []
    current_lines = []
    current_size = 0

    for _, msg in messages:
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


async def broadcast(config: dict, channel_key: str, leagues: list[str],
                    teams: list[str], dry_run: bool, delay: float):

    selected_leagues = leagues or [
        lg for lg in config["leagues"]
        if lg in active_leagues_today()
]
    wanted_teams = {t.upper() for t in (teams or config["teams"])}
    messages = []

    timestamp = datetime.now().strftime("%Y-%m-%d %H:%M")

    print(f"\n{'='*56}")
    print("  🏟️ MeshCore Sports Broadcast  (ESPN scoreboard)")
    print(f"  {timestamp}")
    print(f"  Channel : {channel_key.upper()}")
    print(f"  Leagues : {', '.join(selected_leagues).upper()}")
    print(f"  Teams   : {', '.join(wanted_teams) if wanted_teams else '(all)'}")
    print(f"  Dry run : {dry_run}")
    print(f"{'='*56}\n")

    for league_key in selected_leagues:
        if league_key not in ESPN_LEAGUES:
            print(f"Skipping unknown league: {league_key}", file=sys.stderr)
            continue

        _, _, league_label = ESPN_LEAGUES[league_key]

        print(f"Fetching {league_label} scores... ", end="", flush=True)
        try:
            events = fetch_scoreboard(league_key, config["limit"])
        except Exception as e:
            print(f"FAILED: {e}")
            continue

        print(f"{len(events)} event(s)")

        for event in events:
            if not event_matches_teams(event, wanted_teams):
                continue

            msg = format_game_message(league_key, league_label, event)
            if msg:
                messages.append((league_label, msg))
                print(f"  {msg}")

        print()

    if not messages:
        print("No matching games found.")
        return

    bundles = bundle_messages(messages, max_lines=3)

    print(f"{len(bundles)} MeshCore message(s) ready.\n")

    for msg in bundles:
        print("----")
        print(msg)

    print()

    if dry_run:
        print("-- Dry run complete, nothing transmitted --")
        return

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
            print(
                f"Could not find channel '{desired['name']}' on device.\n"
                f"Run: python meshcore_send.py --list-channels",
                file=sys.stderr,
            )
            sys.exit(1)

        print(f"Resolved '{channel_key}' → slot {idx}\n")

        for i, msg in enumerate(bundles):
            msg = truncate_utf8(msg, MAX_PACKET_BYTES, preserve_newlines=True)

            print(f"[{i+1}/{len(bundles)}]")
            for line in msg.split("\n"):
                print(f"  │ {line}")

            result = await mc.commands.send_chan_msg(idx, msg)

            if result.type == EventType.ERROR:
                print(f"  ✗ Error: {result.payload}", file=sys.stderr)
            else:
                print("  ✓ Sent")

            if i < len(bundles) - 1:
                print(f"  Waiting {delay:.0f}s...\n")
                await asyncio.sleep(delay)

    finally:
        await mc.disconnect()

    print(f"\n{'='*56}")
    print("  Sports broadcast complete")
    print(f"{'='*56}\n")


def main():
    p = argparse.ArgumentParser(
        description="Broadcast sports scores to a MeshCore channel"
    )

    p.add_argument("--channel", "-c", default=DEFAULT_CHANNEL, choices=list(CHANNELS.keys()) or None)
    p.add_argument("--keys", "-k", type=Path, default=DEFAULT_KEYS_FILE)
    p.add_argument("--league", action="append", choices=list(ESPN_LEAGUES.keys()))
    p.add_argument("--teams", nargs="+")
    p.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    p.add_argument("--dry-run", action="store_true")

    args = p.parse_args()
    config = load_config(args.keys)

    asyncio.run(broadcast(
        config=config,
        channel_key=args.channel,
        leagues=args.league,
        teams=args.teams,
        dry_run=args.dry_run,
        delay=args.delay,
    ))


if __name__ == "__main__":
    main()