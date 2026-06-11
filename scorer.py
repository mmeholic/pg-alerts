"""
Dune Soaring Condition Scorer
Fetches Open-Meteo forecasts, scores each site, sends Pushover alert if
any site has a good window in the next 4 days.

Env vars required:
  PUSHOVER_TOKEN   — Pushover application token
  PUSHOVER_USER    — Pushover user key

Optional:
  SCORE_THRESHOLD  — minimum score to alert (default: 75)
  CONF_THRESHOLD   — minimum confidence % to alert (default: 50)
  ALERT_DAYS       — how many days ahead to check (default: 4)
  DRY_RUN          — set to "1" to print without sending (default: off)
"""

import os
import math
import datetime
import requests
import yaml

# ─── Config ───────────────────────────────────────────────────────────────────

SCORE_THRESHOLD = int(os.environ.get("SCORE_THRESHOLD", 75))
CONF_THRESHOLD  = int(os.environ.get("CONF_THRESHOLD",  50))
ALERT_DAYS      = int(os.environ.get("ALERT_DAYS",       4))
DRY_RUN         = os.environ.get("DRY_RUN", "0") == "1"

PUSHOVER_TOKEN = os.environ.get("PUSHOVER_TOKEN", "")
PUSHOVER_USER  = os.environ.get("PUSHOVER_USER",  "")

# Time decay factors for forecast confidence (index = days ahead)
TIME_DECAY = [0.95, 0.85, 0.73, 0.60, 0.48, 0.38, 0.30]

# ─── Scoring ──────────────────────────────────────────────────────────────────

def angle_diff(a: float, b: float) -> float:
    """Shortest angular distance between two bearings (0–180°)."""
    return abs(((a - b + 180 + 360) % 360) - 180)


def deg_to_cardinal(deg: float) -> str:
    dirs = ["N","NNE","NE","ENE","E","ESE","SE","SSE",
            "S","SSW","SW","WSW","W","WNW","NW","NNW"]
    return dirs[round(((deg % 360) + 360) % 360 / 22.5) % 16]


def score_hour(ws: float, wd: float, wg: float,
               precip: float, wcode: int, vis,
               site: dict) -> int:
    """Score a single forecast hour 0–100. Returns 0 for any hard block."""
    # Hard blocks
    if precip > 0.1:
        return 0
    if wcode >= 45:          # fog, any precipitation, thunderstorm
        return 0
    if vis is not None and vis < 5000:   # < 5 km visibility
        return 0
    gust_ratio = wg / ws if ws > 0.5 else 0.0
    if gust_ratio > site["max_gust_ratio"]:
        return 0

    # Speed component (0–40)
    lo, hi = site["min_mph"], site["max_mph"]
    if lo <= ws <= hi:
        speed = 40.0
    elif ws < lo:
        speed = 40.0 * math.pow(ws / lo, 1.5) * 0.5
    else:
        speed = max(0.0, 40.0 * (1 - (ws - hi) / 5.0) * 0.25)

    # Direction component (0–40)
    diff = angle_diff(wd, site["ideal_dir"])
    tol  = site["dir_tolerance"]
    if diff <= tol:
        direction = 40.0 * math.pow(math.cos(diff / tol * math.pi / 2), 0.5)
    else:
        direction = 0.0

    # Gust smoothness component (0–20)
    if gust_ratio <= 1.0:
        gust = 20.0
    else:
        gust = 20.0 * max(0.0, 1.0 - (gust_ratio - 1.0) / (site["max_gust_ratio"] - 1.0))

    return round(speed + direction + gust)


def best_window(fly_hours: list, site: dict) -> dict:
    """Find the best consecutive 3-hour flyable window. Returns dict with score, idx, hours."""
    W    = 3
    best = {"score": 0, "idx": -1, "hours": []}
    for i in range(len(fly_hours) - W + 1):
        chunk  = fly_hours[i : i + W]
        scores = [score_hour(h["ws"], h["wd"], h["wg"],
                             h["precip"], h["wcode"], h["vis"], site)
                  for h in chunk]
        if all(s > 0 for s in scores):
            avg = sum(scores) / W
            if avg > best["score"]:
                best = {"score": round(avg), "idx": i, "hours": chunk, "scores": scores}
    return best


def calc_confidence(win: dict, day_index: int) -> int:
    """Estimate forecast confidence 0–100 using time decay + wind stability proxy."""
    if not win or win["score"] == 0 or not win.get("hours"):
        return 0
    time_factor = TIME_DECAY[min(day_index, len(TIME_DECAY) - 1)]
    speeds = [h["ws"] for h in win["hours"]]
    mean   = sum(speeds) / len(speeds)
    cv     = (math.sqrt(sum((s - mean) ** 2 for s in speeds) / len(speeds)) / mean
              if mean > 0 else 0.0)
    stability = max(0.6, 1.0 - cv * 1.2)
    return round(time_factor * stability * 100)


# ─── API fetch ────────────────────────────────────────────────────────────────

