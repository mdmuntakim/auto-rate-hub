#!/usr/bin/env python3
"""Automated static site generator for BDT Rate Hub.

Uses only the Python 3.11+ standard library so GitHub Actions builds finish
in seconds without installing external packages.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT_DIR / "config.json"
DATA_DIR = ROOT_DIR / "data"
PAGES_DIR = ROOT_DIR / "pages"
LATEST_RATES_PATH = DATA_DIR / "latest_rates.json"
HISTORY_PATH = DATA_DIR / "history.json"

USER_AGENT = "BDTRateHubBot/1.0 (+https://github.com/auto-rate-hub)"
REQUEST_TIMEOUT = 15

FIAT_ENDPOINTS = [
    ("open-er-api", "https://open.er-api.com/v6/latest/USD"),
    (
        "fawaz-jsdelivr",
        "https://cdn.jsdelivr.net/npm/@fawazahmed0/currency-api@latest/v1/currencies/usd.json",
    ),
    (
        "fawaz-pages",
        "https://latest.currency-api.pages.dev/v1/currencies/usd.json",
    ),
    ("frankfurter", "https://api.frankfurter.app/latest?from=USD"),
]

COINGECKO_URL = (
    "https://api.coingecko.com/api/v3/simple/price"
    "?ids=bitcoin,ethereum,tether,pax-gold&vs_currencies=usd"
)


def fetch_json(url: str, timeout: int = REQUEST_TIMEOUT) -> dict[str, Any]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        if resp.status != 200:
            raise RuntimeError(f"HTTP {resp.status} from {url}")
        raw = resp.read().decode("utf-8")
    if not raw.strip():
        raise ValueError(f"Empty response from {url}")
    data = json.loads(raw)
    if not isinstance(data, dict) or not data:
        raise ValueError(f"Invalid JSON object from {url}")
    return data


def _extract_usd_based_rates(source: str, payload: dict[str, Any]) -> dict[str, float]:
    """Return lowercase currency code -> units per 1 USD."""
    if source == "open-er-api":
        rates = payload.get("rates")
    elif source in ("fawaz-jsdelivr", "fawaz-pages"):
        rates = payload.get("usd")
    elif source == "frankfurter":
        rates = payload.get("rates")
        if isinstance(rates, dict):
            rates = dict(rates)
            rates["USD"] = 1.0
    else:
        rates = None

    if not isinstance(rates, dict) or not rates:
        raise ValueError(f"Missing rates dictionary in {source} payload")

    normalized: dict[str, float] = {}
    for k, v in rates.items():
        try:
            fv = float(v)
            if math.isfinite(fv) and fv > 0:
                normalized[k.lower()] = fv
        except (TypeError, ValueError):
            continue
    return normalized


def fetch_live_snapshot(required_codes: list[str]) -> dict[str, Any]:
    """Fetch FX + crypto/gold reference rates with automatic fallback URLs."""
    last_error: Exception | None = None
    usd_map: dict[str, float] | None = None
    used_source = ""

    for source_name, url in FIAT_ENDPOINTS:
        try:
            payload = fetch_json(url)
            candidate = _extract_usd_based_rates(source_name, payload)
            if "bdt" not in candidate:
                raise ValueError(f"{source_name} does not include BDT rate")
            missing = [c for c in required_codes if c.lower() not in candidate and c != "USD"]
            if missing:
                raise ValueError(f"{source_name} missing required currencies: {missing}")
            usd_map = candidate
            used_source = source_name
            break
        except Exception as exc:
            print(f"[WARN] FX source '{source_name}' failed: {exc}", file=sys.stderr)
            last_error = exc

    if usd_map is None:
        raise RuntimeError(f"All FX API endpoints failed. Last error: {last_error}")

    bdt_per_usd = usd_map["bdt"]
    rates_to_bdt: dict[str, float] = {}
    for code in required_codes:
        if code == "USD":
            rates_to_bdt["USD"] = round(bdt_per_usd, 4)
        else:
            unit_per_usd = usd_map[code.lower()]
            rates_to_bdt[code] = round(bdt_per_usd / unit_per_usd, 4)

    crypto_usd: dict[str, float] = {}
    gold_usd_per_oz = 0.0

    # Try CoinGecko first for crypto & tokenized gold (PAXG ~ 1 troy oz gold)
    try:
        cg = fetch_json(COINGECKO_URL)
        mapping = {"BTC": "bitcoin", "ETH": "ethereum", "USDT": "tether"}
        for code, cg_id in mapping.items():
            val = cg.get(cg_id, {}).get("usd")
            if isinstance(val, (int, float)) and math.isfinite(val) and val > 0:
                crypto_usd[code] = round(float(val), 4 if code == "USDT" else 2)
        paxg = cg.get("pax-gold", {}).get("usd")
        if isinstance(paxg, (int, float)) and math.isfinite(paxg) and paxg > 0:
            gold_usd_per_oz = round(float(paxg), 2)
    except Exception as exc:
        print(f"[WARN] CoinGecko crypto/gold fetch failed: {exc}", file=sys.stderr)

    # Fallback to Fawazahmed0 USD map if available (supports btc/eth/usdt/xau)
    for code in ("BTC", "ETH", "USDT"):
        if code not in crypto_usd and code.lower() in usd_map:
            crypto_usd[code] = round(1.0 / usd_map[code.lower()], 4 if code == "USDT" else 2)
    if gold_usd_per_oz <= 0 and "xau" in usd_map:
        gold_usd_per_oz = round(1.0 / usd_map["xau"], 2)

    return {
        "fetched_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "source": used_source,
        "base": "USD",
        "rates_to_bdt": rates_to_bdt,
        "crypto_usd": crypto_usd,
        "gold_usd_per_oz": gold_usd_per_oz,
    }


def validate_snapshot(snapshot: dict[str, Any], required_codes: list[str]) -> None:
    """Strictly validate fetched snapshot before overwriting any site files."""
    if not isinstance(snapshot, dict):
        raise ValueError("Snapshot must be a JSON object")

    rates = snapshot.get("rates_to_bdt")
    if not isinstance(rates, dict) or not rates:
        raise ValueError("Snapshot missing non-empty 'rates_to_bdt'")

    for code in required_codes:
        if code not in rates:
            raise ValueError(f"Missing required currency rate: {code}")
        val = float(rates[code])
        if not math.isfinite(val) or val <= 0:
            raise ValueError(f"Invalid non-positive rate for {code}: {val}")

    usd_bdt = float(rates["USD"])
    if not (10.0 <= usd_bdt <= 5000.0):
        raise ValueError(f"USD/BDT rate out of sanity range (10..5000): {usd_bdt}")

    if not snapshot.get("fetched_at_utc"):
        raise ValueError("Snapshot missing 'fetched_at_utc'")


def load_history() -> list[dict[str, Any]]:
    if not HISTORY_PATH.exists():
        return []
    try:
        data = json.loads(HISTORY_PATH.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
    except Exception:
        pass
    return []


def update_history(snapshot: dict[str, Any], max_days: int = 90) -> list[dict[str, Any]]:
    history = load_history()
    date_key = snapshot["fetched_at_utc"][:10]
    entry = {
        "date": date_key,
        "fetched_at_utc": snapshot["fetched_at_utc"],
        "rates_to_bdt": snapshot["rates_to_bdt"],
    }
    by_date = {item["date"]: item for item in history if isinstance(item, dict) and "date" in item}
    by_date[date_key] = entry
    sorted_entries = sorted(by_date.values(), key=lambda x: x["date"], reverse=True)[:max_days]
    HISTORY_PATH.write_text(json.dumps(sorted_entries, indent=2) + "\n", encoding="utf-8")
    return sorted_entries


def format_num(value: float, decimals: int = 2) -> str:
    return f"{value:,.{decimals}f}"


def esc(text: str) -> str:
    return html.escape(str(text), quote=True)


def render_ad_slot(position: str) -> str:
    comment_map = {
        "top": "<!-- AD_SLOT_TOP -->",
        "in_content": "<!-- AD_SLOT_IN_CONTENT -->",
        "sidebar": "<!-- AD_SLOT_SIDEBAR -->",
    }
    extra_cls = " ad-slot-sidebar" if position == "sidebar" else ""
    comment = comment_map[position]
    return (
        f'{comment}\n'
        f'<div class="ad-slot{extra_cls}" data-ad-position="{position}" '
        f'aria-label="Advertisement">'
        f'<span>Ad Space ({position.replace("_", " ").title()}) &mdash; configure in ads_config.js</span>'
        f'</div>'
    )


def render_layout(
    *,
    config: dict[str, Any],
    title: str,
    description: str,
    canonical_path: str,
    body_html: str,
    sidebar_html: str,
    root_prefix: str = "",
    json_ld: dict[str, Any] | list[dict[str, Any]] | None = None,
    updated_label: str = "",
    extra_scripts: str = "",
) -> str:
    site_name = config["site_name"]
    base_url = config["base_url"].rstrip("/")
    canonical_url = f"{base_url}/{canonical_path.lstrip('/')}" if canonical_path else f"{base_url}/"
    ld_block = ""
    if json_ld:
        ld_block = (
            '<script type="application/ld+json">\n'
            + json.dumps(json_ld, indent=2, ensure_ascii=False)
            + "\n</script>"
        )

    year = datetime.now(timezone.utc).year
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{esc(title)}</title>
  <meta name="description" content="{esc(description)}">
  <meta name="robots" content="index, follow">
  <link rel="canonical" href="{esc(canonical_url)}">
  <meta property="og:type" content="website">
  <meta property="og:title" content="{esc(title)}">
  <meta property="og:description" content="{esc(description)}">
  <meta property="og:url" content="{esc(canonical_url)}">
  <script src="https://quge5.com/88/tag.min.js" data-zone="329654" async data-cfasync="false"></script>
  <link rel="stylesheet" href="{root_prefix}assets/style.css">
  {ld_block}
</head>
<body>
  <header class="site-header">
    <div class="container header-inner">
      <a class="brand" href="{root_prefix}index.html">
        <span>৳</span>
        <span>{esc(site_name)}</span>
      </a>
      <nav class="nav-links" aria-label="Primary">
        <a href="{root_prefix}index.html">Dashboard</a>
        <a href="{root_prefix}pages/usd-to-bdt.html">USD/BDT</a>
        <a href="{root_prefix}pages/sar-to-bdt.html">SAR/BDT</a>
        <a href="{root_prefix}pages/aed-to-bdt.html">AED/BDT</a>
        <a href="{root_prefix}pages/eur-to-bdt.html">EUR/BDT</a>
        <a href="{root_prefix}pages/gbp-to-bdt.html">GBP/BDT</a>
        <a href="{root_prefix}about.html">About</a>
      </nav>
    </div>
  </header>

  <main>
    {body_html}
  </main>

  <footer class="site-footer">
    <div class="container">
      <div class="footer-inner">
        <div>&copy; {year} {esc(site_name)}. Automated static exchange rate hub.</div>
        <div class="footer-links">
          <a href="{root_prefix}about.html">About</a>
          <a href="{root_prefix}privacy-policy.html">Privacy Policy</a>
          <a href="{root_prefix}terms.html">Terms</a>
          <a href="{root_prefix}contact.html">Contact</a>
          <a href="{root_prefix}sitemap.xml">Sitemap</a>
        </div>
      </div>
      <p class="disclaimer-note">
        Rates shown are indicative mid-market reference rates for informational purposes only. Actual bank, exchange house, or remittance payouts may include spreads, fees, or government incentives.
        {f"Last updated: {esc(updated_label)}." if updated_label else ""}
      </p>
    </div>
  </footer>

  <script src="{root_prefix}ads_config.js"></script>
  {extra_scripts}
</body>
</html>
"""


