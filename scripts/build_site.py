#!/usr/bin/env python3
"""Automated static site generator for BDT Rate Hub — Pro Terminal Edition.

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

USER_AGENT = "BDTRateHubBot/2.0 (+https://github.com/mdmuntakim/auto-rate-hub)"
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

CRYPTO_FALLBACK_USD = {
    "BTC": 48332.0,
    "ETH": 1556.93,
    "SOL": 112.5,
    "BNB": 420.0,
    "XRP": 0.58,
    "USDT": 0.9995,
    "DOGE": 0.14,
    "ADA": 0.45,
    "TRX": 0.16,
    "LTC": 76.0,
}

GRAMS_PER_OZ = 31.1034768
GRAMS_PER_BHORI = 11.664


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


def fetch_live_snapshot(config: dict[str, Any]) -> dict[str, Any]:
    required_codes = [c["code"] for c in config["currencies"]]
    crypto_assets = config.get("crypto_assets", [])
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
        rates_to_bdt[code] = round(bdt_per_usd if code == "USD" else bdt_per_usd / usd_map[code.lower()], 4)

    crypto_usd: dict[str, float] = {}
    gold_usd_per_oz = 0.0
    cg_ids = [a["cg_id"] for a in crypto_assets if a.get("cg_id")] + ["pax-gold"]
    cg_url = f"https://api.coingecko.com/api/v3/simple/price?ids={','.join(cg_ids)}&vs_currencies=usd"
    try:
        cg = fetch_json(cg_url)
        for asset in crypto_assets:
            code, cg_id = asset["code"], asset.get("cg_id")
            if not cg_id:
                continue
            val = cg.get(cg_id, {}).get("usd")
            if isinstance(val, (int, float)) and math.isfinite(val) and val > 0:
                crypto_usd[code] = round(float(val), 4 if val < 2 else 2)
        paxg = cg.get("pax-gold", {}).get("usd")
        if isinstance(paxg, (int, float)) and math.isfinite(paxg) and paxg > 0:
            gold_usd_per_oz = round(float(paxg), 2)
    except Exception as exc:
        print(f"[WARN] CoinGecko crypto/gold fetch failed: {exc}", file=sys.stderr)

    for asset in crypto_assets:
        code = asset["code"]
        if code not in crypto_usd and code.lower() in usd_map:
            val = 1.0 / usd_map[code.lower()]
            crypto_usd[code] = round(val, 4 if val < 2 else 2)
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
    by_date = {item["date"]: item for item in history if isinstance(item, dict) and "date" in item}
    by_date[date_key] = {
        "date": date_key,
        "fetched_at_utc": snapshot["fetched_at_utc"],
        "rates_to_bdt": snapshot["rates_to_bdt"],
    }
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
    return (
        f"{comment_map[position]}\n"
        f'<div class="ad-slot{extra_cls}" data-ad-position="{position}" aria-label="Advertisement">'
        f'<span>Ad Space ({position.replace("_", " ").title()}) &mdash; configure in ads_config.js</span>'
        f"</div>"
    )


def render_converter_options(config: dict[str, Any], selected: str = "") -> str:
    parts = [f'<option value="BDT"{" selected" if selected == "BDT" else ""}>🇧🇩 BDT - Bangladeshi Taka</option>']
    parts.append('<optgroup label="Global Fiat Currencies">')
    for cur in config["currencies"]:
        c = cur["code"]
        parts.append(f'<option value="{esc(c)}"{" selected" if selected == c else ""}>{cur["flag"]} {esc(c)} - {esc(cur["name"])}</option>')
    parts.append("</optgroup>")
    parts.append('<optgroup label="Cryptocurrencies">')
    for a in config.get("crypto_assets", []):
        c = a["code"]
        parts.append(f'<option value="{esc(c)}"{" selected" if selected == c else ""}>{a["symbol"]} {esc(c)} - {esc(a["name"])}</option>')
    parts.append("</optgroup>")
    parts.append('<optgroup label="Precious Metals">')
    parts.append(f'<option value="XAU_OZ"{" selected" if selected == "XAU_OZ" else ""}>🥇 Gold (1 troy oz)</option>')
    parts.append(f'<option value="XAU_G"{" selected" if selected == "XAU_G" else ""}>🥇 Gold (1 gram)</option>')
    parts.append("</optgroup>")
    return "".join(parts)


def render_converter_card(
    config: dict[str, Any],
    usd_bdt: float,
    default_from: str = "USD",
    default_to: str = "BDT",
    default_amt: str = "100",
    heading: str = "Universal Live Converter (Fiat · Crypto · Gold)",
) -> str:
    return f"""
    <div class="card">
      <div class="card-header">
        <h2>{esc(heading)}</h2>
        <span class="badge-tag">Instant</span>
      </div>
      <div class="converter-box">
        <div class="field">
          <label for="conv-amount">Amount</label>
          <input id="conv-amount" type="number" min="0" step="any" value="{esc(default_amt)}">
        </div>
        <div class="field">
          <label for="conv-from">From</label>
          <select id="conv-from">{render_converter_options(config, default_from)}</select>
        </div>
        <button type="button" class="swap-btn" id="conv-swap" aria-label="Swap currencies" title="Swap">&#8644;</button>
        <div class="field">
          <label for="conv-to">To</label>
          <select id="conv-to">{render_converter_options(config, default_to)}</select>
        </div>
      </div>
      <div class="preset-row">
        <button type="button" class="preset-btn" data-preset="1">1</button>
        <button type="button" class="preset-btn" data-preset="10">10</button>
        <button type="button" class="preset-btn" data-preset="100">100</button>
        <button type="button" class="preset-btn" data-preset="500">500</button>
        <button type="button" class="preset-btn" data-preset="1000">1,000</button>
        <button type="button" class="preset-btn" data-preset="10000">10,000</button>
      </div>
      <div class="converter-result" aria-live="polite">
        <div>
          <div class="converter-result-value" id="conv-result-value">{esc(default_amt)} {esc(default_from)} = {format_num(float(default_amt or 100) * usd_bdt, 2)} {esc(default_to)}</div>
          <div class="converter-meta" id="conv-meta">1 {esc(default_from)} = {format_num(usd_bdt, 4)} {esc(default_to)}</div>
        </div>
        <div class="share-actions">
          <button type="button" class="share-btn" id="btn-copy-rate">📋 Copy</button>
          <button type="button" class="share-btn" id="btn-share-wa">💬 WhatsApp</button>
          <button type="button" class="share-btn" id="btn-share-tg">✈️ Telegram</button>
          <button type="button" class="share-btn" id="btn-share-x">𝕏 Share</button>
        </div>
      </div>
    </div>
    """


def render_chart_studio_card(default_mode: str = "crypto", default_asset: str = "BTC") -> str:
    return f"""
    <div class="card chart-studio" id="chart-studio">
      <div class="chart-top-bar">
        <div class="chart-asset-info">
          <div class="chart-asset-title" id="chart-asset-title">Live Market Chart</div>
          <div class="chart-price-row">
            <span class="chart-price-big" id="chart-price-big">—</span>
            <span class="change-pill up" id="chart-change-pill">LIVE</span>
          </div>
        </div>
        <div class="chart-controls">
          <div class="segmented" role="tablist" aria-label="Market type">
            <button type="button" class="seg-btn{' active' if default_mode == 'crypto' else ''}" data-chart-mode="crypto">Crypto</button>
            <button type="button" class="seg-btn{' active' if default_mode == 'fiat' else ''}" data-chart-mode="fiat">Fiat FX</button>
            <button type="button" class="seg-btn{' active' if default_mode == 'gold' else ''}" data-chart-mode="gold">Gold</button>
          </div>
          <div class="segmented" role="tablist" aria-label="Timeframe">
            <button type="button" class="seg-btn" data-chart-range="1H">1H</button>
            <button type="button" class="seg-btn active" data-chart-range="24H">24H</button>
            <button type="button" class="seg-btn" data-chart-range="7D">7D</button>
            <button type="button" class="seg-btn" data-chart-range="30D">30D</button>
            <button type="button" class="seg-btn" data-chart-range="90D">90D</button>
          </div>
        </div>
      </div>
      <div class="chart-asset-pills" id="chart-asset-pills"></div>
      <div class="chart-canvas-wrap">
        <canvas id="main-live-chart"></canvas>
        <div class="chart-loading" id="chart-loading">Loading live chart data…</div>
      </div>
      <div class="chart-metrics-row">
        <div class="mini-metric"><div class="mini-metric-label">Period High</div><div class="mini-metric-val" id="chart-metric-high">—</div></div>
        <div class="mini-metric"><div class="mini-metric-label">Period Low</div><div class="mini-metric-val" id="chart-metric-low">—</div></div>
        <div class="mini-metric"><div class="mini-metric-label">24h Vol / Type</div><div class="mini-metric-val" id="chart-metric-vol">—</div></div>
        <div class="mini-metric"><div class="mini-metric-label">BDT Equiv. / Inv.</div><div class="mini-metric-val" id="chart-metric-bdt">—</div></div>
      </div>
    </div>
    """


def build_sidebar(config: dict[str, Any], rates: dict[str, float], root_prefix: str = "") -> str:
    fx_items = "".join(
        f'<li><a href="{root_prefix}pages/{esc(cur["slug"])}.html">'
        f'<span>{cur["flag"]} {esc(cur["code"])} to BDT</span>'
        f'<strong class="mono">৳{format_num(rates[cur["code"]], 2)}</strong></a></li>'
        for cur in config["currencies"]
    )
    alert_opts = "".join(
        f'<option value="{esc(a["code"])}">{esc(a["code"])} (USD)</option>'
        for a in config.get("crypto_assets", []) if a.get("binance")
    ) + "".join(
        f'<option value="{esc(cur["code"])}">{esc(cur["code"])}/BDT</option>'
        for cur in config["currencies"][:6]
    )
    return (
        "<aside>"
        + render_ad_slot("sidebar")
        + '<div class="card">'
        + '<div class="card-header"><h2>Crypto Fear &amp; Greed</h2><span class="badge-tag">Mood</span></div>'
        + '<div class="fg-meter">'
        + '<div class="fg-score-row"><span class="fg-score" id="fg-score">—</span><span class="fg-label" id="fg-label">Loading…</span></div>'
        + '<div class="fg-bar"><div class="fg-pointer" id="fg-pointer"></div></div>'
        + '<div style="display:flex;justify-content:space-between;font-size:0.72rem;color:var(--muted);"><span>Extreme Fear</span><span>Neutral</span><span>Extreme Greed</span></div>'
        + "</div></div>"
        + '<div class="card">'
        + '<div class="card-header"><h2>Live Price Alerts</h2><span class="badge-tag">Free</span></div>'
        + '<p style="margin:0 0 8px;font-size:0.82rem;color:var(--muted);">Get notified right in your browser when a coin or currency hits your target.</p>'
        + '<form id="alert-form" class="alert-form">'
        + f'<select id="alert-asset" class="search-input">{alert_opts}</select>'
        + '<select id="alert-op" class="search-input"><option value="gte">≥ Above</option><option value="lte">≤ Below</option></select>'
        + '<input id="alert-target" class="search-input full" type="number" step="any" placeholder="Target price (e.g. 95000)">'
        + '<button type="submit" class="btn-primary full">Set Price Alert</button>'
        + '</form><ul class="alert-list" id="alert-list"></ul></div>'
        + '<div class="card"><h2>Explore Markets</h2><ul class="sidebar-list">'
        + f'<li><a href="{root_prefix}pages/crypto-rates.html"><span>🚀 Live Crypto Hub</span><strong>10 Coins →</strong></a></li>'
        + f'<li><a href="{root_prefix}pages/gold-rate-today.html"><span>🥇 Gold Price Today</span><strong>XAU Live →</strong></a></li>'
        + f'<li><a href="{root_prefix}pages/remittance-calculator.html"><span>💸 Remittance Calc</span><strong>+2.5% →</strong></a></li>'
        + f'<li><a href="{root_prefix}pages/btc-to-usd.html"><span>₿ Bitcoin Live Chart</span><strong>BTC/USD →</strong></a></li>'
        + f'<li><a href="{root_prefix}pages/eth-to-usd.html"><span>Ξ Ethereum Live Chart</span><strong>ETH/USD →</strong></a></li>'
        + f'<li><a href="{root_prefix}pages/sol-to-usd.html"><span>◎ Solana Live Chart</span><strong>SOL/USD →</strong></a></li>'
        + '</ul></div>'
        + f'<div class="card"><h2>All BDT Rate Pages</h2><ul class="sidebar-list">{fx_items}</ul></div>'
        + "</aside>"
    )


def render_layout(
    *,
    config: dict[str, Any],
    snapshot: dict[str, Any],
    history: list[dict[str, Any]],
    title: str,
    description: str,
    canonical_path: str,
    body_html: str,
    root_prefix: str = "",
    active_nav: str = "dashboard",
    json_ld: dict[str, Any] | list[dict[str, Any]] | None = None,
    updated_label: str = "",
    default_chart_mode: str = "crypto",
    default_chart_asset: str = "BTC",
) -> str:
    site_name = config["site_name"]
    base_url = config["base_url"].rstrip("/")
    canonical_url = f"{base_url}/{canonical_path.lstrip('/')}" if canonical_path else f"{base_url}/"
    ld_block = (
        '<script type="application/ld+json">\n' + json.dumps(json_ld, indent=2, ensure_ascii=False) + "\n</script>"
        if json_ld else ""
    )
    hub_payload = {
        "ratesToBdt": snapshot["rates_to_bdt"],
        "cryptoUsd": snapshot.get("crypto_usd", {}),
        "goldUsdOz": float(snapshot.get("gold_usd_per_oz") or 0.0),
        "currencies": config["currencies"],
        "cryptos": config.get("crypto_assets", []),
        "history": history[:90],
        "defaultChartMode": default_chart_mode,
        "defaultChartAsset": default_chart_asset,
        "siteUrl": base_url,
    }
    year = datetime.now(timezone.utc).year
    return f"""<!DOCTYPE html>
