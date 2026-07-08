#!/usr/bin/env python3
import asyncio
import argparse
import sys
import os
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


DEFAULT_KEYS_FILE = Path(__file__).parent / "weather.keys"
WU_PWS_URL = "https://api.weather.com/v2/pws/observations/current"
WU_FORECAST_URL = "https://api.weather.com/v3/wx/forecast/daily/5day"

DEFAULT_CHANNEL = "meshhams"
DEFAULT_DELAY = 5.0


def load_config(keys_path: Path) -> dict:
    config = {"wu_api_key": "", "stations": []}

    if not keys_path.exists():
        print(f"WARNING: Config file not found: {keys_path}", file=sys.stderr)
        return config

    with open(keys_path, "r") as f:
        for ln, raw in enumerate(f, 1):
            line = raw.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue

            key, _, val = line.partition("=")
            key, val = key.strip().upper(), val.strip()

            if key == "WU_API_KEY":
                config["wu_api_key"] = val

            elif key == "STATION":
                parts = [p.strip() for p in val.split("|")]
                if len(parts) >= 2:
                    config["stations"].append({"id": parts[0], "label": parts[1]})
                elif parts and parts[0]:
                    config["stations"].append({"id": parts[0], "label": parts[0]})

    return config


def degrees_to_compass(deg) -> str:
    if deg is None:
        return "---"
    try:
        deg = float(deg)
    except (TypeError, ValueError):
        return "---"

    dirs = [
        "N", "NNE", "NE", "ENE",
        "E", "ESE", "SE", "SSE",
        "S", "SSW", "SW", "WSW",
        "W", "WNW", "NW", "NNW",
    ]
    return dirs[round(deg / 22.5) % 16]


def _num(val):
    if val is None:
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def _v(val, suffix="", default="--"):
    if val is None:
        return default
    if isinstance(val, float) and val == int(val):
        return f"{int(val)}{suffix}"
    return f"{val}{suffix}"


def now_stamp() -> str:
    return datetime.now().strftime("%I:%M %p").replace(" 0", " ")


def clamp_message(msg: str) -> str:
    return msg[:MAX_MSG_LEN]


def wx_emoji(condition: str) -> str:
    if not condition:
        return "🌡️"

    c = condition.lower()

    if "thunder" in c or "storm" in c:
        return "⛈️"
    if "snow" in c or "flurr" in c:
        return "❄️"
    if "rain" in c or "shower" in c:
        return "🌧️"
    if "drizzle" in c:
        return "🌦️"
    if "fog" in c or "mist" in c or "haze" in c:
        return "🌫️"
    if "cloud" in c or "overcast" in c:
        return "☁️"
    if "clear" in c:
        return "🌙" if datetime.now().hour < 6 or datetime.now().hour > 18 else "☀️"
    if "sun" in c or "fair" in c:
        return "☀️"

    return "🌤️"


def rain_bar(chance) -> str:
    chance = _num(chance)
    if chance is None:
        return "·"
    if chance >= 90:
        return "█"
    if chance >= 70:
        return "▆"
    if chance >= 50:
        return "▄"
    if chance >= 30:
        return "▃"
    if chance >= 10:
        return "▂"
    return "▁"


def short_day(name: str) -> str:
    if not name:
        return "Day"
    return str(name)[:3]


def format_5day_message(label: str, wx: dict) -> str:
    days = wx.get("daily", [])

    # Compact 4-day outlook designed to fit in one MeshCore packet
    lines = [f"📆 {label} 4-Day"]

    for day in days[:4]:
        emoji = wx_emoji(day.get("condition", ""))
        dow = short_day(day.get("day", ""))
        hi = _v(day.get("hi"), "")
        lo = _v(day.get("lo"), "")
        rain = _v(day.get("precip_chance"), "%")
        bar = rain_bar(day.get("precip_chance"))

        lines.append(f"{dow} {emoji}{hi}/{lo} {bar}{rain}")

    return clamp_message("\n".join(lines))