def build_sidebar(config: dict[str, Any], rates: dict[str, float], root_prefix: str = "") -> str:
    items = []
    for cur in config["currencies"]:
        code = cur["code"]
        rate = rates[code]
        items.append(
            f'<li><a href="{root_prefix}pages/{esc(cur["slug"])}.html">'
            f'<span>{cur["flag"]} {esc(code)} to BDT</span>'
            f'<strong>৳{format_num(rate, 2)}</strong></a></li>'
        )
    return (
        '<aside>'
        + render_ad_slot("sidebar")
        + '<div class="card">'
        + '<h2>All BDT Rate Pages</h2>'
        + '<ul class="sidebar-list">'
        + "".join(items)
        + '</ul>'
        + '</div>'
        + '<div class="card">'
        + '<h2>Remittance Tip</h2>'
        + '<p style="margin:0;font-size:0.9rem;color:var(--muted);">'
        + 'Always compare the final net BDT payout after transfer fees. Sending through official '
        + 'banking channels or licensed remittance providers ensures full security and eligibility '
        + 'for applicable incentives in Bangladesh.</p>'
        + '</div>'
        + '</aside>'
    )


def generate_index(
    config: dict[str, Any],
    snapshot: dict[str, Any],
) -> None:
    rates = snapshot["rates_to_bdt"]
    crypto = snapshot.get("crypto_usd", {})
    gold_oz = float(snapshot.get("gold_usd_per_oz") or 0.0)
    usd_bdt = float(rates["USD"])
    updated_utc = snapshot["fetched_at_utc"].replace("T", " ").replace("Z", " UTC")
    source_name = snapshot.get("source", "public-api")

    cards_html = []
    options_html = ['<option value="BDT">BDT - Bangladeshi Taka</option>']
    for cur in config["currencies"]:
        code = cur["code"]
        rate = float(rates[code])
        inv = 1.0 / rate if rate else 0.0
        cards_html.append(
            f'<a class="rate-card" href="pages/{esc(cur["slug"])}.html">'
            f'  <div class="rate-card-head"><span>{cur["flag"]} {esc(code)} / BDT</span><span>{esc(cur["symbol"])}</span></div>'
            f'  <div class="rate-value">৳{format_num(rate, 2)}</div>'
            f'  <div class="rate-sub">1 BDT = {inv:.4f} {esc(code)}</div>'
            f'</a>'
        )
        options_html.append(f'<option value="{esc(code)}">{esc(code)} - {esc(cur["name"])}</option>')

    # Crypto & Gold table
    asset_rows = []
    for asset in config.get("crypto_assets", []):
        code = asset["code"]
        if code in crypto:
            usd_val = float(crypto[code])
            bdt_val = usd_val * usd_bdt
            decimals = 4 if code == "USDT" else 2
            asset_rows.append(
                f'<tr>'
                f'<td><strong>{esc(asset["name"])}</strong> ({esc(code)})</td>'
                f'<td class="num">${format_num(usd_val, decimals)}</td>'
                f'<td class="num">৳{format_num(bdt_val, 2)}</td>'
                f'</tr>'
            )
    if gold_oz > 0:
        gold_bdt_oz = gold_oz * usd_bdt
        gold_bdt_gram = gold_bdt_oz / 31.1034768
        asset_rows.append(
            f'<tr>'
            f'<td><strong>Gold (XAU)</strong> &mdash; 1 troy oz</td>'
            f'<td class="num">${format_num(gold_oz, 2)}</td>'
            f'<td class="num">৳{format_num(gold_bdt_oz, 2)}</td>'
            f'</tr>'
        )
        asset_rows.append(
            f'<tr>'
            f'<td><strong>Gold (XAU)</strong> &mdash; 1 gram</td>'
            f'<td class="num">${format_num(gold_oz / 31.1034768, 2)}</td>'
            f'<td class="num">৳{format_num(gold_bdt_gram, 2)}</td>'
            f'</tr>'
        )

    asset_table_html = ""
    if asset_rows:
        asset_table_html = (
            '<div class="card">'
            '<h2>Major Crypto &amp; Gold Reference Rates</h2>'
            '<div class="table-wrap">'
            '<table>'
            '<thead><tr><th>Asset</th><th class="num">Price (USD)</th><th class="num">Ref. Price (BDT)</th></tr></thead>'
            f'<tbody>{"".join(asset_rows)}</tbody>'
            '</table>'
            '</div>'
            '</div>'
        )

    # JS rates map (value of 1 unit in BDT)
    js_rates = {"BDT": 1.0}
    for cur in config["currencies"]:
        js_rates[cur["code"]] = float(rates[cur["code"]])

    body_html = f"""
    <section class="hero">
      <div class="container">
        <h1>{esc(config["site_tagline"])}</h1>
        <p>Live mid-market exchange rates to Bangladeshi Taka (BDT) for top global and remittance currencies, plus instant conversion and crypto/gold reference prices.</p>
        <div class="update-badge">
          <span class="pulse-dot" aria-hidden="true"></span>
          <span>Updated: {esc(updated_utc)} &middot; Source: {esc(source_name)}</span>
        </div>
      </div>
    </section>

    <div class="container">
      {render_ad_slot("top")}
    </div>

    <div class="container main-layout">
      <div>
        <div class="card">
          <h2>Instant Currency Converter</h2>
          <div class="converter-box">
            <div class="field">
              <label for="conv-amount">Amount</label>
              <input id="conv-amount" type="number" min="0" step="any" value="100">
            </div>
            <div class="field">
              <label for="conv-from">From</label>
              <select id="conv-from">{"".join(options_html).replace('value="USD"', 'value="USD" selected')}</select>
            </div>
            <button type="button" class="swap-btn" id="conv-swap" aria-label="Swap currencies">&#8644;</button>
            <div class="field">
              <label for="conv-to">To</label>
              <select id="conv-to">{"".join(options_html).replace('value="BDT"', 'value="BDT" selected')}</select>
            </div>
          </div>
          <div class="converter-result" id="conv-result" aria-live="polite">
            100.00 USD = {format_num(100 * usd_bdt, 2)} BDT
            <div class="converter-meta" id="conv-meta">1 USD = {format_num(usd_bdt, 4)} BDT</div>
          </div>
        </div>

        <div class="card">
          <h2>Live Exchange Rates to BDT (Bangladeshi Taka)</h2>
          <div class="rates-grid">
            {"".join(cards_html)}
          </div>
        </div>

        {render_ad_slot("in_content")}

        {asset_table_html}

        <div class="card">
          <h2>Full BDT Conversion Reference Table</h2>
          <div class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>Currency</th>
                  <th class="num">1 Unit in BDT</th>
                  <th class="num">100 Units in BDT</th>
                  <th class="num">1,000 Units in BDT</th>
                  <th>Details</th>
                </tr>
              </thead>
              <tbody>
                {"".join(
                    f'<tr>'
                    f'<td>{cur["flag"]} <strong>{esc(cur["code"])}</strong> &mdash; {esc(cur["name"])}</td>'
                    f'<td class="num">৳{format_num(rates[cur["code"]], 2)}</td>'
                    f'<td class="num">৳{format_num(rates[cur["code"]] * 100, 2)}</td>'
                    f'<td class="num">৳{format_num(rates[cur["code"]] * 1000, 2)}</td>'
                    f'<td><a href="pages/{esc(cur["slug"])}.html">View trend &rarr;</a></td>'
                    f'</tr>'
                    for cur in config["currencies"]
                )}
              </tbody>
            </table>
          </div>
        </div>
      </div>

      {build_sidebar(config, rates, root_prefix="")}
    </div>
    """

    extra_scripts = f"""
  <script>
    (function() {{
      const RATES_TO_BDT = {json.dumps(js_rates)};
      const amountEl = document.getElementById("conv-amount");
      const fromEl = document.getElementById("conv-from");
      const toEl = document.getElementById("conv-to");
      const resultEl = document.getElementById("conv-result");
      const swapBtn = document.getElementById("conv-swap");

      function fmt(num, dec) {{
        return Number(num).toLocaleString("en-US", {{
          minimumFractionDigits: dec,
          maximumFractionDigits: dec
        }});
      }}

      function recalc() {{
        const amount = parseFloat(amountEl.value) || 0;
        const from = fromEl.value;
        const to = toEl.value;
        const fromRate = RATES_TO_BDT[from] || 1;
        const toRate = RATES_TO_BDT[to] || 1;
        const unitRate = fromRate / toRate;
        const converted = amount * unitRate;
        resultEl.innerHTML =
          fmt(amount, 2) + " " + from + " = " + fmt(converted, 2) + " " + to +
          '<div class="converter-meta">1 ' + from + " = " + fmt(unitRate, 4) + " " + to + "</div>";
      }}

      amountEl.addEventListener("input", recalc);
      fromEl.addEventListener("change", recalc);
      toEl.addEventListener("change", recalc);
      swapBtn.addEventListener("click", function() {{
        const tmp = fromEl.value;
        fromEl.value = toEl.value;
        toEl.value = tmp;
        recalc();
      }});
      recalc();
    }})();
  </script>
"""

    json_ld = {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": config["site_name"],
        "url": f"{config['base_url'].rstrip('/')}/",
        "description": config["site_tagline"],
    }

    page_html = render_layout(
        config=config,
        title=f"{config['site_name']} — Live USD, EUR, GBP, SAR, AED to BDT Rates",
        description=(
            "Check today's live USD, SAR, AED, EUR, GBP, MYR, SGD, and INR to BDT "
            "Bangladeshi Taka exchange rates, crypto & gold reference prices, and instant converter."
        ),
        canonical_path="index.html",
        body_html=body_html,
        sidebar_html="",
        root_prefix="",
        json_ld=json_ld,
        updated_label=updated_utc,
        extra_scripts=extra_scripts,
    )
    (ROOT_DIR / "index.html").write_text(page_html, encoding="utf-8")


