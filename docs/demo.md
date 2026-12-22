# 75-second demo script

A screen recording was not produced in this environment (no screen-capture
tooling). The screenshots in `docs/screenshots/` are real captures of the steps
below, taken with Playwright against a local server. To record a video yourself,
follow the reproduction steps, then this script.

## Reproduce the state shown

```bash
docker compose up -d --wait
export DATABASE_URL="postgres://postgres:localdemo@127.0.0.1:55433/postgres?sslmode=disable"
python -m pip install -r requirements.txt
python -m recalldb models download          # explicit, about 100 MB into the Hugging Face cache
python app.py                               # indexes fixtures/manual and prints the original benchmark
python -m recalldb serve                    # http://127.0.0.1:8000
```

Screenshots and the accessibility checks in `docs/screenshots/checks.json` were produced with `node scripts/screenshots.mjs` (Playwright, Chromium) while the server ran.

## Script (timed)

| Time | Screen | Say |
|---|---|---|
| 0:00 to 0:10 | Search view, query "Which retry setting changed?" already filled | "Two releases of the same manual disagree about retries. I want the answer and the exact lines that prove it." |
| 0:10 to 0:25 | Press Search. Answer panel shows two quotations, v1 and v2 badges | "The answer is only quotations. v1 says 2 retries, v2 says 5. It refuses to compare unless both releases have support." |
| 0:25 to 0:35 | Point at the three columns | "Lexical search found nothing, because PostgreSQL text search needs every word. The embedding column found both. Fusion keeps the order deterministic." |
| 0:35 to 0:45 | Click "Open source" on the v2 quote | "Every citation opens the stored document at the exact character range. If the passage changes later, this link reports itself stale." |
| 0:45 to 0:55 | Type "weather forecast", search | "Nothing relevant: it says insufficient evidence instead of guessing." |
| 0:55 to 1:15 | Open docs/results/accuracy-vs-latency.svg | "On a harder held-out set, ranking is nearly perfect for every embedding mode. What still fails is abstention: questions about a feature that does not exist in that release still get answered, because a similarity threshold cannot tell 'same topic' from 'fact present'. That is the next problem to solve." |

## Recording steps

1. Use a 1440×900 browser window, light theme, zoom 100%.
2. Record with any screen recorder (macOS: Shift-Cmd-5; Linux: OBS) at 30 fps.
3. Keep the cursor still while speaking; trim to 60 to 90 seconds.
