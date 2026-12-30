# BDT Rate Hub — Automated Currency Exchange & Remittance Site

A 100% automated, zero-maintenance static website built with **Python 3.11 (stdlib only)**, **GitHub Actions**, and **GitHub Pages**, ready for **Google AdSense** or **Monetag** monetization.

## Features
- **Live Keyless APIs + Automatic Fallbacks:** Fetches USD, SAR, AED, EUR, GBP, MYR, SGD, and INR to BDT rates from:
  1. `open.er-api.com`
  2. `@fawazahmed0/currency-api` (jsDelivr CDN)
  3. `@fawazahmed0/currency-api` (Cloudflare Pages mirror)
  4. `api.frankfurter.app`
  - Plus **Bitcoin (BTC), Ethereum (ETH), Tether (USDT), and Gold (XAU)** reference rates via CoinGecko with fallback to Fawazahmed0.
- **Strict Validation:** Validates JSON structure, positive finite numbers, and USD/BDT sanity bounds before overwriting any existing HTML/XML files.
- **Programmatic SEO Pages:**
  - `index.html`: Dashboard with live cards, built-in JS currency converter, and crypto/gold reference table.
  - `pages/<pair>.html`: Dedicated pages (`usd-to-bdt`, `sar-to-bdt`, `aed-to-bdt`, `eur-to-bdt`, `gbp-to-bdt`, `myr-to-bdt`, `sgd-to-bdt`, `inr-to-bdt`) with quick conversion tables, rolling 90-day `data/history.json` trend log, and `FAQPage` JSON-LD schema.
  - `sitemap.xml` and `robots.txt` updated on every run.
  - AdSense compliance pages: `about.html`, `privacy-policy.html`, `terms.html`, `contact.html`.
- **Ad-Ready:** Placeholders (`<!-- AD_SLOT_TOP -->`, `<!-- AD_SLOT_IN_CONTENT -->`, `<!-- AD_SLOT_SIDEBAR -->`) managed centrally via `ads_config.js`.
- **GitHub Actions Automation (16 GB RAM + 5h50m Relay):**
  - Runs on `ubuntu-latest` (**4 vCPU / 16 GB RAM** on public GitHub repositories).
  - Scheduled backup every 6 hours (`cron: '25 */6 * * *'`) + manual `workflow_dispatch`.
  - After building and deploying to `gh-pages`, waits **5 hours 50 minutes** (`21000s`), dispatches a fresh run via the GitHub REST API, and exits cleanly (`concurrency: cancel-in-progress: true` stops any overlapping run).

> **Important Note on the 5h 50m Relay:** Because a static site rebuild finishes in under 30 seconds, you do not normally need to keep a runner alive between updates. Keeping a runner active for 5h50m continuously uses ~350 Actions minutes per cycle (free/unlimited for public repos, limited monthly quota for private repos). To disable the sleep/relay and use only the 6-hour cron schedule, pass `enable_relay: false` or remove the final step in `.github/workflows/daily_update.yml`.

## Quick Start: Push to GitHub & Enable Pages

1. **Customize `config.json`:**
   - Replace `mdmuntakim` in `base_url` with your actual GitHub username/repo URL (e.g., `https://mdmuntakim.github.io/auto-rate-hub`).
   - Update `contact_email` and `site_name` if desired.

2. **Create a public GitHub repository** (e.g., `auto-rate-hub`) and push these files:
   ```bash
   git init
   git add .
   git commit -m "Initial automated BDT Rate Hub"
   git branch -M main
   git remote add origin https://github.com/mdmuntakim/auto-rate-hub.git
   git push -u origin main
   ```

3. **Enable Workflow Permissions:**
   - Go to **Settings → Actions → General → Workflow permissions**.
   - Select **Read and write permissions** and click **Save**.

4. **Run the First Workflow:**
   - Go to **Actions → Auto Update & Deploy BDT Rate Hub → Run workflow**.
   - This fetches live rates, updates HTML/XML files, and creates the `gh-pages` branch automatically.

5. **Enable GitHub Pages:**
   - Go to **Settings → Pages**.
   - Under **Build and deployment**, choose **Deploy from a branch**.
   - Select branch **`gh-pages`** and folder **`/ (root)`**, then click **Save**.

6. **Enable Display Ads (After Approval):**
   - Open `ads_config.js`.
   - Set `enabled: true`, select `"adsense"`, `"monetag"`, or `"both"`, and paste your Publisher ID / Zone IDs.
   - Commit and push — all pages automatically activate the ad slots.

## Local Testing
Run with live APIs:
```bash
python3 scripts/build_site.py
```
Run offline using the included reference snapshot:
```bash
python3 scripts/build_site.py --input-file data/seed_snapshot.json
```
Validate only (no files modified):
```bash
python3 scripts/build_site.py --input-file data/seed_snapshot.json --dry-run
```