def generate_currency_pages(
    config: dict[str, Any],
    snapshot: dict[str, Any],
    history: list[dict[str, Any]],
) -> None:
    PAGES_DIR.mkdir(parents=True, exist_ok=True)
    rates = snapshot["rates_to_bdt"]
    updated_utc = snapshot["fetched_at_utc"].replace("T", " ").replace("Z", " UTC")
    quick_amounts = [1, 5, 10, 50, 100, 500, 1000, 5000, 10000]

    for cur in config["currencies"]:
        code = cur["code"]
        name = cur["name"]
        symbol = cur["symbol"]
        flag = cur["flag"]
        slug = cur["slug"]
        rate = float(rates[code])
        inverse = 1.0 / rate if rate else 0.0

        # Quick conversion table
        q_rows = []
        for amt in quick_amounts:
            q_rows.append(
                f'<tr>'
                f'<td>{amt:,} {esc(code)}</td>'
                f'<td class="num">৳{format_num(amt * rate, 2)}</td>'
                f'<td>{amt:,} BDT</td>'
                f'<td class="num">{format_num(amt * inverse, 4)} {esc(code)}</td>'
                f'</tr>'
            )

        # Historical trend table from history.json
        hist_rows = []
        prev_rate: float | None = None
        for entry in history[:30]:
            e_rates = entry.get("rates_to_bdt", {})
            if code not in e_rates:
                continue
            r_val = float(e_rates[code])
            change_str = "—"
            if prev_rate is not None and prev_rate > 0:
                diff = r_val - prev_rate
                pct = (diff / prev_rate) * 100.0
                sign = "+" if diff > 0 else ""
                change_str = f"{sign}{diff:.2f} ({sign}{pct:.2f}%)"
            hist_rows.append(
                f'<tr><td>{esc(entry["date"])}</td>'
                f'<td class="num">৳{format_num(r_val, 4)}</td>'
                f'<td class="num">{esc(change_str)}</td></tr>'
            )
            prev_rate = r_val

        faqs = [
            (
                f"What is 1 {code} to BDT today?",
                f"As of {updated_utc}, 1 {name} ({code}) equals approximately {format_num(rate, 4)} Bangladeshi Taka (BDT) at the indicative mid-market rate.",
            ),
            (
                f"How much is 100 {code} in Bangladeshi Taka?",
                f"At the latest reference rate of ৳{format_num(rate, 4)} per {code}, 100 {code} is approximately ৳{format_num(100 * rate, 2)} BDT.",
            ),
            (
                f"How much is 1,000 {code} in BDT?",
                f"1,000 {name} ({code}) converts to roughly ৳{format_num(1000 * rate, 2)} BDT before any bank or remittance provider fees or spreads.",
            ),
            (
                f"Why does my bank or remittance rate differ from the mid-market {code}/BDT rate?",
                "Banks, money exchangers, and remittance apps apply a small exchange spread or transfer fee, and official remittances to Bangladesh may also qualify for government cash incentives where applicable.",
            ),
        ]

        faq_html = "".join(
            f'<div class="faq-item"><h3>{esc(q)}</h3><p>{esc(a)}</p></div>'
            for q, a in faqs
        )

        faq_ld = {
            "@context": "https://schema.org",
            "@type": "FAQPage",
            "mainEntity": [
                {
                    "@type": "Question",
                    "name": q,
                    "acceptedAnswer": {"@type": "Answer", "text": a},
                }
                for q, a in faqs
            ],
        }

        body_html = f"""
        <section class="hero">
          <div class="container">
            <div class="breadcrumb">
              <a href="../index.html">Home</a> &rsaquo; {esc(code)} to BDT
            </div>
            <h1>{flag} {esc(name)} ({esc(code)}) to Bangladeshi Taka (BDT) Rate Today</h1>
            <p>{esc(cur["remittance_note"])}</p>
            <div class="update-badge">
              <span class="pulse-dot" aria-hidden="true"></span>
              <span>Updated: {esc(updated_utc)}</span>
            </div>
          </div>
        </section>

        <div class="container">
          {render_ad_slot("top")}
        </div>

        <div class="container main-layout">
          <div>
            <div class="card">
              <h2>Current {esc(code)} / BDT Exchange Rate</h2>
              <div class="kpi-pair">
                <div class="kpi-box">
                  <div class="kpi-label">1 {esc(code)} to BDT</div>
                  <div class="kpi-val">৳{format_num(rate, 4)}</div>
                </div>
                <div class="kpi-box">
                  <div class="kpi-label">1 BDT to {esc(code)}</div>
                  <div class="kpi-val">{symbol}{format_num(inverse, 4)}</div>
                </div>
                <div class="kpi-box">
                  <div class="kpi-label">100 {esc(code)} to BDT</div>
                  <div class="kpi-val">৳{format_num(rate * 100, 2)}</div>
                </div>
                <div class="kpi-box">
                  <div class="kpi-label">1,000 {esc(code)} to BDT</div>
                  <div class="kpi-val">৳{format_num(rate * 1000, 2)}</div>
                </div>
              </div>
            </div>

            <div class="card">
              <h2>{esc(code)} to BDT Conversion Table</h2>
              <div class="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>{esc(code)} Amount</th>
                      <th class="num">Value in BDT</th>
                      <th>BDT Amount</th>
                      <th class="num">Value in {esc(code)}</th>
                    </tr>
                  </thead>
                  <tbody>{"".join(q_rows)}</tbody>
                </table>
              </div>
            </div>

            {render_ad_slot("in_content")}

            <div class="card">
              <h2>Historical {esc(code)} to BDT Trend Log</h2>
              <p style="margin-top:0;font-size:0.9rem;color:var(--muted);">
                Automated snapshot log recorded by GitHub Actions (stores up to 90 recent daily dates).
              </p>
              <div class="table-wrap">
                <table>
                  <thead>
                    <tr>
                      <th>Date (UTC)</th>
                      <th class="num">1 {esc(code)} (BDT)</th>
                      <th class="num">Change vs Prior Row</th>
                    </tr>
                  </thead>
                  <tbody>{"".join(hist_rows) if hist_rows else '<tr><td colspan="3">History builds automatically on subsequent runs.</td></tr>'}</tbody>
                </table>
              </div>
            </div>

            <div class="card">
              <h2>Frequently Asked Questions ({esc(code)} to BDT)</h2>
              {faq_html}
            </div>
          </div>

          {build_sidebar(config, rates, root_prefix="../")}
        </div>
        """

        page_html = render_layout(
            config=config,
            title=f"{code} to BDT Today: 1 {name} = ৳{format_num(rate, 2)} | {config['site_name']}",
            description=(
                f"Live {name} ({code}) to Bangladeshi Taka (BDT) exchange rate today. "
                f"1 {code} = {format_num(rate, 4)} BDT. Includes conversion table, historical trend log, and FAQs."
            ),
            canonical_path=f"pages/{slug}.html",
            body_html=body_html,
            sidebar_html="",
            root_prefix="../",
            json_ld=faq_ld,
            updated_label=updated_utc,
        )
        (PAGES_DIR / f"{slug}.html").write_text(page_html, encoding="utf-8")


