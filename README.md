# 🪂 Dune Soaring Alerts

Daily weather checker for coastal Oregon/Washington dune soaring sites.
Sends a Pushover notification to your iPhone when conditions look flyable.

## How it works

GitHub Actions runs `scorer.py` every morning at 8am Pacific. It fetches
7-day forecasts from Open-Meteo for each site in `sites.yaml`, scores the
best 3-hour flying window (8am–5pm) for each of the next 4 days, and sends
a Pushover push notification if any site scores ≥ 75/100 with ≥ 50% forecast
confidence.

## Setup

### 1. Fork or clone this repo to your GitHub account

### 2. Get Pushover
- Buy the Pushover app at https://pushover.net ($5 one-time)
- Log in and note your **User Key** from the dashboard
- Create a new Application → note the **API Token**

### 3. Add secrets to your GitHub repo
Go to your repo → Settings → Secrets and variables → Actions → New repository secret

| Secret name      | Value                     |
|-----------------|---------------------------|
| `PUSHOVER_TOKEN` | Your Pushover app token   |
| `PUSHOVER_USER`  | Your Pushover user key    |

### 4. Enable Actions
Go to the Actions tab in your repo and confirm workflows are enabled.

### 5. Test it manually
Actions tab → "Check dune soaring conditions" → Run workflow → check "Dry run"

This will run the scorer without sending a real notification, so you can
see the output in the Actions log.

## Files

| File | Purpose |
|------|---------|
| `scorer.py` | Main script — fetches forecasts, scores, sends alert |
| `sites.yaml` | Site configs — edit to tune wind params per site |
| `requirements.txt` | Python deps |
| `.github/workflows/check-conditions.yml` | Schedule config |
| `dune-soaring-dashboard.html` | Manual "check now" dashboard (open in browser) |

## Tuning

Edit `sites.yaml` to adjust per-site parameters as you gain experience at
each location. Key fields:

- `ideal_dir` — the wind bearing (degrees FROM) that produces best lift
- `dir_tolerance` — how many degrees off-ideal is still flyable
- `min_mph` / `max_mph` — your comfortable wind range
- `max_gust_ratio` — max acceptable gust/steady ratio (1.25 = gusts ≤ 25% over steady)

The scoring thresholds in `check-conditions.yml` can also be adjusted:
- `SCORE_THRESHOLD` — minimum score to trigger an alert (default 75)
- `CONF_THRESHOLD` — minimum forecast confidence % (default 50)
- `ALERT_DAYS` — how many days ahead to check (default 4)

## Scoring breakdown

Each flyable hour is scored 0–100:
- **Wind speed** (0–40 pts): full marks when within min–max range
- **Direction** (0–40 pts): cosine falloff from ideal bearing
- **Gust smoothness** (0–20 pts): full marks when gusts ≤ steady; 0 pts if over max_gust_ratio

The best consecutive 3-hour window in daylight hours is reported.

**Forecast confidence** = time decay × wind stability proxy
- Day 1: ~95% base → Day 4: ~60% base
- Reduced further if the forecast window shows inconsistent winds