<html lang="en" data-theme="dark">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{esc(title)}</title>
  <meta name="description" content="{esc(description)}">
  <meta name="robots" content="index, follow">
  <link rel="canonical" href="{esc(canonical_url)}">
  <meta property="og:type" content="website">
  <meta property="og:site_name" content="{esc(site_name)}">
  <meta property="og:title" content="{esc(title)}">
  <meta property="og:description" content="{esc(description)}">
  <meta property="og:url" content="{esc(canonical_url)}">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:title" content="{esc(title)}">
  <meta name="twitter:description" content="{esc(description)}">
  <script src="https://quge5.com/88/tag.min.js" data-zone="329654" async data-cfasync="false"></script>
  <link rel="preconnect" href="https://fonts.googleapis.com">
  <link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
  <link href="https://fonts.googleapis.com/css2?family=JetBrains+Mono:wght@500;700;800&family=Plus+Jakarta+Sans:wght@400;500;600;700;800&display=swap" rel="stylesheet">
  <link rel="stylesheet" href="{root_prefix}assets/style.css">
  {ld_block}
</head>
<body>
  <header class="site-header">
    <div class="container header-inner">
      <a class="brand" href="{root_prefix}index.html">
        <span class="brand-mark">৳</span>
        <span>{esc(site_name)}<span class="brand-sub">Live FX · Crypto · Gold</span></span>
      </a>
      <nav class="nav-links" aria-label="Primary">
        <a href="{root_prefix}index.html" class="{'active' if active_nav == 'dashboard' else ''}">Dashboard</a>
        <a href="{root_prefix}pages/crypto-rates.html" class="nav-pill-hot{' active' if active_nav == 'crypto' else ''}">Crypto Live</a>
        <a href="{root_prefix}pages/gold-rate-today.html" class="{'active' if active_nav == 'gold' else ''}">Gold</a>
        <a href="{root_prefix}pages/remittance-calculator.html" class="{'active' if active_nav == 'remit' else ''}">Remittance Calc</a>
        <a href="{root_prefix}pages/usd-to-bdt.html" class="{'active' if active_nav == 'USD' else ''}">USD/BDT</a>
        <a href="{root_prefix}pages/eur-to-bdt.html" class="{'active' if active_nav == 'EUR' else ''}">EUR/BDT</a>
        <a href="{root_prefix}about.html" class="{'active' if active_nav == 'about' else ''}">About</a>
      </nav>
      <div class="header-actions">
        <span class="live-status-pill"><span class="pulse-dot" aria-hidden="true"></span><span id="live-status-text">LIVE</span></span>
        <button type="button" class="icon-btn" id="theme-toggle" aria-label="Toggle theme">☀️ Light</button>
      </div>
    </div>
  </header>
  <div class="ticker-wrap" aria-label="Live market ticker"><div class="ticker-track" id="ticker-track"></div></div>
  <main>{body_html}</main>
  <footer class="site-footer">
    <div class="container">
      <div class="footer-inner">
        <div>&copy; {year} {esc(site_name)}. Real-time FX, Crypto &amp; Gold Terminal.</div>
        <div class="footer-links">
          <a href="{root_prefix}index.html">Dashboard</a>
          <a href="{root_prefix}pages/crypto-rates.html">Crypto Markets</a>
          <a href="{root_prefix}pages/gold-rate-today.html">Gold Live</a>
          <a href="{root_prefix}pages/remittance-calculator.html">Remittance Calc</a>
          <a href="{root_prefix}about.html">About</a>
          <a href="{root_prefix}privacy-policy.html">Privacy Policy</a>
          <a href="{root_prefix}terms.html">Terms</a>
          <a href="{root_prefix}contact.html">Contact</a>
          <a href="{root_prefix}sitemap.xml">Sitemap</a>
        </div>
      </div>
      <p class="disclaimer-note">
        Market rates, cryptocurrency prices, and gold references are indicative informational feeds (mid-market FX snapshots via GitHub Actions + real-time crypto streams). Actual bank, exchange house, or remittance payouts may include spreads, fees, or incentives. Not financial advice.
        {f" Snapshot updated: {esc(updated_label)}." if updated_label else ""}
      </p>
    </div>
  </footer>
  <script>window.HUB_DATA = {json.dumps(hub_payload, ensure_ascii=False)};</script>
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.3/dist/chart.umd.min.js" defer></script>
  <script src="{root_prefix}assets/app.js" defer></script>
  <script src="{root_prefix}ads_config.js"></script>
