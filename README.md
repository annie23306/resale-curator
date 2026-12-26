# Resale Listing Curator

A clean, self-contained Python pipeline that ingests **saved-search email alerts** (from Vinted, Poshmark, Depop, eBay, and Mercari), normalizes and deduplicates listings in SQLite, applies hard filters (size, budget including shipping, excluded keywords), scores each match from **0–100**, and outputs a sleek, standalone HTML digest (`output/digest.html`).

Zero scraping, zero bot-blocks, and **zero required third-party packages** (pure Python 3.10+ stdlib, using PyYAML automatically if installed with a built-in fallback parser).

---

## Project Layout

```text
resale_curator/
├── config.yaml                  # Editable taste profiles, filters & weights
├── config_loader.py             # Loads config.yaml (PyYAML + stdlib fallback)
├── main.py                      # CLI entrypoint (--demo, --emails, --mbox, --gmail, --ebay-api)
├── demo_run.py                  # One-command zero-credential demo runner
├── store.py                     # SQLite deduplication & status tracking (new/saved/dismissed)
├── scorer.py                    # Hard filters + weighted 0–100 scoring & match reasons
├── digest.py                    # Self-contained HTML digest + terminal summary
├── test_curator.py              # Unit tests for edge cases & deduplication
├── .env.example                 # Environment variable template (never commit secrets)
├── ingestors/
│   ├── __init__.py
│   ├── models.py                # RawListing / ScoredListing & URL canonicalization
│   ├── email_parser.py          # .eml / .mbox parser for Vinted, Poshmark, Depop, eBay, Mercari
│   ├── gmail_connector.py       # Optional Gmail IMAP connector (env-var credentials only)
│   └── ebay_api.py              # Optional eBay official Browse API client (env-var credentials only)
└── sample_emails/               # Realistic sample alerts covering all 5 marketplaces + edge cases
```

---

## Quick Start (Zero Credentials)

```bash
cd resale_curator
python3 demo_run.py
# Or equivalently:
python3 main.py --demo --reset-db
```

Open `output/digest.html` in any browser to filter by profile, search by brand/color/keyword, sort by score or total price, and hover any score badge to inspect the weighted score breakdown.

Run the test suite:

```bash
python3 -m unittest test_curator.py -v
```

---

## Everyday CLI Usage

```bash
# Parse a local folder of exported .eml or .mbox files
python3 main.py --emails /path/to/saved_search_emails

# Parse a single .mbox archive (e.g., from Google Takeout / Thunderbird)
python3 main.py --mbox /path/to/ResaleAlerts.mbox

# Live Gmail IMAP + optional eBay Browse API supplement
python3 main.py --gmail --ebay-api

# Mark a listing as saved or dismissed so it won't resurface as new
python3 main.py --set-status ebay:315829104211 "Winter Coats" saved
python3 main.py --set-status vinted:5519204812 "Winter Coats" dismissed
```

---

## Setting Up Saved-Search Email Alerts

Create one saved search per profile/size/category in each marketplace app, and set up a Gmail filter (`label:ResaleAlerts`) so alerts stay tidy:

1. **eBay:** Search your keywords, apply size + price filters, click **Save this search**, and enable **Email alerts** (Daily or Instant).
2. **Poshmark:** Search with brand/size/color filters → tap **Save Search** / enable email notifications in **Account → Notifications → Email**.
3. **Mercari:** Enter your search + filters → tap **Save search** → toggle **Email alerts** on in notification settings.
4. **Depop:** Save your search filter combination in the app and enable **Email updates** under **Settings → Notifications**.
5. **Vinted:** Run your filtered search → tap **Save search** → enable **Email notifications** for new items in your account settings.

> **Tip:** To route an alert strictly to one profile (for example, `Winter Coats` vs `Natural Fiber Sweaters`), include `[profile: Winter Coats]` in your Gmail filter forwarding subject or local `.eml` subject. Untagged emails are evaluated against all enabled profiles.

---

## Optional Credentials (`.env`)

Copy `.env.example` to `.env` or export these variables in your shell / scheduler. **Credentials are never hardcoded.**

- **Gmail IMAP:** Enable 2-Step Verification on your Google Account, create an **App Password**, and set:
  ```bash
  export GMAIL_USER="you@gmail.com"
  export GMAIL_APP_PASSWORD="your-16-char-app-password"
  export GMAIL_LABEL="ResaleAlerts"
  ```
- **eBay Browse API (optional):** Register a developer app at `developer.ebay.com` and set:
  ```bash
  export EBAY_CLIENT_ID="your-app-id"
  export EBAY_CLIENT_SECRET="your-cert-id"
  export EBAY_ENV="production"
  ```

---

## Customizing `config.yaml`

Open `config.yaml` to add or edit search profiles:
- `sizes` / `excluded_sizes`: Hard size filters (e.g., `18W`, `20W`, `1X`, `2X`; exclude `3X`).
- `max_total_price`: Hard cap including shipping (items missing shipping in the alert are flagged **Shipping TBD** so you can double-check before buying).
- `preferred_colors`, `preferred_brands`, `boosted_terms`, `penalized_terms`, `excluded_terms`.
- `weights`: Relative importance for `price_headroom`, `brand_match`, `material_feature_keywords`, `color_match`, and `condition` (automatically normalized to 100%).

---

## Scheduling Daily Runs

### Linux / macOS (`cron`)
Run `crontab -e` and add (runs daily at 7:30 AM):
```cron
30 7 * * * cd /path/to/resale_curator && set -a && . ./.env && set +a && /usr/bin/python3 main.py --gmail --ebay-api >> data/curator.log 2>&1
```

### macOS (`launchd`)
Save as `~/Library/LaunchAgents/com.user.resalecurator.plist`, then run `launchctl load ~/Library/LaunchAgents/com.user.resalecurator.plist`:
```xml
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>com.user.resalecurator</string>
  <key>ProgramArguments</key><array>
    <string>/bin/sh</string><string>-c</string>
    <string>cd /path/to/resale_curator &amp;&amp; set -a &amp;&amp; . ./.env &amp;&amp; set +a &amp;&amp; python3 main.py --gmail</string>
  </array>
  <key>StartCalendarInterval</key><dict><key>Hour</key><integer>7</integer><key>Minute</key><integer>30</integer></dict>
  <key>StandardOutPath</key><string>/path/to/resale_curator/data/curator.log</string>
  <key>StandardErrorPath</key><string>/path/to/resale_curator/data/curator.log</string>
</dict></plist>
```

### Windows (Task Scheduler)
1. Open **Task Scheduler → Create Basic Task** and set trigger to **Daily** (e.g., 7:30 AM).
2. Action: **Start a program**
   - Program: `python`
   - Arguments: `main.py --gmail`
   - Start in: `C:\path\to\resale_curator`
3. Set `GMAIL_USER`, `GMAIL_APP_PASSWORD`, and `GMAIL_LABEL` under **System Environment Variables** (User level).