def build_alerts(wx: dict) -> list[str]:
    alerts = []

    temp = _num(wx.get("temp"))
    feels = _num(wx.get("feels_like"))
    hi = _num(wx.get("hi"))
    lo = _num(wx.get("lo"))
    rain = _num(wx.get("precip_chance"))
    wind = _num(wx.get("wind_spd"))
    gust = _num(wx.get("wind_gust"))

    if rain is not None:
        if rain >= 80:
            alerts.append("🌧️ Rain very likely")
        elif rain >= 60:
            alerts.append("🌧️ Rain likely")

    if wind is not None:
        if wind >= 25:
            alerts.append("💨 Windy conditions")
        elif wind >= 15:
            alerts.append("💨 Breezy")

    if gust is not None and gust >= 25:
        alerts.append(f"💨 Gusts near {_v(gust, 'mph')}")

    if lo is not None and lo <= 32:
        alerts.append("❄️ Freeze risk tonight")

    if temp is not None and temp <= 32:
        alerts.append("❄️ Freezing now")

    if hi is not None and hi >= 90:
        alerts.append("🔥 Hot day expected")

    if feels is not None and feels >= 95:
        alerts.append("🥵 Heat stress possible")

    return alerts


def build_outlook(wx: dict) -> str:
    rain = _num(wx.get("precip_chance"))
    wind = _num(wx.get("wind_spd"))
    hi = _num(wx.get("hi"))
    lo = _num(wx.get("lo"))

    bits = []

    if rain is not None:
        if rain >= 60:
            bits.append("wet")
        elif rain <= 20:
            bits.append("mostly dry")

    if wind is not None:
        if wind >= 20:
            bits.append("windy")
        elif wind <= 7:
            bits.append("light wind")

    if hi is not None and lo is not None:
        if hi - lo >= 25:
            bits.append("big temp swing")
        elif hi < 50:
            bits.append("cool day")
        elif hi >= 80:
            bits.append("warm day")

    return ", ".join(bits).capitalize() if bits else ""


def format_current_message(label: str, wx: dict) -> str:
    gust = ""
    if wx.get("wind_gust") and _num(wx["wind_gust"]) and _num(wx["wind_gust"]) > 0:
        gust = f" gust {_v(wx['wind_gust'], 'mph')}"

    condition = wx.get("condition", "") or "Conditions unavailable"
    emoji = wx_emoji(condition)

    lines = [
        f"{emoji} WX {label} {now_stamp()}",
        f"Now: {_v(wx.get('temp'), 'F')} (feels {_v(wx.get('feels_like'), 'F')})",
        f"{emoji} {condition}",
        f"💨 Wind {_v(wx.get('wind_spd'), 'mph')} {wx.get('wind_dir', '---')}{gust}",
    ]

    return clamp_message("\n".join(lines))


def format_detail_messages(label: str, wx: dict) -> list[str]:
    alerts = build_alerts(wx)
    outlook = build_outlook(wx)

    today_lines = [
        f"📅 {label} Today:",
        f"🌡️ High {_v(wx.get('hi'), 'F')} Low {_v(wx.get('lo'), 'F')}",
        f"💧 Humidity {_v(wx.get('humidity'), '%')}",
        f"🌧️ Rain Chance {_v(wx.get('precip_chance'), '%')}",
    ]

    if outlook:
        today_lines.append(f"Outlook: {outlook}")

    alert_lines = [f"⚠️ {label} Alerts:"]
    if alerts:
        alert_lines.extend(alerts)
    else:
        alert_lines.append("No major weather alerts")

    return [
        clamp_message("\n".join(today_lines)),
        clamp_message("\n".join(alert_lines)),
    ]


def fetch_pws_obs(station_id: str, api_key: str) -> dict | None:
    params = {
        "stationId": station_id,
        "format": "json",
        "units": "e",
        "numericPrecision": "decimal",
        "apiKey": api_key,
    }

    try:
        r = requests.get(WU_PWS_URL, params=params, timeout=10)

        if r.status_code == 204:
            print(f"No current PWS data for station {station_id} (204 No Content)", file=sys.stderr)
            return None

        r.raise_for_status()

        obs = r.json().get("observations", [])
        if not obs:
            print("no data/offline", file=sys.stderr, end="")
            return None

        return obs[0]

    except requests.exceptions.HTTPError as e:
        code = e.response.status_code if e.response else "?"
        print(f"HTTP {code}", file=sys.stderr, end="")
        return None

    except Exception as e:
        print(f"error: {e}", file=sys.stderr, end="")
        return None