def generate_legal_pages(config: dict[str, Any], snapshot: dict[str, Any]) -> None:
    site_name = config["site_name"]
    email = config["contact_email"]
    owner = config["owner_name"]
    rates = snapshot["rates_to_bdt"]
    updated_utc = snapshot["fetched_at_utc"].replace("T", " ").replace("Z", " UTC")

    pages = [
        (
            "about.html",
            f"About Us — {site_name}",
            f"Learn how {site_name} aggregates automated mid-market exchange rates for Bangladesh remittances.",
            f"""
            <div class="card">
              <h2>About {esc(site_name)}</h2>
              <p>{esc(site_name)} is an automated, fast-loading reference hub providing global currency exchange rates to Bangladeshi Taka (BDT), covering major remittance corridors including USD, SAR, AED, EUR, GBP, MYR, SGD, and INR, alongside major cryptocurrency and gold reference rates.</p>
              <h3>How Our Data Updates</h3>
              <p>Exchange rate snapshots are fetched automatically on a recurring schedule from public, keyless mid-market JSON APIs and compiled into static HTML pages. Every update passes data validation before replacing published pages.</p>
              <h3>Editorial Independence &amp; Accuracy</h3>
              <p>Our goal is to provide clear, fast, mobile-friendly currency conversion references for expatriates, students, freelancers, and families. We are not a bank, money transmitter, or financial advisor.</p>
            </div>
            """,
        ),
        (
            "privacy-policy.html",
            f"Privacy Policy — {site_name}",
            f"Privacy policy for {site_name}, including cookies and third-party advertising disclosures.",
            f"""
            <div class="card">
              <h2>Privacy Policy</h2>
              <p>Last updated: {esc(updated_utc[:10])}</p>
              <p>{esc(site_name)} respects your privacy. Because this is a static informational website hosted on GitHub Pages, we do not require account registration, collect passwords, or store personal financial transactions.</p>
              <h3>Log Data &amp; Analytics</h3>
              <p>Standard web server hosting (GitHub Pages) may collect non-personally-identifying technical metadata such as browser type, referring site, and request timestamps for security and reliability.</p>
              <h3>Cookies &amp; Third-Party Advertising</h3>
              <p>This website may display third-party advertisements (such as Google AdSense or Monetag). Third-party ad vendors may use cookies, web beacons, or similar technologies to serve ads based on your prior visits to this website or other websites. You may opt out of personalized advertising by visiting Google's Ads Settings or your browser's privacy controls.</p>
              <h3>Contact</h3>
              <p>For privacy-related questions, please contact us at <a href="mailto:{esc(email)}">{esc(email)}</a>.</p>
            </div>
            """,
        ),
        (
            "terms.html",
            f"Terms of Service — {site_name}",
            f"Terms of service and financial disclaimer for using {site_name}.",
            f"""
            <div class="card">
              <h2>Terms of Service</h2>
              <p>Last updated: {esc(updated_utc[:10])}</p>
              <p>By accessing and using {esc(site_name)}, you agree to the following terms and conditions:</p>
              <h3>Informational Use Only</h3>
              <p>All exchange rates, historical logs, crypto prices, and gold reference figures published on {esc(site_name)} are provided strictly for general informational purposes. They are indicative mid-market rates and do not constitute financial, investment, legal, or tax advice.</p>
              <h3>No Warranty</h3>
              <p>While our automated pipeline validates incoming API data, we make no warranty regarding completeness, real-time accuracy, or uninterrupted availability. Always verify the final executable rate with your licensed bank or remittance provider before initiating any transfer.</p>
              <h3>Limitation of Liability</h3>
              <p>{esc(owner)} shall not be held liable for any direct or indirect financial loss resulting from reliance on information displayed on this site.</p>
            </div>
            """,
        ),
        (
            "contact.html",
            f"Contact Us — {site_name}",
            f"Contact {site_name} for feedback, corrections, or advertising inquiries.",
            f"""
            <div class="card">
              <h2>Contact Us</h2>
              <p>Have a question, spotted an issue with a currency page, or interested in an advertising or data partnership?</p>
              <h3>Direct Email</h3>
              <p>You can reach the {esc(owner)} at: <a href="mailto:{esc(email)}"><strong>{esc(email)}</strong></a></p>
              <h3>Response Times</h3>
              <p>We aim to review and respond to legitimate inquiries within 2–3 business days. Please note that we cannot process personal money transfers, track bank remittances, or provide individualized financial advice.</p>
            </div>
            """,
        ),
    ]

    for filename, title, desc, inner_html in pages:
        body_html = f"""
        <section class="hero">
          <div class="container">
            <div class="breadcrumb"><a href="index.html">Home</a> &rsaquo; {esc(title.split(" — ")[0])}</div>
            <h1>{esc(title.split(" — ")[0])}</h1>
            <p>{esc(desc)}</p>
          </div>
        </section>
        <div class="container main-layout">
          <div>{inner_html}</div>
          {build_sidebar(config, rates, root_prefix="")}
        </div>
        """
        rendered = render_layout(
            config=config,
            title=title,
            description=desc,
            canonical_path=filename,
            body_html=body_html,
            sidebar_html="",
            root_prefix="",
            updated_label=updated_utc,
        )
        (ROOT_DIR / filename).write_text(rendered, encoding="utf-8")