def fetch_site(site: dict) -> list:
    """
    Fetch 7-day hourly forecast from Open-Meteo for a site.
    Returns list of day dicts: {date, score, conf, win, fly_hours}
    """
    params = {
        "latitude":        site["lat"],
        "longitude":       site["lon"],
        "hourly":          "windspeed_10m,winddirection_10m,windgusts_10m,"
                           "precipitation,weathercode,visibility",
        "wind_speed_unit": "mph",
        "timezone":        "America/Los_Angeles",
        "forecast_days":   7,
    }
    resp = requests.get("https://api.open-meteo.com/v1/forecast",
                        params=params, timeout=15)
    resp.raise_for_status()
    H = resp.json()["hourly"]

    # Parse hours
    hours = []
    for i, t in enumerate(H["time"]):
        hours.append({
            "hr":     int(t[11:13]),
            "date":   t[:10],
            "ws":     H["windspeed_10m"][i]    or 0.0,
            "wd":     H["winddirection_10m"][i] or 0.0,
            "wg":     H["windgusts_10m"][i]    or 0.0,
            "precip": H["precipitation"][i]    or 0.0,
            "wcode":  H["weathercode"][i]      or 0,
            "vis":    H.get("visibility", [None] * len(H["time"]))[i],
        })

    # Group into days
    now   = datetime.datetime.now()
    days  = []
    for d in range(ALERT_DAYS + 1):   # +1 so day 0 (today) is included
        target   = now + datetime.timedelta(days=d)
        date_str = target.strftime("%Y-%m-%d")
        fly_hrs  = [h for h in hours
                    if h["date"] == date_str and 8 <= h["hr"] <= 17]
        win      = best_window(fly_hrs, site)
        days.append({
            "date":      target,
            "date_str":  date_str,
            "day_index": d,
            "score":     win["score"],
            "conf":      calc_confidence(win, d),
            "win":       win,
            "fly_hours": fly_hrs,
        })
    return days


# ─── Formatting ──────────────────────────────────────────────────────────────

def format_window_time(win: dict) -> str:
    if not win or win["idx"] == -1 or not win.get("hours"):
        return "—"
    h0 = win["hours"][0]["hr"]
    h1 = win["hours"][-1]["hr"] + 1

    def fmt(h):
        if h == 0 or h == 24: return "12am"
        if h == 12:            return "12pm"
        return f"{h-12}pm" if h > 12 else f"{h}am"

    return f"{fmt(h0)}–{fmt(h1)}"


def day_label(date: datetime.datetime, day_index: int) -> str:
    if day_index == 0: return "Today"
    if day_index == 1: return "Tomorrow"
    return date.strftime("%A")   # Mon, Tue, etc.


def format_alert(hits: list) -> str:
    """Build Pushover message body from a list of (site, day) hit tuples."""
    lines = []
    for site, day in hits:
        win  = day["win"]
        hrs  = win.get("hours", [])
        avg_ws = sum(h["ws"] for h in hrs) / len(hrs) if hrs else 0
        avg_wd = sum(h["wd"] for h in hrs) / len(hrs) if hrs else 0
        max_gust = max(h["wg"] for h in hrs) if hrs else 0

        lines.append(
            f"📍 {site['name']}  ({site['drive_hrs']} hr drive)\n"
            f"   {day_label(day['date'], day['day_index'])} "
            f"{day['date'].strftime('%b %-d')} · "
            f"{format_window_time(win)}\n"
            f"   Score {day['score']}/100 · {day['conf']}% conf\n"
            f"   Wind {avg_ws:.0f} mph {deg_to_cardinal(avg_wd)} · "
            f"gusts to {max_gust:.0f} mph"
        )

    header = f"🪂 {len(hits)} site{'s' if len(hits) > 1 else ''} look flyable!\n\n"
    return header + "\n\n".join(lines)


# ─── Notification ─────────────────────────────────────────────────────────────

def send_pushover(message: str, title: str = "Dune soaring conditions") -> None:
    if DRY_RUN:
        print("[DRY RUN] Would send Pushover notification:")
        print(f"  Title: {title}")
        print(f"  Body:\n{message}")
        return

    if not PUSHOVER_TOKEN or not PUSHOVER_USER:
        print("WARNING: PUSHOVER_TOKEN or PUSHOVER_USER not set — skipping notification")
        return

    resp = requests.post("https://api.pushover.net/1/messages.json", data={
        "token":   PUSHOVER_TOKEN,
        "user":    PUSHOVER_USER,
        "title":   title,
        "message": message,
        "sound":   "bugle",
    }, timeout=10)
    resp.raise_for_status()
    print(f"Pushover sent: {resp.status_code}")


# ─── Main ─────────────────────────────────────────────────────────────────────

def main():
    # Load site configs
    with open("sites.yaml") as f:
        config = yaml.safe_load(f)
    sites = config["sites"]

    print(f"Checking {len(sites)} sites, threshold score≥{SCORE_THRESHOLD} "
          f"conf≥{CONF_THRESHOLD}%, next {ALERT_DAYS} days...")

    hits = []   # (site_dict, day_dict) tuples that meet threshold

    for site in sites:
        try:
            days = fetch_site(site)
        except requests.RequestException as e:
            print(f"  FETCH ERROR {site['name']}: {e}")
            continue

        site_hits = []
        for day in days:
            if day["day_index"] == 0:
                continue   # skip today — not enough planning time
            if day["score"] >= SCORE_THRESHOLD and day["conf"] >= CONF_THRESHOLD:
                site_hits.append(day)
                hits.append((site, day))

        # Print summary line
        best = max(days[1:], key=lambda d: d["score"]) if len(days) > 1 else None
        if best:
            print(f"  {site['name']:28s}  best={best['score']:3d}  "
                  f"conf={best['conf']:2d}%  "
                  f"{day_label(best['date'], best['day_index'])} "
                  f"{format_window_time(best['win'])}")
        else:
            print(f"  {site['name']:28s}  no data")

    print(f"\n{len(hits)} hit(s) above threshold.")

    if hits:
        # Sort by score descending
        hits.sort(key=lambda t: t[1]["score"], reverse=True)
        message = format_alert(hits)
        print("\n--- Notification preview ---")
        print(message)
        print("----------------------------\n")
        send_pushover(message)
    else:
        print("No sites meet threshold — no notification sent.")


if __name__ == "__main__":
    main()