</body>
</html>
"""


def render_crypto_table_card(
    config: dict[str, Any],
    crypto: dict[str, float],
    usd_bdt: float,
    root_prefix: str = "",
    title: str = "Live Cryptocurrency Markets",
) -> str:
    rows = []
    for a in config.get("crypto_assets", []):
        code = a["code"]
        price = float(crypto.get(code, 0))
        if price <= 0:
            continue
        dec = 4 if price < 1 else 2
        bdt_val = price * usd_bdt
        link_cell = (
            f'<a href="{root_prefix}pages/{esc(a["slug"])}.html">Chart →</a>'
            if a.get("slug") else f'<a href="{root_prefix}pages/crypto-rates.html">View →</a>'
        )
        rows.append(
            f'<tr data-search-text="{esc(code)} {esc(a["name"])}">'
            f'<td><div class="coin-cell">'
            f'<button type="button" class="fav-star" data-fav="{esc(code)}" aria-label="Pin {esc(code)}">☆</button>'
            f'<span class="coin-badge" style="background:{esc(a["color"])}">{a["symbol"]}</span>'
            f'<div><strong>{esc(a["name"])}</strong><div class="coin-sub">{esc(code)}</div></div>'
            f'</div></td>'
            f'<td class="num mono" data-live-usd="{esc(code)}">${format_num(price, dec)}</td>'
            f'<td class="num"><span class="change-pill up" data-live-chg="{esc(code)}">LIVE</span></td>'
            f'<td class="num mono" data-live-bdt="{esc(code)}">৳{format_num(bdt_val, 0 if price >= 1 else 2)}</td>'
            f'<td class="num mono" data-live-vol="{esc(code)}">—</td>'
            f'<td style="width:110px;"><div data-sparkline="C_{esc(code)}" data-spark-color="{esc(a["color"])}" data-spark-base="{price}"></div></td>'
            f'<td>{link_cell}</td></tr>'
        )
    return f"""
    <div class="card">
      <div class="card-header">
        <h2>🚀 {esc(title)}</h2>
        <div class="segmented">
          <button type="button" class="seg-btn active" data-crypto-cur="USD">USD</button>
          <button type="button" class="seg-btn" data-crypto-cur="BDT">BDT</button>
        </div>
      </div>
      <div class="filter-bar">
        <input type="search" class="search-input" placeholder="Search Bitcoin, Ethereum, Solana, XRP…" data-filter-target="crypto-table-body">
      </div>
      <div class="table-wrap">
        <table>
          <thead><tr><th>Asset</th><th class="num">Live Price</th><th class="num">24h Change</th><th class="num">BDT Value</th><th class="num">24h Vol</th><th>7D Curve</th><th>Chart</th></tr></thead>
          <tbody id="crypto-table-body">{"".join(rows)}</tbody>
        </table>
      </div>
    </div>
    """


def generate_index(config: dict[str, Any], snapshot: dict[str, Any], history: list[dict[str, Any]]) -> None:
    rates = snapshot["rates_to_bdt"]
    crypto = snapshot.get("crypto_usd", {})
    gold_oz = float(snapshot.get("gold_usd_per_oz") or 0.0)
    usd_bdt = float(rates["USD"])
    updated_utc = snapshot["fetched_at_utc"].replace("T", " ").replace("Z", " UTC")
    gold_bdt_bhori = (gold_oz * usd_bdt / GRAMS_PER_OZ) * GRAMS_PER_BHORI

    fx_cards = "".join(
        f'<a class="rate-card" href="pages/{esc(cur["slug"])}.html" data-search-text="{esc(cur["code"])} {esc(cur["name"])} {esc(cur["region"])}">'
        f'<div class="rate-card-head"><span>{cur["flag"]} {esc(cur["code"])} / BDT</span>'
        f'<button type="button" class="fav-star" data-fav="{esc(cur["code"])}" aria-label="Pin {esc(cur["code"])}">☆</button></div>'
        f'<div class="rate-value">৳{format_num(rates[cur["code"]], 2)}</div>'
        f'<div class="rate-sub"><span>1 BDT = {1.0/rates[cur["code"]]:.4f} {esc(cur["code"])}</span><span>{esc(cur["symbol"])}</span></div>'
        f'<div data-sparkline="F_{esc(cur["code"])}" data-spark-color="#10b981" data-spark-base="{rates[cur["code"]]}"></div></a>'
        for cur in config["currencies"]
    )
    body_html = f"""
    <section class="hero">
      <div class="container hero-grid">
        <div>
          <div class="hero-eyebrow"><span class="pulse-dot"></span> Real-Time Global Market Terminal</div>
          <h1>{esc(config["site_tagline"])}</h1>
          <p>Sub-second crypto streaming charts, 12 global fiat exchange rates to BDT, live gold spot tracking, universal converter, browser price alerts, and Bangladesh remittance calculator.</p>
          <div class="update-badge"><span class="pulse-dot" aria-hidden="true"></span><span>FX Snapshot: {esc(updated_utc)} &middot; Crypto: Live WebSocket</span></div>
        </div>
        <div class="hero-stats">
          <div class="hero-stat-card"><div class="hero-stat-label">🇺🇸 USD / BDT</div><div class="hero-stat-val">৳{format_num(usd_bdt, 2)}</div><div class="hero-stat-sub">Mid-market FX</div></div>
          <div class="hero-stat-card"><div class="hero-stat-label">₿ Bitcoin</div><div class="hero-stat-val" data-hero-price="BTC">${format_num(float(crypto.get("BTC", 0)), 0)}</div><div class="hero-stat-sub" data-hero-chg="BTC">Streaming live…</div></div>
          <div class="hero-stat-card"><div class="hero-stat-label">Ξ Ethereum</div><div class="hero-stat-val" data-hero-price="ETH">${format_num(float(crypto.get("ETH", 0)), 2)}</div><div class="hero-stat-sub" data-hero-chg="ETH">Streaming live…</div></div>
          <div class="hero-stat-card"><div class="hero-stat-label">🥇 Gold (1 oz)</div><div class="hero-stat-val">${format_num(gold_oz, 0)}</div><div class="hero-stat-sub">৳{format_num(gold_bdt_bhori, 0)} / bhori</div></div>
          <div class="hero-stat-card"><div class="hero-stat-label">🇪🇺 EUR / BDT</div><div class="hero-stat-val">৳{format_num(rates["EUR"], 2)}</div><div class="hero-stat-sub">Eurozone</div></div>
          <div class="hero-stat-card"><div class="hero-stat-label">🇬🇧 GBP / BDT</div><div class="hero-stat-val">৳{format_num(rates["GBP"], 2)}</div><div class="hero-stat-sub">United Kingdom</div></div>
        </div>
      </div>
    </section>
    <div class="container">{render_ad_slot("top")}</div>
    <div class="container main-layout">
      <div>
        {render_chart_studio_card(default_mode="crypto", default_asset="BTC")}
        {render_converter_card(config, usd_bdt, "USD", "BDT", "100")}
        {render_crypto_table_card(config, crypto, usd_bdt, root_prefix="")}
        {render_ad_slot("in_content")}
        <div class="card">
          <div class="card-header"><h2>💱 Live Fiat Exchange Rates to BDT</h2><span class="badge-tag">{len(config["currencies"])} Currencies</span></div>
          <div class="filter-bar"><input type="search" class="search-input" placeholder="Filter USD, EUR, GBP, SAR, AED, KWD…" data-filter-target="fx-cards-grid"></div>
          <div class="rates-grid" id="fx-cards-grid">{fx_cards}</div>
        </div>
        <div class="card">
          <div class="card-header"><h2>🔥 Explore Pro Market Tools</h2></div>
          <div class="hub-grid">
            <a class="hub-tile" href="pages/crypto-rates.html"><span class="hub-tile-icon">🚀</span><span class="hub-tile-title">Global Crypto Terminal</span><span class="hub-tile-desc">Live BTC, ETH, SOL, BNB, XRP, DOGE, ADA charts &amp; USD/BDT prices.</span></a>
            <a class="hub-tile" href="pages/gold-rate-today.html"><span class="hub-tile-icon">🥇</span><span class="hub-tile-title">Gold Price Today</span><span class="hub-tile-desc">Live XAU spot per troy oz, gram, and 1 bhori (11.664g) in BDT.</span></a>
            <a class="hub-tile" href="pages/remittance-calculator.html"><span class="hub-tile-icon">💸</span><span class="hub-tile-title">Remittance Calculator</span><span class="hub-tile-desc">Calculate net BDT payout with transfer fee &amp; 2.5% incentive.</span></a>
            <a class="hub-tile" href="pages/btc-to-usd.html"><span class="hub-tile-icon">₿</span><span class="hub-tile-title">Bitcoin Live Chart</span><span class="hub-tile-desc">Interactive BTC/USD &amp; BTC/BDT charts across 1H to 90D.</span></a>
          </div>
        </div>
        <div class="card">
          <h2>Full BDT Conversion Matrix</h2>
          <div class="table-wrap">
            <table>
              <thead><tr><th>Currency</th><th class="num">1 Unit</th><th class="num">100 Units</th><th class="num">1,000 Units</th><th>Chart</th></tr></thead>
              <tbody>{"".join(f'<tr><td>{c["flag"]} <strong>{esc(c["code"])}</strong> &mdash; {esc(c["name"])}</td><td class="num mono">৳{format_num(rates[c["code"]], 2)}</td><td class="num mono">৳{format_num(rates[c["code"]]*100, 2)}</td><td class="num mono">৳{format_num(rates[c["code"]]*1000, 2)}</td><td><a href="pages/{esc(c["slug"])}.html">View →</a></td></tr>' for c in config["currencies"])}</tbody>
            </table>
          </div>
        </div>
      </div>
      {build_sidebar(config, rates, root_prefix="")}
    </div>
    """
    json_ld = {"@context": "https://schema.org", "@type": "WebSite", "name": config["site_name"], "url": f"{config['base_url'].rstrip('/')}/", "description": config["site_tagline"]}
    (ROOT_DIR / "index.html").write_text(
        render_layout(
            config=config, snapshot=snapshot, history=history,
            title=f"{config['site_name']} — Live Currency, Crypto & Gold Charts (USD, BTC, ETH, BDT)",
            description="Track live global currency exchange rates to BDT, real-time Bitcoin, Ethereum, Solana cryptocurrency charts, live Gold spot price, and instant universal converter.",
            canonical_path="index.html", body_html=body_html, root_prefix="", active_nav="dashboard",
            json_ld=json_ld, updated_label=updated_utc, default_chart_mode="crypto", default_chart_asset="BTC",
        ),
        encoding="utf-8",
    )


def generate_currency_pages(config: dict[str, Any], snapshot: dict[str, Any], history: list[dict[str, Any]]) -> None:
    PAGES_DIR.mkdir(parents=True, exist_ok=True)
    rates = snapshot["rates_to_bdt"]
    updated_utc = snapshot["fetched_at_utc"].replace("T", " ").replace("Z", " UTC")
    for cur in config["currencies"]:
        code, name, symbol, flag, slug = cur["code"], cur["name"], cur["symbol"], cur["flag"], cur["slug"]
        rate = float(rates[code])
        inverse = 1.0 / rate if rate else 0.0
        q_rows = "".join(
            f'<tr><td>{amt:,} {esc(code)}</td><td class="num mono">৳{format_num(amt * rate, 2)}</td><td>{amt:,} BDT</td><td class="num mono">{format_num(amt * inverse, 4)} {esc(code)}</td></tr>'
            for amt in [1, 5, 10, 50, 100, 500, 1000, 5000, 10000]
        )
        hist_rows, prev = [], None
        for entry in history[:30]:
            if code not in entry.get("rates_to_bdt", {}):
                continue
            r_val = float(entry["rates_to_bdt"][code])
            chg = "—" if prev is None or prev <= 0 else f"{'+' if r_val > prev else ''}{r_val - prev:.2f} ({'+' if r_val > prev else ''}{((r_val - prev)/prev)*100:.2f}%)"
            hist_rows.append(f'<tr><td>{esc(entry["date"])}</td><td class="num mono">৳{format_num(r_val, 4)}</td><td class="num mono">{esc(chg)}</td></tr>')
            prev = r_val
        faqs = [
            (f"What is 1 {code} to BDT today?", f"As of {updated_utc}, 1 {name} ({code}) equals approximately {format_num(rate, 4)} BDT at the mid-market reference rate."),
            (f"How much is 100 {code} in Bangladeshi Taka?", f"100 {code} equals roughly ৳{format_num(100 * rate, 2)} BDT."),
            (f"How much is 1,000 {code} in BDT?", f"1,000 {name} ({code}) converts to approximately ৳{format_num(1000 * rate, 2)} BDT before transfer fees."),
            (f"Do official {code} to BDT remittances receive the 2.5% incentive?", "Yes, eligible remittances sent through official banking channels or licensed providers may qualify for the 2.5% Bangladesh government cash incentive."),
        ]
        faq_ld = {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]}
        body_html = f"""
        <section class="hero"><div class="container"><div class="breadcrumb"><a href="../index.html">Home</a> &rsaquo; {esc(code)} to BDT</div><h1>{flag} {esc(name)} ({esc(code)}) to Bangladeshi Taka (BDT)</h1><p>{esc(cur["remittance_note"])}</p><div class="update-badge"><span class="pulse-dot"></span><span>Updated: {esc(updated_utc)}</span></div></div></section>
        <div class="container">{render_ad_slot("top")}</div>
        <div class="container main-layout">
          <div>
            <div class="card"><h2>Current {esc(code)} / BDT Key Rates</h2><div class="kpi-pair">
              <div class="kpi-box"><div class="kpi-label">1 {esc(code)} to BDT</div><div class="kpi-val">৳{format_num(rate, 4)}</div></div>
              <div class="kpi-box"><div class="kpi-label">1 BDT to {esc(code)}</div><div class="kpi-val">{symbol}{format_num(inverse, 4)}</div></div>
              <div class="kpi-box"><div class="kpi-label">100 {esc(code)}</div><div class="kpi-val">৳{format_num(rate * 100, 2)}</div></div>
              <div class="kpi-box"><div class="kpi-label">1,000 {esc(code)} (+2.5%)</div><div class="kpi-val">৳{format_num(rate * 1000 * 1.025, 0)}</div></div>
            </div></div>
            {render_chart_studio_card(default_mode="fiat", default_asset=code)}
            {render_converter_card(config, rate, code, "BDT", "100", f"{code} to BDT Live Converter")}
            <div class="card"><h2>{esc(code)} to BDT Quick Conversion Table</h2><div class="table-wrap"><table><thead><tr><th>{esc(code)} Amount</th><th class="num">Value in BDT</th><th>BDT Amount</th><th class="num">Value in {esc(code)}</th></tr></thead><tbody>{q_rows}</tbody></table></div></div>
            {render_ad_slot("in_content")}
            <div class="card"><h2>Historical {esc(code)} / BDT Log</h2><div class="table-wrap"><table><thead><tr><th>Date (UTC)</th><th class="num">1 {esc(code)} (BDT)</th><th class="num">Change</th></tr></thead><tbody>{"".join(hist_rows) if hist_rows else '<tr><td colspan="3">History builds automatically on subsequent daily runs.</td></tr>'}</tbody></table></div></div>
            <div class="card"><h2>Frequently Asked Questions</h2>{"".join(f'<div class="faq-item"><h3>{esc(q)}</h3><p>{esc(a)}</p></div>' for q, a in faqs)}</div>
          </div>
          {build_sidebar(config, rates, root_prefix="../")}
        </div>
        """
        (PAGES_DIR / f"{slug}.html").write_text(
            render_layout(
                config=config, snapshot=snapshot, history=history,
                title=f"{code} to BDT Today: 1 {name} = ৳{format_num(rate, 2)} | {config['site_name']}",
                description=f"Live {name} ({code}) to BDT exchange rate chart today. 1 {code} = {format_num(rate, 4)} BDT. Instant converter, historical log & remittance guide.",
                canonical_path=f"pages/{slug}.html", body_html=body_html, root_prefix="../", active_nav=code,
                json_ld=faq_ld, updated_label=updated_utc, default_chart_mode="fiat", default_chart_asset=code,
            ),
            encoding="utf-8",
        )


def generate_crypto_hub_and_coin_pages(config: dict[str, Any], snapshot: dict[str, Any], history: list[dict[str, Any]]) -> None:
    PAGES_DIR.mkdir(parents=True, exist_ok=True)
    rates, crypto, usd_bdt = snapshot["rates_to_bdt"], snapshot.get("crypto_usd", {}), float(snapshot["rates_to_bdt"]["USD"])
    updated_utc = snapshot["fetched_at_utc"].replace("T", " ").replace("Z", " UTC")

    hub_body = f"""
    <section class="hero"><div class="container"><div class="breadcrumb"><a href="../index.html">Home</a> &rsaquo; Crypto Markets</div><h1>🚀 Live Cryptocurrency Prices &amp; Interactive Charts</h1><p>Real-time WebSocket prices, 24h changes, volume, interactive 1H–90D charts, and instant USD/BDT conversions for Bitcoin, Ethereum, Solana, BNB, XRP, Dogecoin &amp; more.</p><div class="update-badge"><span class="pulse-dot"></span><span>Streaming live market data</span></div></div></section>
    <div class="container">{render_ad_slot("top")}</div>
    <div class="container main-layout"><div>{render_chart_studio_card("crypto", "BTC")}{render_crypto_table_card(config, crypto, usd_bdt, "../", "All Tracked Cryptocurrencies (USD & BDT)")}{render_ad_slot("in_content")}{render_converter_card(config, usd_bdt, "BTC", "USD", "1", "Crypto ↔ Fiat Instant Converter")}</div>{build_sidebar(config, rates, "../")}</div>
    """
    (PAGES_DIR / "crypto-rates.html").write_text(
        render_layout(
            config=config, snapshot=snapshot, history=history,
            title=f"Live Crypto Prices Today: BTC, ETH, SOL, XRP Charts | {config['site_name']}",
            description="Track real-time Bitcoin, Ethereum, Solana, BNB, XRP, DOGE, ADA, TRX & LTC live charts, 24h price changes, volume, and instant USD/BDT converter.",
            canonical_path="pages/crypto-rates.html", body_html=hub_body, root_prefix="../", active_nav="crypto",
            updated_label=updated_utc, default_chart_mode="crypto", default_chart_asset="BTC",
        ),
        encoding="utf-8",
    )

    for asset in config.get("crypto_assets", []):
        slug = asset.get("slug")
        if not slug:
            continue
        code, name, price = asset["code"], asset["name"], float(crypto.get(asset["code"], 100))
        faqs = [
            (f"What is the live {name} ({code}) price today?", f"Our terminal streams live {code}/USD prices directly with a current snapshot around ${format_num(price, 2)} (≈ ৳{format_num(price * usd_bdt, 0)} BDT)."),
            (f"How can I track {code} price alerts?", f"Use the free Live Price Alerts widget in the sidebar to set a target price for {code} and receive instant browser notifications."),
        ]
        faq_ld = {"@context": "https://schema.org", "@type": "FAQPage", "mainEntity": [{"@type": "Question", "name": q, "acceptedAnswer": {"@type": "Answer", "text": a}} for q, a in faqs]}
        coin_body = f"""
        <section class="hero"><div class="container"><div class="breadcrumb"><a href="../index.html">Home</a> &rsaquo; <a href="crypto-rates.html">Crypto</a> &rsaquo; {esc(code)}/USD</div><h1>{asset["symbol"]} {esc(name)} ({esc(code)}) Live Price &amp; Chart Today</h1><p>Real-time {esc(code)} to USD and Bangladeshi Taka (BDT) price chart with 1H, 24H, 7D, 30D, and 90D timeframes plus instant conversion calculator.</p><div class="update-badge"><span class="pulse-dot"></span><span>Live WebSocket Feed</span></div></div></section>
        <div class="container">{render_ad_slot("top")}</div>
        <div class="container main-layout"><div>{render_chart_studio_card("crypto", code)}{render_converter_card(config, price, code, "USD", "1", f"{code} to USD / BDT Converter")}{render_ad_slot("in_content")}{render_crypto_table_card(config, crypto, usd_bdt, "../", "Compare With Other Cryptocurrencies")}<div class="card"><h2>Frequently Asked Questions</h2>{"".join(f'<div class="faq-item"><h3>{esc(q)}</h3><p>{esc(a)}</p></div>' for q, a in faqs)}</div></div>{build_sidebar(config, rates, "../")}</div>
        """
        (PAGES_DIR / f"{slug}.html").write_text(
            render_layout(
                config=config, snapshot=snapshot, history=history,
                title=f"{name} ({code}) Price Today: Live Chart & Converter | {config['site_name']}",
                description=f"Live {name} ({code}) price chart in USD and BDT. Real-time streaming updates, 1H–90D interactive chart, and instant {code} calculator.",
                canonical_path=f"pages/{slug}.html", body_html=coin_body, root_prefix="../", active_nav="crypto",
                json_ld=faq_ld, updated_label=updated_utc, default_chart_mode="crypto", default_chart_asset=code,
            ),
            encoding="utf-8",
        )


def generate_gold_and_remittance_pages(config: dict[str, Any], snapshot: dict[str, Any], history: list[dict[str, Any]]) -> None:
    rates, usd_bdt = snapshot["rates_to_bdt"], float(snapshot["rates_to_bdt"]["USD"])
    gold_oz = float(snapshot.get("gold_usd_per_oz") or 3500.0)
    gold_g = gold_oz / GRAMS_PER_OZ
    updated_utc = snapshot["fetched_at_utc"].replace("T", " ").replace("Z", " UTC")

    gold_body = f"""
    <section class="hero"><div class="container"><div class="breadcrumb"><a href="../index.html">Home</a> &rsaquo; Gold Price Today</div><h1>🥇 Live Gold Price Today (XAU/USD &amp; Gold Price in Bangladesh)</h1><p>Live international spot gold reference converted into troy ounce, gram, and traditional 1 bhori / vori (11.664g) in both USD and BDT.</p><div class="update-badge"><span class="pulse-dot"></span><span>Updated: {esc(updated_utc)}</span></div></div></section>
    <div class="container">{render_ad_slot("top")}</div>
    <div class="container main-layout"><div>
      <div class="card"><h2>Gold Reference Prices (24K Spot Equivalent)</h2><div class="kpi-pair">
        <div class="kpi-box"><div class="kpi-label">1 Troy Ounce (USD)</div><div class="kpi-val">${format_num(gold_oz, 2)}</div></div>
        <div class="kpi-box"><div class="kpi-label">1 Troy Ounce (BDT)</div><div class="kpi-val">৳{format_num(gold_oz * usd_bdt, 0)}</div></div>
        <div class="kpi-box"><div class="kpi-label">1 Gram (BDT)</div><div class="kpi-val">৳{format_num(gold_g * usd_bdt, 0)}</div></div>
        <div class="kpi-box"><div class="kpi-label">1 Bhori / 11.664g (BDT)</div><div class="kpi-val">৳{format_num(gold_g * GRAMS_PER_BHORI * usd_bdt, 0)}</div></div>
      </div></div>
      {render_chart_studio_card("gold", "XAU")}{render_ad_slot("in_content")}{render_converter_card(config, gold_oz * usd_bdt, "XAU_OZ", "BDT", "1", "Gold ↔ Currency Converter")}
    </div>{build_sidebar(config, rates, "../")}</div>
    """
    (PAGES_DIR / "gold-rate-today.html").write_text(
        render_layout(
            config=config, snapshot=snapshot, history=history,
            title=f"Gold Price Today: 1 oz = ${format_num(gold_oz, 0)} | XAU Live Chart | {config['site_name']}",
            description="Live international gold price today (XAU/USD) per troy ounce, 1 gram, and 1 bhori (11.664g) in Bangladesh BDT with interactive chart.",
            canonical_path="pages/gold-rate-today.html", body_html=gold_body, root_prefix="../", active_nav="gold",
            updated_label=updated_utc, default_chart_mode="gold", default_chart_asset="XAU",
        ),
        encoding="utf-8",
    )

    cur_opts = "".join(f'<option value="{esc(c["code"])}">{c["flag"]} {esc(c["code"])} - {esc(c["name"])} (৳{format_num(rates[c["code"]], 2)})</option>' for c in config["currencies"])
    remit_body = f"""
    <section class="hero"><div class="container"><div class="breadcrumb"><a href="../index.html">Home</a> &rsaquo; Remittance Calculator</div><h1>💸 Bangladesh Remittance &amp; 2.5% Incentive Calculator</h1><p>Estimate the exact net BDT payout your family receives after provider fees and the official 2.5% Bangladesh government cash incentive.</p></div></section>
    <div class="container">{render_ad_slot("top")}</div>
    <div class="container main-layout"><div>
      <div class="card"><h2>Calculate Net Remittance Payout</h2>
        <div class="converter-box" style="grid-template-columns:1fr 1fr 1fr;">
          <div class="field"><label for="remit-amt">Send Amount</label><input id="remit-amt" type="number" min="0" step="any" value="1000"></div>
          <div class="field"><label for="remit-cur">From Currency</label><select id="remit-cur">{cur_opts}</select></div>
          <div class="field"><label for="remit-fee">Transfer Fee / Spread (%)</label><input id="remit-fee" type="number" min="0" max="15" step="0.1" value="0.5"></div>
        </div>
        <label style="display:inline-flex;align-items:center;gap:8px;margin-top:12px;font-size:0.9rem;color:var(--text-soft);cursor:pointer;"><input id="remit-incentive" type="checkbox" checked> Include official 2.5% Bangladesh government cash incentive</label>
        <div id="remit-output" style="margin-top:14px;"></div>
      </div>
      {render_ad_slot("in_content")}{render_chart_studio_card("fiat", "USD")}
    </div>{build_sidebar(config, rates, "../")}</div>
    """
    (PAGES_DIR / "remittance-calculator.html").write_text(
        render_layout(
            config=config, snapshot=snapshot, history=history,
            title=f"Bangladesh Remittance Calculator (+2.5% Incentive) | {config['site_name']}",
            description="Free Bangladesh remittance payout calculator with 2.5% government cash incentive and transfer fee comparison for USD, SAR, AED, EUR, GBP, MYR, SGD & more.",
            canonical_path="pages/remittance-calculator.html", body_html=remit_body, root_prefix="../", active_nav="remit",
            updated_label=updated_utc, default_chart_mode="fiat", default_chart_asset="USD",
        ),
        encoding="utf-8",
    )


def generate_legal_pages(config: dict[str, Any], snapshot: dict[str, Any], history: list[dict[str, Any]]) -> None:
    site_name, email, owner, rates = config["site_name"], config["contact_email"], config["owner_name"], snapshot["rates_to_bdt"]
    updated_utc = snapshot["fetched_at_utc"].replace("T", " ").replace("Z", " UTC")
    pages = [
        ("about.html", f"About Us — {site_name}", f"Learn how {site_name} delivers real-time currency, crypto, and gold market data.", f'<div class="card"><h2>About {esc(site_name)}</h2><p>{esc(site_name)} is a modern financial market terminal providing global currency exchange rates to BDT, live cryptocurrency WebSocket streams, gold spot pricing, interactive charts, and remittance calculators.</p><h3>How Our Data Updates</h3><p>Fiat exchange rate snapshots are automatically fetched and validated on a recurring schedule via GitHub Actions, while cryptocurrency charts and ticker prices stream live in your browser.</p></div>'),
        ("privacy-policy.html", f"Privacy Policy — {site_name}", f"Privacy policy for {site_name}, including cookies and third-party advertising disclosures.", f'<div class="card"><h2>Privacy Policy</h2><p>Last updated: {esc(updated_utc[:10])}</p><p>{esc(site_name)} respects your privacy. Theme preference, watchlist, and price alerts are stored locally in your browser using localStorage.</p><h3>Cookies &amp; Third-Party Advertising</h3><p>This website may display third-party advertisements (such as Google AdSense or Monetag). Contact: <a href="mailto:{esc(email)}">{esc(email)}</a>.</p></div>'),
        ("terms.html", f"Terms of Service — {site_name}", f"Terms of service and financial disclaimer for using {site_name}.", f'<div class="card"><h2>Terms of Service</h2><p>Last updated: {esc(updated_utc[:10])}</p><p>All exchange rates, cryptocurrency prices, gold quotes, and calculators on {esc(site_name)} are provided strictly for informational purposes and do not constitute financial advice.</p><p>{esc(owner)} makes no warranty regarding uninterrupted availability or real-time execution pricing.</p></div>'),
        ("contact.html", f"Contact Us — {site_name}", f"Contact {site_name} for feedback, data corrections, or partnerships.", f'<div class="card"><h2>Contact Us</h2><p>Have feedback, feature requests, or spotted an issue? Reach the {esc(owner)} at <a href="mailto:{esc(email)}"><strong>{esc(email)}</strong></a>.</p></div>'),
    ]
    for filename, title, desc, inner_html in pages:
        body_html = f'<section class="hero"><div class="container"><div class="breadcrumb"><a href="index.html">Home</a> &rsaquo; {esc(title.split(" — ")[0])}</div><h1>{esc(title.split(" — ")[0])}</h1><p>{esc(desc)}</p></div></section><div class="container main-layout"><div>{inner_html}</div>{build_sidebar(config, rates, "")}</div>'
        (ROOT_DIR / filename).write_text(
            render_layout(config=config, snapshot=snapshot, history=history, title=title, description=desc, canonical_path=filename, body_html=body_html, root_prefix="", active_nav="about" if filename == "about.html" else "", updated_label=updated_utc),
            encoding="utf-8",
        )


def generate_sitemap_and_robots(config: dict[str, Any], snapshot: dict[str, Any]) -> None:
    base_url, lastmod = config["base_url"].rstrip("/"), snapshot["fetched_at_utc"][:10]
    urls = [("index.html", "hourly", "1.0"), ("pages/crypto-rates.html", "hourly", "0.95"), ("pages/gold-rate-today.html", "hourly", "0.92"), ("pages/remittance-calculator.html", "daily", "0.90"), ("about.html", "monthly", "0.4"), ("privacy-policy.html", "monthly", "0.3"), ("terms.html", "monthly", "0.3"), ("contact.html", "monthly", "0.4")]
    urls += [(f"pages/{c['slug']}.html", "hourly", "0.9") for c in config["currencies"]]
    urls += [(f"pages/{a['slug']}.html", "hourly", "0.92") for a in config.get("crypto_assets", []) if a.get("slug")]
    xml_items = [f"  <url>\n    <loc>{esc(base_url)}/{esc(p)}</loc>\n    <lastmod>{esc(lastmod)}</lastmod>\n    <changefreq>{f}</changefreq>\n    <priority>{pr}</priority>\n  </url>" for p, f, pr in urls]
    (ROOT_DIR / "sitemap.xml").write_text('<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(xml_items) + "\n</urlset>\n", encoding="utf-8")
    (ROOT_DIR / "robots.txt").write_text(f"User-agent: *\nAllow: /\n\nSitemap: {base_url}/sitemap.xml\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description="Build BDT Rate Hub Pro static site.")
    parser.add_argument("--input-file", type=Path, default=None)
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
    required_codes = [c["code"] for c in config["currencies"]]
    if args.input_file:
        snapshot = json.loads(args.input_file.read_text(encoding="utf-8"))
        usd = float(snapshot["rates_to_bdt"]["USD"])
        for code, per_usd in {"CAD": 1.38, "AUD": 1.54, "QAR": 3.64, "KWD": 0.307}.items():
            snapshot["rates_to_bdt"].setdefault(code, round(usd / per_usd, 4))
        for code, val in CRYPTO_FALLBACK_USD.items():
            snapshot.setdefault("crypto_usd", {}).setdefault(code, val)
    else:
        snapshot = fetch_live_snapshot(config)
    validate_snapshot(snapshot, required_codes)
    print(f"[OK] Validated snapshot ({snapshot['source']}) at {snapshot['fetched_at_utc']} — 1 USD = {snapshot['rates_to_bdt']['USD']} BDT")
    if args.dry_run:
        return 0
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    LATEST_RATES_PATH.write_text(json.dumps(snapshot, indent=2) + "\n", encoding="utf-8")
    history = update_history(snapshot, max_days=90)
    generate_index(config, snapshot, history)
    generate_currency_pages(config, snapshot, history)
    generate_crypto_hub_and_coin_pages(config, snapshot, history)
    generate_gold_and_remittance_pages(config, snapshot, history)
    generate_legal_pages(config, snapshot, history)
    generate_sitemap_and_robots(config, snapshot)
    print(f"[SUCCESS] Generated Pro Terminal site with {len(config['currencies'])} FX pages + crypto hub + coin pages + gold + remittance calc.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