def generate_sitemap_and_robots(config: dict[str, Any], snapshot: dict[str, Any]) -> None:
    base_url = config["base_url"].rstrip("/")
    lastmod = snapshot["fetched_at_utc"][:10]

    urls = [
        ("index.html", "hourly", "1.0"),
        ("about.html", "monthly", "0.4"),
        ("privacy-policy.html", "monthly", "0.3"),
        ("terms.html", "monthly", "0.3"),
        ("contact.html", "monthly", "0.4"),
    ]
    for cur in config["currencies"]:
        urls.append((f"pages/{cur['slug']}.html", "hourly", "0.9"))

    xml_items = []
    for path, freq, prio in urls:
        xml_items.append(
            f"  <url>\n"
            f"    <loc>{esc(base_url)}/{esc(path)}</loc>\n"
            f"    <lastmod>{esc(lastmod)}</lastmod>\n"
            f"    <changefreq>{freq}</changefreq>\n"
            f"    <priority>{prio}</priority>\n"
            f"  </url>"
        )

    sitemap_xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(xml_items)
        + "\n</urlset>\n"
    )
    (ROOT_DIR / "sitemap.xml").write_text(sitemap_xml, encoding="utf-8")

    robots_txt = (
        "User-agent: *\n"
        "Allow: /\n\n"
        f"Sitemap: {base_url}/sitemap.xml\n"
    )
    (ROOT_DIR / "robots.txt").write_text(robots_txt, encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build BDT Rate Hub static site.")
    parser.add_argument(
        "--input-file",
        type=Path,
        default=None,
        help="Optional local JSON snapshot file for offline testing.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Fetch and validate data without overwriting HTML/XML files.",
    )
    args = parser.parse_args()

    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    required_codes = [c["code"] for c in config["currencies"]]

    if args.input_file:
        print(f"[INFO] Loading snapshot from {args.input_file}")
        snapshot = json.loads(args.input_file.read_text(encoding="utf-8"))
    else:
        print("[INFO] Fetching live exchange rates from public JSON APIs...")
        snapshot = fetch_live_snapshot(required_codes)

    validate_snapshot(snapshot, required_codes)
    print(
        f"[OK] Validated snapshot ({snapshot['source']}) at {snapshot['fetched_at_utc']} — "
        f"1 USD = {snapshot['rates_to_bdt']['USD']} BDT"
    )

    if args.dry_run:
        print("[INFO] Dry run enabled; no files written.")
        return 0

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LATEST_RATES_PATH.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    history = update_history(snapshot, max_days=90)

    generate_index(config, snapshot)
    generate_currency_pages(config, snapshot, history)
    generate_legal_pages(config, snapshot)
    generate_sitemap_and_robots(config, snapshot)

    print(
        f"[SUCCESS] Generated index.html, {len(config['currencies'])} currency SEO pages, "
        f"4 legal pages, sitemap.xml, and robots.txt."
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