def fetch_forecast(lat: float, lon: float, api_key: str) -> dict | None:
    params = {
        "geocode": f"{lat},{lon}",
        "format": "json",
        "units": "e",
        "language": "en-US",
        "apiKey": api_key,
    }

    try:
        r = requests.get(WU_FORECAST_URL, params=params, timeout=10)
        r.raise_for_status()
        j = r.json()

        hi = j.get("temperatureMax", [None])[0]
        lo = j.get("temperatureMin", [None])[0]

        if hi is None:
            hi = j.get("calendarDayTemperatureMax", [None])[0]

        # Build pseudo 5-day visual data.
        # Weather.com often stores precip chances in daypart[0]["precipChance"]
        # as day/night/day/night entries, not as top-level precipChance.
        daily = []

        day_names = j.get("dayOfWeek", [])
        his = j.get("temperatureMax", []) or j.get("calendarDayTemperatureMax", [])
        los = j.get("temperatureMin", []) or j.get("calendarDayTemperatureMin", [])
        narratives = j.get("narrative", [])

        dp_for_daily = j.get("daypart", [{}])
        if isinstance(dp_for_daily, list) and dp_for_daily:
            dp_for_daily = dp_for_daily[0]
        else:
            dp_for_daily = {}

        dp_precips = dp_for_daily.get("precipChance", [])
        dp_phrases = dp_for_daily.get("wxPhraseLong", [])

        top_precips = j.get("precipChance", [])

        for i in range(min(5, len(day_names))):
            daypart_idx = i * 2

            precip = None
            if daypart_idx < len(dp_precips):
                precip = dp_precips[daypart_idx]
            elif i < len(top_precips):
                precip = top_precips[i]

            condition_daily = ""
            if daypart_idx < len(dp_phrases) and dp_phrases[daypart_idx]:
                condition_daily = dp_phrases[daypart_idx]
            elif i < len(narratives):
                condition_daily = narratives[i]

            daily.append({
                "day": day_names[i] if i < len(day_names) else "",
                "hi": his[i] if i < len(his) else None,
                "lo": los[i] if i < len(los) else None,
                "condition": condition_daily,
                "precip_chance": precip,
            })

        dp = j.get("daypart", [{}])
        if isinstance(dp, list) and dp:
            dp = dp[0]

        idx = 0
        names = dp.get("daypartName", [])
        if isinstance(names, list) and len(names) > 0 and names[0] is None:
            idx = 1

        def _dp(field):
            arr = dp.get(field, [])
            if isinstance(arr, list) and len(arr) > idx:
                return arr[idx]
            return None

        condition = _dp("wxPhraseLong") or ""
        if len(condition) > 40:
            condition = condition[:37].rstrip() + "..."

        return {
            "hi": hi,
            "lo": lo,
            "humidity": _dp("relativeHumidity"),
            "wind_spd": _dp("windSpeed"),
            "wind_dir_deg": _dp("windDirection"),
            "wind_gust": None,
            "precip_chance": _dp("precipChance"),
            "condition": condition,
            "dp_temp": _dp("temperature"),
            "dp_heat_idx": _dp("temperatureHeatIndex"),
            "dp_wind_chill": _dp("temperatureWindChill"),
            "daily": daily,
        }

    except requests.exceptions.HTTPError as e:
        code = e.response.status_code if e.response else "?"
        print(f"forecast HTTP {code}", file=sys.stderr, end="")
        return None

    except Exception as e:
        print(f"forecast error: {e}", file=sys.stderr, end="")
        return None


def build_station_wx(station: dict, api_key: str) -> dict | None:
    obs = fetch_pws_obs(station["id"], api_key)
    if obs is None:
        return None

    imp = obs.get("imperial", {})

    lat = obs.get("lat")
    lon = obs.get("lon")

    temp = imp.get("temp")
    heat_index = imp.get("heatIndex")
    wind_chill = imp.get("windChill")
    feels_like = heat_index or wind_chill or temp

    wx = {
        "temp": temp,
        "feels_like": feels_like,
        "humidity": obs.get("humidity"),
        "wind_spd": imp.get("windSpeed"),
        "wind_dir": degrees_to_compass(obs.get("winddir")),
        "wind_gust": imp.get("windGust"),
        "hi": None,
        "lo": None,
        "precip_chance": None,
        "condition": "",
        "daily": [],
    }

    if lat is not None and lon is not None:
        fc = fetch_forecast(lat, lon, api_key)
        if fc:
            wx["hi"] = fc["hi"]
            wx["lo"] = fc["lo"]
            wx["precip_chance"] = fc["precip_chance"]
            wx["condition"] = fc["condition"]
            wx["daily"] = fc.get("daily", [])

    return wx


async def broadcast(config: dict, channel_key: str, station_filter: list,
                    dry_run: bool, delay: float):

    timestamp = datetime.now().strftime("%Y-%m-%d %I:%M %p").replace(" 0", " ")

    print(f"\n{'='*56}")
    print("  MeshCore Weather Broadcast  (Weather Underground)")
    print(f"  {timestamp}")
    print(f"  Channel : {channel_key.upper()}")
    print(f"  Delay   : {delay:.0f}s between messages")
    print(f"  Dry run : {dry_run}")
    print(f"{'='*56}\n")

    api_key = config["wu_api_key"]
    messages = []

    stations = config["stations"]

    if station_filter:
        norm = [s.upper() for s in station_filter]
        stations = [s for s in stations if s["id"].upper() in norm]

    if stations:
        print(f"Fetching {len(stations)} PWS station(s)...")
        for station in stations:
            print(f"  → {station['id']} ({station['label']})... ", end="", flush=True)

            wx = build_station_wx(station, api_key)
            if wx is None:
                print("SKIPPED")
                continue

            station_msgs = [format_current_message(station["label"], wx)]
            station_msgs.extend(format_detail_messages(station["label"], wx))

            if wx.get("daily"):
                station_msgs.append(format_5day_message(station["label"], wx))

            for msg in station_msgs:
                messages.append((station["label"], msg))

            print(f"OK [{len(station_msgs)} msg]")
            for msg in station_msgs:
                print("    ----")
                for line in msg.split("\n"):
                    print(f"    {line}")
            print()

    if not messages:
        print("\nNo messages to send.", file=sys.stderr)
        sys.exit(1)

    print(f"{len(messages)} MeshCore message(s) ready.\n")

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

        for i, (label, msg) in enumerate(messages):
            print(f"[{i + 1}/{len(messages)}] {label}")
            for line in msg.split("\n"):
                print(f"  │ {line}")

            result = await mc.commands.send_chan_msg(idx, msg)

            if result.type == EventType.ERROR:
                print(f"  ✗ Error: {result.payload}", file=sys.stderr)
            else:
                print("  ✓ Sent")

            if i < len(messages) - 1:
                print(f"  Waiting {delay:.0f}s...\n")
                await asyncio.sleep(delay)

    finally:
        await mc.disconnect()

    print(f"\n{'='*56}")
    print("  Weather broadcast complete")
    print(f"{'='*56}\n")


def main():
    p = argparse.ArgumentParser(
        description="Broadcast Weather Underground PWS weather to a MeshCore channel",
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )

    p.add_argument("--channel", "-c", default=DEFAULT_CHANNEL, choices=list(CHANNELS.keys()))
    p.add_argument("--keys", "-k", type=Path, default=DEFAULT_KEYS_FILE)
    p.add_argument("--stations", nargs="+", metavar="ID")
    p.add_argument("--delay", type=float, default=DEFAULT_DELAY)
    p.add_argument("--dry-run", action="store_true")

    args = p.parse_args()
    config = load_config(args.keys)

    if not config["wu_api_key"] or config["wu_api_key"] == "your_api_key_here":
        print(
            "ERROR: WU_API_KEY not configured.\n"
            f"  Edit {args.keys} and set your Weather Underground API key.",
            file=sys.stderr,
        )
        sys.exit(1)

    if not config["stations"]:
        print(
            "ERROR: No stations configured.\n"
            f"  Add STATION=KOHCENTE119 | Home to {args.keys}",
            file=sys.stderr,
        )
        sys.exit(1)

    asyncio.run(broadcast(
        config=config,
        channel_key=args.channel,
        station_filter=args.stations,
        dry_run=args.dry_run,
        delay=args.delay,
    ))


if __name__ == "__main__":
    main()