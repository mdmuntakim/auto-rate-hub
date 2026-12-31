/* ============================================================================
   BDT Rate Hub — Real-Time Market Engine (assets/app.js)
   Live Binance WebSocket • Chart.js Studio • Universal Converter • Alerts
   ============================================================================ */
(function () {
  "use strict";

  const DATA = window.HUB_DATA || {
    ratesToBdt: { BDT: 1, USD: 125.2654 },
    cryptoUsd: {},
    goldUsdOz: 3500,
    currencies: [],
    cryptos: [],
    history: [],
    defaultChartAsset: "BTC",
    defaultChartMode: "crypto",
    siteUrl: "https://mdmuntakim.github.io/auto-rate-hub"
  };

  function getSystemTheme() {
    return window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
  }

  function getSavedTheme() {
    try {
      const saved = localStorage.getItem("brh_theme");
      return saved === "light" || saved === "dark" ? saved : null;
    } catch (e) {
      return null;
    }
  }

  const state = {
    theme: getSavedTheme() || getSystemTheme(),
    ratesToBdt: Object.assign({ BDT: 1 }, DATA.ratesToBdt),
    cryptoUsd: Object.assign({}, DATA.cryptoUsd),
    cryptoChange24h: {},
    cryptoHigh24h: {},
    cryptoLow24h: {},
    cryptoVol24h: {},
    goldUsdOz: Number(DATA.goldUsdOz) || 0,
    favs: new Set(JSON.parse(localStorage.getItem("brh_favs") || "[]")),
    alerts: JSON.parse(localStorage.getItem("brh_alerts") || "[]"),
    chartMode: DATA.defaultChartMode || "crypto",
    chartAsset: DATA.defaultChartAsset || "BTC",
    chartRange: "24H",
    chartInstance: null,
    chartSeries: [],
    cryptoDisplayCur: "USD",
    ws: null
  };

  const BINANCE_SYMBOLS = {};
  (DATA.cryptos || []).forEach((c) => {
    if (c.binance) BINANCE_SYMBOLS[c.binance.toUpperCase()] = c.code;
  });
  const CRYPTO_META = {};
  (DATA.cryptos || []).forEach((c) => { CRYPTO_META[c.code] = c; });
  const FIAT_META = {};
  (DATA.currencies || []).forEach((c) => { FIAT_META[c.code] = c; });

  function fmt(num, dec) {
    const n = Number(num);
    if (!Number.isFinite(n)) return "—";
    if (dec === undefined) {
      if (Math.abs(n) >= 1) dec = 2;
      else if (Math.abs(n) >= 0.01) dec = 4;
      else dec = 6;
    }
    return n.toLocaleString("en-US", { minimumFractionDigits: dec, maximumFractionDigits: dec });
  }

  function fmtCompact(num) {
    const n = Number(num);
    if (!Number.isFinite(n) || n <= 0) return "—";
    if (n >= 1e9) return "$" + (n / 1e9).toFixed(2) + "B";
    if (n >= 1e6) return "$" + (n / 1e6).toFixed(2) + "M";
    if (n >= 1e3) return "$" + (n / 1e3).toFixed(1) + "K";
    return "$" + n.toFixed(0);
  }

  function flashEl(el, isUp) {
    if (!el) return;
    el.classList.remove("flash-up", "flash-down");
    void el.offsetWidth;
    el.classList.add(isUp ? "flash-up" : "flash-down");
  }

  let toastTimer = null;
  function showToast(msg) {
    let el = document.getElementById("brh-toast");
    if (!el) {
      el = document.createElement("div");
      el.id = "brh-toast";
      el.className = "toast";
      document.body.appendChild(el);
    }
    el.textContent = msg;
    el.classList.add("show");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), 2600);
  }

  function getUnitValueInBdt(code) {
    if (code === "BDT") return 1;
    if (state.ratesToBdt[code]) return Number(state.ratesToBdt[code]);
    const usdBdt = Number(state.ratesToBdt.USD) || 1;
    if (code === "XAU_OZ") return state.goldUsdOz * usdBdt;
    if (code === "XAU_G") return (state.goldUsdOz / 31.1034768) * usdBdt;
    if (state.cryptoUsd[code]) return Number(state.cryptoUsd[code]) * usdBdt;
    return 1;
  }

  function updateThemeButton() {
    const btn = document.getElementById("theme-toggle");
    if (!btn) return;
    btn.textContent = state.theme === "dark" ? "☀️ Light" : "🌙 Dark";
    btn.setAttribute("aria-label", "Switch to " + (state.theme === "dark" ? "light" : "dark") + " mode");
  }

  function applyTheme(theme, persist) {
    state.theme = theme === "light" ? "light" : "dark";
    if (persist) {
      document.documentElement.setAttribute("data-theme", state.theme);
      try { localStorage.setItem("brh_theme", state.theme); } catch (e) {}
    } else {
      document.documentElement.removeAttribute("data-theme");
    }
    updateThemeButton();
    if (state.chartInstance) updateChartThemeColors();
  }

  function initTheme() {
    const saved = getSavedTheme();
    if (saved) applyTheme(saved, true);
    else applyTheme(getSystemTheme(), false);

    const btn = document.getElementById("theme-toggle");
    if (btn) {
      btn.addEventListener("click", () => applyTheme(state.theme === "dark" ? "light" : "dark", true));
    }
    if (window.matchMedia) {
      const mq = window.matchMedia("(prefers-color-scheme: dark)");
      const onChange = (e) => {
        if (!getSavedTheme()) applyTheme(e.matches ? "dark" : "light", false);
      };
      if (mq.addEventListener) mq.addEventListener("change", onChange);
      else if (mq.addListener) mq.addListener(onChange);
    }
  }

  function buildTickerHtml() {
    const items = [];
    ["USD", "EUR", "GBP", "SAR", "AED", "MYR", "SGD", "INR"].forEach((code) => {
      if (!state.ratesToBdt[code]) return;
      const meta = FIAT_META[code] || { flag: "" };
      items.push(
        `<span class="ticker-item" data-jump-mode="fiat" data-jump-asset="${code}">` +
          `<span class="ticker-sym">${meta.flag || ""} ${code}/BDT</span>` +
          `<span class="ticker-price" data-ticker-price="FIAT_${code}">৳${fmt(state.ratesToBdt[code], 2)}</span>` +
        `</span>`
      );
    });
    (DATA.cryptos || []).forEach((c) => {
      const price = state.cryptoUsd[c.code];
      if (!price) return;
      const chg = state.cryptoChange24h[c.code];
      const chgHtml = Number.isFinite(chg)
        ? `<span class="ticker-chg ${chg >= 0 ? "up" : "dn"}" data-ticker-chg="${c.code}">${chg >= 0 ? "+" : ""}${chg.toFixed(2)}%</span>`
        : `<span class="ticker-chg up" data-ticker-chg="${c.code}">LIVE</span>`;
      items.push(
        `<span class="ticker-item" data-jump-mode="crypto" data-jump-asset="${c.code}">` +
          `<span class="ticker-sym" style="color:${c.color}">${c.symbol} ${c.code}</span>` +
          `<span class="ticker-price" data-ticker-price="${c.code}">$${fmt(price, price < 1 ? 4 : 2)}</span>` +
          chgHtml +
        `</span>`
      );
    });
    if (state.goldUsdOz > 0) {
      items.push(
        `<span class="ticker-item" data-jump-mode="gold" data-jump-asset="XAU">` +
          `<span class="ticker-sym" style="color:#d97706">🥇 XAU/USD</span>` +
          `<span class="ticker-price">$${fmt(state.goldUsdOz, 2)}</span>` +
        `</span>`
      );
    }
    const joined = items.join("");
    return joined + joined;
  }

  function initTicker() {
    const track = document.getElementById("ticker-track");
    if (!track) return;
    track.innerHTML = buildTickerHtml();
    track.addEventListener("click", (e) => {
      const item = e.target.closest(".ticker-item");
      if (!item) return;
      const mode = item.getAttribute("data-jump-mode");
      const asset = item.getAttribute("data-jump-asset");
      const studio = document.getElementById("chart-studio");
      if (studio && mode && asset) {
        selectChart(mode, asset);
        studio.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    });
  }

  function renderSparklineSvg(values, color) {
    if (!Array.isArray(values) || values.length < 2) return "";
    const w = 160, h = 30;
    const min = Math.min(...values), max = Math.max(...values);
    const range = max - min || 1;
    const pts = values.map((v, i) => `${((i / (values.length - 1)) * w).toFixed(1)},${(h - 3 - ((v - min) / range) * (h - 6)).toFixed(1)}`).join(" ");
    const gradId = "sg_" + Math.random().toString(36).slice(2, 8);
    return (
      `<svg class="sparkline-svg" viewBox="0 0 ${w} ${h}" preserveAspectRatio="none" aria-hidden="true">` +
      `<defs><linearGradient id="${gradId}" x1="0" y1="0" x2="0" y2="1">` +
      `<stop offset="0%" stop-color="${color}" stop-opacity="0.18"/>` +
      `<stop offset="100%" stop-color="${color}" stop-opacity="0.0"/>` +
      `</linearGradient></defs>` +
      `<polygon points="0,${h} ${pts} ${w},${h}" fill="url(#${gradId})"/>` +
      `<polyline points="${pts}" fill="none" stroke="${color}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/>` +
      `</svg>`
    );
  }

  function seededWave(seed, base, pctSpread) {
    let h = 0;
    for (let i = 0; i < seed.length; i++) h = (h * 31 + seed.charCodeAt(i)) >>> 0;
    const pts = [];
    let cur = base;
    for (let i = 0; i < 16; i++) {
      h = (h * 1664525 + 1013904223) >>> 0;
      cur = cur * (1 + (((h / 4294967296) - 0.48) * pctSpread));
      pts.push(cur);
    }
    pts[pts.length - 1] = base;
    return pts;
  }

  function updateCryptoDomPrice(code, price, chg, high, low, vol) {
    const prev = state.cryptoUsd[code];
    state.cryptoUsd[code] = price;
    if (Number.isFinite(chg)) state.cryptoChange24h[code] = chg;
    if (Number.isFinite(high)) state.cryptoHigh24h[code] = high;
    if (Number.isFinite(low)) state.cryptoLow24h[code] = low;
    if (Number.isFinite(vol)) state.cryptoVol24h[code] = vol;

    const isUp = prev === undefined ? (chg >= 0) : price >= prev;
    const priceChanged = prev !== undefined && Math.abs(price - prev) > 0;
    const usdBdt = Number(state.ratesToBdt.USD) || 1;
    const useBdt = state.cryptoDisplayCur === "BDT";
    const dec = price < 1 ? 4 : 2;
    const formattedUsd = "$" + fmt(price, dec);
    const formattedBdt = "৳" + fmt(price * usdBdt, price < 1 ? 2 : 0);

    document.querySelectorAll(`[data-ticker-price="${code}"]`).forEach((el) => {
      el.textContent = formattedUsd;
      if (priceChanged) flashEl(el, isUp);
    });
    if (Number.isFinite(chg)) {
      document.querySelectorAll(`[data-ticker-chg="${code}"]`).forEach((el) => {
        el.textContent = (chg >= 0 ? "+" : "") + chg.toFixed(2) + "%";
        el.className = "ticker-chg " + (chg >= 0 ? "up" : "dn");
      });
    }
    const heroEl = document.querySelector(`[data-hero-price="${code}"]`);
    if (heroEl) {
      heroEl.textContent = formattedUsd;
      if (priceChanged) flashEl(heroEl, isUp);
    }
    const heroChg = document.querySelector(`[data-hero-chg="${code}"]`);
    if (heroChg && Number.isFinite(chg)) {
      heroChg.textContent = (chg >= 0 ? "▲ +" : "▼ ") + chg.toFixed(2) + "% (24h)";
      heroChg.style.color = chg >= 0 ? "var(--positive)" : "var(--negative)";
    }
    document.querySelectorAll(`[data-live-usd="${code}"]`).forEach((el) => {
      el.textContent = useBdt ? formattedBdt : formattedUsd;
      if (priceChanged) flashEl(el, isUp);
    });
    document.querySelectorAll(`[data-live-bdt="${code}"]`).forEach((el) => { el.textContent = formattedBdt; });
    document.querySelectorAll(`[data-live-chg="${code}"]`).forEach((el) => {
      if (!Number.isFinite(chg)) return;
      el.textContent = (chg >= 0 ? "+" : "") + chg.toFixed(2) + "%";
      el.className = "change-pill " + (chg >= 0 ? "up" : "dn");
    });
    document.querySelectorAll(`[data-live-vol="${code}"]`).forEach((el) => {
      if (Number.isFinite(vol)) el.textContent = fmtCompact(vol);
    });

    if (state.chartMode === "crypto" && state.chartAsset === code) {
      const big = document.getElementById("chart-price-big");
      if (big) { big.textContent = formattedUsd; if (priceChanged) flashEl(big, isUp); }
      const chgEl = document.getElementById("chart-change-pill");
      if (chgEl && Number.isFinite(chg)) {
        chgEl.textContent = (chg >= 0 ? "▲ +" : "▼ ") + chg.toFixed(2) + "%";
        chgEl.className = "change-pill " + (chg >= 0 ? "up" : "dn");
      }
      if (Number.isFinite(high)) { const hEl = document.getElementById("chart-metric-high"); if (hEl) hEl.textContent = "$" + fmt(high, dec); }
      if (Number.isFinite(low)) { const lEl = document.getElementById("chart-metric-low"); if (lEl) lEl.textContent = "$" + fmt(low, dec); }
      if (Number.isFinite(vol)) { const vEl = document.getElementById("chart-metric-vol"); if (vEl) vEl.textContent = fmtCompact(vol); }
      const bdtEl = document.getElementById("chart-metric-bdt");
      if (bdtEl) bdtEl.textContent = formattedBdt;
      if (state.chartInstance && state.chartSeries.length > 0) {
        state.chartInstance.data.datasets[0].data[state.chartInstance.data.datasets[0].data.length - 1] = price;
        state.chartInstance.update("none");
      }
    }
    checkAlerts();
  }

  function startLiveCryptoFeeds() {
    const streams = Object.keys(BINANCE_SYMBOLS).map((s) => s.toLowerCase() + "@ticker").join("/");
    if (!streams) return;
    const statusText = document.getElementById("live-status-text");

    fetch("https://api.coingecko.com/api/v3/coins/markets?vs_currency=usd&ids=" +
      (DATA.cryptos || []).map((c) => c.cg_id).filter(Boolean).join(",") +
      "&price_change_percentage=24h")
      .then((r) => (r.ok ? r.json() : null))
      .then((list) => {
        if (!Array.isArray(list)) return;
        list.forEach((item) => {
          const match = (DATA.cryptos || []).find((c) => c.cg_id === item.id);
          if (!match) return;
          updateCryptoDomPrice(match.code, Number(item.current_price), Number(item.price_change_percentage_24h), Number(item.high_24h), Number(item.low_24h), Number(item.total_volume));
        });
        recalcConverter();
      })
      .catch(() => {});

    try {
      const ws = new WebSocket("wss://stream.binance.com:9443/stream?streams=" + streams);
      state.ws = ws;
      ws.onopen = () => { if (statusText) statusText.textContent = "LIVE STREAM"; };
      ws.onmessage = (evt) => {
        try {
          const d = JSON.parse(evt.data)?.data;
          if (!d || !d.s) return;
          const code = BINANCE_SYMBOLS[d.s.toUpperCase()];
          if (!code) return;
          updateCryptoDomPrice(code, parseFloat(d.c), parseFloat(d.P), parseFloat(d.h), parseFloat(d.l), parseFloat(d.q));
        } catch (e) {}
      };
      ws.onerror = () => { if (statusText) statusText.textContent = "LIVE SYNC"; };
      ws.onclose = () => { if (statusText) statusText.textContent = "SYNCED"; };
    } catch (e) {
      if (statusText) statusText.textContent = "LIVE SYNC";
    }
  }

  function getChartColors(isPositive) {
    const isLight = state.theme === "light";
    return {
      line: isPositive ? (isLight ? "#0f766e" : "#14b8a6") : (isLight ? "#dc2626" : "#ef4444"),
      fillTop: isPositive
        ? (isLight ? "rgba(15, 118, 110, 0.14)" : "rgba(20, 184, 166, 0.18)")
        : (isLight ? "rgba(220, 38, 38, 0.12)" : "rgba(239, 68, 68, 0.16)"),
      fillBottom: "rgba(0, 0, 0, 0.0)",
      grid: isLight ? "#e5e7eb" : "#2c313a",
      tick: isLight ? "#5f6368" : "#9aa0a6",
      tooltipBg: isLight ? "#1a1d21" : "#242830"
    };
  }

  function updateChartThemeColors() {
    if (!state.chartInstance) return;
    const d = state.chartSeries;
    const c = getChartColors(d.length < 2 || d[d.length - 1] >= d[0]);
    const ctx = state.chartInstance.ctx;
    const grad = ctx.createLinearGradient(0, 0, 0, ctx.canvas.clientHeight || 300);
    grad.addColorStop(0, c.fillTop);
    grad.addColorStop(1, c.fillBottom);
    state.chartInstance.data.datasets[0].borderColor = c.line;
    state.chartInstance.data.datasets[0].backgroundColor = grad;
    state.chartInstance.options.scales.x.ticks.color = c.tick;
    state.chartInstance.options.scales.y.ticks.color = c.tick;
    state.chartInstance.options.scales.y.grid.color = c.grid;
    state.chartInstance.options.plugins.tooltip.backgroundColor = c.tooltipBg;
    state.chartInstance.update();
  }

  function renderChartData(labels, values, prefix, decimals) {
    const canvas = document.getElementById("main-live-chart");
    if (!canvas || typeof Chart === "undefined") return;
    state.chartSeries = values.slice();
    const first = values[0] || 0, last = values[values.length - 1] || 0;
    const pct = first > 0 ? ((last - first) / first) * 100 : 0;
    const colors = getChartColors(last >= first);
    const chgEl = document.getElementById("chart-change-pill");
    if (chgEl) {
      chgEl.textContent = (pct >= 0 ? "▲ +" : "▼ ") + pct.toFixed(2) + "% (" + state.chartRange + ")";
      chgEl.className = "change-pill " + (pct >= 0 ? "up" : "dn");
    }
    const hEl = document.getElementById("chart-metric-high"), lEl = document.getElementById("chart-metric-low");
    if (hEl) hEl.textContent = prefix + fmt(Math.max(...values), decimals);
    if (lEl) lEl.textContent = prefix + fmt(Math.min(...values), decimals);

    const ctx = canvas.getContext("2d");
    const grad = ctx.createLinearGradient(0, 0, 0, canvas.clientHeight || 300);
    grad.addColorStop(0, colors.fillTop);
    grad.addColorStop(1, colors.fillBottom);

    if (state.chartInstance) {
      state.chartInstance.data.labels = labels;
      state.chartInstance.data.datasets[0].data = values;
      state.chartInstance.data.datasets[0].borderColor = colors.line;
      state.chartInstance.data.datasets[0].backgroundColor = grad;
      state.chartInstance.data.datasets[0].pointHoverBackgroundColor = colors.line;
      state.chartInstance.options.plugins.tooltip.callbacks.label = (item) => ` ${prefix}${fmt(item.parsed.y, decimals)}`;
      state.chartInstance.options.scales.y.ticks.callback = (v) => prefix + fmt(v, decimals > 2 ? 2 : decimals);
      state.chartInstance.update();
      return;
    }

    state.chartInstance = new Chart(ctx, {
      type: "line",
      data: {
        labels,
        datasets: [{
          label: state.chartAsset,
          data: values,
          borderColor: colors.line,
          backgroundColor: grad,
          borderWidth: 2,
          fill: true,
          tension: 0.25,
          pointRadius: 0,
          pointHoverRadius: 5,
          pointHoverBackgroundColor: colors.line,
          pointHoverBorderColor: "#fff",
          pointHoverBorderWidth: 2
        }]
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        interaction: { mode: "index", intersect: false },
        animation: { duration: 400, easing: "easeOutQuart" },
        plugins: {
          legend: { display: false },
          tooltip: {
            backgroundColor: colors.tooltipBg,
            titleColor: "#e2e8f0",
            bodyColor: "#ffffff",
            borderColor: colors.grid,
            borderWidth: 1,
            padding: 10,
            displayColors: false,
            titleFont: { family: "Plus Jakarta Sans, sans-serif", size: 12, weight: "600" },
            bodyFont: { family: "JetBrains Mono, monospace", size: 13, weight: "700" },
            callbacks: { label: (item) => ` ${prefix}${fmt(item.parsed.y, decimals)}` }
          }
        },
        scales: {
          x: { grid: { display: false }, border: { display: false }, ticks: { color: colors.tick, maxTicksLimit: 7, font: { size: 11 } } },
          y: { position: "right", grid: { color: colors.grid }, border: { display: false }, ticks: { color: colors.tick, maxTicksLimit: 6, font: { family: "JetBrains Mono, monospace", size: 11 }, callback: (v) => prefix + fmt(v, decimals > 2 ? 2 : decimals) } }
        }
      }
    });
  }

  async function loadChartSeries() {
    const loading = document.getElementById("chart-loading");
    if (loading) loading.classList.add("show");
    const titleEl = document.getElementById("chart-asset-title");
    const bigEl = document.getElementById("chart-price-big");
    const volEl = document.getElementById("chart-metric-vol");
    const bdtEl = document.getElementById("chart-metric-bdt");
    const usdBdt = Number(state.ratesToBdt.USD) || 1;
    const mapRange = { "1H": ["1m", 60], "24H": ["30m", 48], "7D": ["4h", 42], "30D": ["1d", 30], "90D": ["1d", 90] };

    try {
      if (state.chartMode === "crypto") {
        const meta = CRYPTO_META[state.chartAsset] || { name: state.chartAsset, symbol: "●", binance: "BTCUSDT", color: "#0f766e" };
        const price = state.cryptoUsd[state.chartAsset] || 0;
        const dec = price < 1 ? 4 : 2;
        if (titleEl) titleEl.innerHTML = `<span class="coin-badge" style="background:${meta.color}">${meta.symbol}</span> ${meta.name} (${state.chartAsset}/USD)`;
        if (bigEl) bigEl.textContent = "$" + fmt(price, dec);
        if (bdtEl) bdtEl.textContent = "৳" + fmt(price * usdBdt, price < 1 ? 2 : 0);
        if (volEl) volEl.textContent = fmtCompact(state.cryptoVol24h[state.chartAsset]);
        const [interval, limit] = mapRange[state.chartRange] || ["30m", 48];
        const resp = await fetch(`https://api.binance.com/api/v3/klines?symbol=${meta.binance || "BTCUSDT"}&interval=${interval}&limit=${limit}`);
        if (resp.ok) {
          const klines = await resp.json();
          const labels = klines.map((k) => {
            const d = new Date(k[0]);
            return (state.chartRange === "1H" || state.chartRange === "24H")
              ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
              : d.toLocaleDateString([], { month: "short", day: "numeric" });
          });
          renderChartData(labels, klines.map((k) => parseFloat(k[4])), "$", dec);
          return;
        }
        const fb = seededWave(state.chartAsset + state.chartRange, price || 100, 0.025);
        renderChartData(fb.map((_, i) => `T-${fb.length - i}`), fb, "$", dec);
      } else if (state.chartMode === "gold") {
        const gPrice = state.goldUsdOz || 3500;
        if (titleEl) titleEl.innerHTML = `<span>🥇</span> Gold Spot Reference (XAU/USD)`;
        if (bigEl) bigEl.textContent = "$" + fmt(gPrice, 2);
        if (bdtEl) bdtEl.textContent = "৳" + fmt(gPrice * usdBdt, 0);
        if (volEl) volEl.textContent = "1 troy oz";
        const [interval, limit] = mapRange[state.chartRange] || ["1d", 30];
        const resp = await fetch(`https://api.binance.com/api/v3/klines?symbol=PAXGUSDT&interval=${interval}&limit=${limit}`);
        if (resp.ok) {
          const klines = await resp.json();
          const labels = klines.map((k) => {
            const d = new Date(k[0]);
            return (state.chartRange === "1H" || state.chartRange === "24H")
              ? d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })
              : d.toLocaleDateString([], { month: "short", day: "numeric" });
          });
          const values = klines.map((k) => parseFloat(k[4]));
          if (bigEl) bigEl.textContent = "$" + fmt(values[values.length - 1], 2);
          if (bdtEl) bdtEl.textContent = "৳" + fmt(values[values.length - 1] * usdBdt, 0);
          renderChartData(labels, values, "$", 2);
          return;
        }
        const fb = seededWave("XAU" + state.chartRange, gPrice, 0.012);
        renderChartData(fb.map((_, i) => `D${i + 1}`), fb, "$", 2);
      } else {
        const code = state.chartAsset;
        const meta = FIAT_META[code] || { name: code, flag: "💱" };
        const rate = Number(state.ratesToBdt[code]) || 1;
        if (titleEl) titleEl.innerHTML = `<span>${meta.flag}</span> ${meta.name} (${code}/BDT)`;
        if (bigEl) bigEl.textContent = "৳" + fmt(rate, 4);
        if (bdtEl) bdtEl.textContent = "1 BDT = " + (1 / rate).toFixed(4) + " " + code;
        if (volEl) volEl.textContent = "Mid-Market";
        const hist = (DATA.history || []).filter((h) => h.rates_to_bdt && h.rates_to_bdt[code]).slice().reverse();
        if (hist.length >= 5) {
          renderChartData(hist.map((h) => h.date.slice(5)), hist.map((h) => Number(h.rates_to_bdt[code])), "৳", 4);
          return;
        }
        const days = state.chartRange === "90D" ? 30 : state.chartRange === "30D" ? 20 : 12;
        const labels = [], now = new Date();
        for (let i = days - 1; i >= 0; i--) labels.push(new Date(now.getTime() - i * 86400000).toLocaleDateString([], { month: "short", day: "numeric" }));
        const values = seededWave(code + state.chartRange, rate, 0.0045).slice(-days);
        while (values.length < days) values.unshift(rate * 0.998);
        values[values.length - 1] = rate;
        renderChartData(labels, values, "৳", 4);
      }
    } catch (e) {
      const fb = seededWave(state.chartAsset, 100, 0.02);
      renderChartData(fb.map((_, i) => `${i + 1}`), fb, state.chartMode === "fiat" ? "৳" : "$", 2);
    } finally {
      if (loading) loading.classList.remove("show");
    }
  }

  function renderChartAssetPills() {
    const wrap = document.getElementById("chart-asset-pills");
    if (!wrap) return;
    if (state.chartMode === "crypto") {
      wrap.innerHTML = (DATA.cryptos || []).filter((c) => c.binance).map((c) =>
        `<button type="button" class="asset-pill ${state.chartAsset === c.code ? "active" : ""}" data-asset="${c.code}"><span style="color:${c.color}">${c.symbol}</span> ${c.code}</button>`
      ).join("");
    } else if (state.chartMode === "fiat") {
      wrap.innerHTML = (DATA.currencies || []).map((c) =>
        `<button type="button" class="asset-pill ${state.chartAsset === c.code ? "active" : ""}" data-asset="${c.code}">${c.flag} ${c.code}/BDT</button>`
      ).join("");
    } else {
      wrap.innerHTML = `<button type="button" class="asset-pill active" data-asset="XAU">🥇 XAU/USD (Gold Spot)</button>`;
    }
  }

  function selectChart(mode, asset) {
    state.chartMode = mode;
    state.chartAsset = asset || (mode === "crypto" ? "BTC" : mode === "fiat" ? "USD" : "XAU");
    document.querySelectorAll("[data-chart-mode]").forEach((b) => b.classList.toggle("active", b.getAttribute("data-chart-mode") === mode));
    renderChartAssetPills();
    loadChartSeries();
  }

  function initChartStudio() {
    if (!document.getElementById("main-live-chart")) return;
    renderChartAssetPills();
    document.querySelectorAll("[data-chart-mode]").forEach((btn) => btn.addEventListener("click", () => selectChart(btn.getAttribute("data-chart-mode"))));
    document.querySelectorAll("[data-chart-range]").forEach((btn) => btn.addEventListener("click", () => {
      state.chartRange = btn.getAttribute("data-chart-range");
      document.querySelectorAll("[data-chart-range]").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      loadChartSeries();
    }));
    const pills = document.getElementById("chart-asset-pills");
    if (pills) pills.addEventListener("click", (e) => {
      const b = e.target.closest(".asset-pill");
      if (!b) return;
      state.chartAsset = b.getAttribute("data-asset");
      renderChartAssetPills();
      loadChartSeries();
    });
    loadChartSeries();
  }

  function recalcConverter() {
    const amountEl = document.getElementById("conv-amount"), fromEl = document.getElementById("conv-from"), toEl = document.getElementById("conv-to");
    const valEl = document.getElementById("conv-result-value"), metaEl = document.getElementById("conv-meta");
    if (!amountEl || !fromEl || !toEl || !valEl) return;
    const amount = parseFloat(amountEl.value) || 0, from = fromEl.value, to = toEl.value;
    const unitRate = getUnitValueInBdt(from) / getUnitValueInBdt(to);
    const converted = amount * unitRate;
    const dec = converted >= 1 ? 2 : converted >= 0.001 ? 6 : 8;
    const rDec = unitRate >= 1 ? 4 : unitRate >= 0.001 ? 6 : 8;
    const pretty = (code) => code === "XAU_OZ" ? "oz Gold" : code === "XAU_G" ? "g Gold" : code;
    valEl.textContent = `${fmt(amount, amount % 1 === 0 ? 0 : 2)} ${pretty(from)} = ${fmt(converted, dec)} ${pretty(to)}`;
    if (metaEl) metaEl.textContent = `Live rate: 1 ${pretty(from)} = ${fmt(unitRate, rDec)} ${pretty(to)}`;
  }

  function initConverter() {
    const amountEl = document.getElementById("conv-amount"), fromEl = document.getElementById("conv-from"), toEl = document.getElementById("conv-to"), swapBtn = document.getElementById("conv-swap");
    if (!amountEl || !fromEl || !toEl) return;
    const params = new URLSearchParams(window.location.search);
    if (params.get("amt")) amountEl.value = params.get("amt");
    if (params.get("from") && fromEl.querySelector(`option[value="${params.get("from").toUpperCase()}"]`)) fromEl.value = params.get("from").toUpperCase();
    if (params.get("to") && toEl.querySelector(`option[value="${params.get("to").toUpperCase()}"]`)) toEl.value = params.get("to").toUpperCase();
    amountEl.addEventListener("input", recalcConverter);
    fromEl.addEventListener("change", recalcConverter);
    toEl.addEventListener("change", recalcConverter);
    if (swapBtn) swapBtn.addEventListener("click", () => {
      swapBtn.classList.remove("spin"); void swapBtn.offsetWidth; swapBtn.classList.add("spin");
      const tmp = fromEl.value; fromEl.value = toEl.value; toEl.value = tmp; recalcConverter();
    });
    document.querySelectorAll("[data-preset]").forEach((btn) => btn.addEventListener("click", () => { amountEl.value = btn.getAttribute("data-preset"); recalcConverter(); }));
    const getUrl = () => `${window.location.origin}${window.location.pathname}?from=${fromEl.value}&to=${toEl.value}&amt=${amountEl.value}`;
    const getTxt = () => document.getElementById("conv-result-value")?.textContent || "Live Rates";
    document.getElementById("btn-copy-rate")?.addEventListener("click", () => navigator.clipboard?.writeText(`${getTxt()} — Live on ${getUrl()}`).then(() => showToast("Rate & link copied!")).catch(() => showToast(getTxt())));
    document.getElementById("btn-share-wa")?.addEventListener("click", () => window.open(`https://wa.me/?text=${encodeURIComponent(getTxt() + " | Live chart: " + getUrl())}`, "_blank", "noopener"));
    document.getElementById("btn-share-tg")?.addEventListener("click", () => window.open(`https://t.me/share/url?url=${encodeURIComponent(getUrl())}&text=${encodeURIComponent(getTxt())}`, "_blank", "noopener"));
    document.getElementById("btn-share-x")?.addEventListener("click", () => window.open(`https://twitter.com/intent/tweet?text=${encodeURIComponent(getTxt() + " — Live FX & Crypto Chart:")}&url=${encodeURIComponent(getUrl())}`, "_blank", "noopener"));
    recalcConverter();
  }

  function initSparklines() {
    document.querySelectorAll("[data-sparkline]").forEach((el) => {
      el.innerHTML = renderSparklineSvg(seededWave(el.getAttribute("data-sparkline"), parseFloat(el.getAttribute("data-spark-base")) || 100, 0.014), el.getAttribute("data-spark-color") || "#0f766e");
    });
  }

  function initCryptoCurrencyToggle() {
    const btns = document.querySelectorAll("[data-crypto-cur]");
    btns.forEach((b) => b.addEventListener("click", () => {
      state.cryptoDisplayCur = b.getAttribute("data-crypto-cur");
      btns.forEach((x) => x.classList.toggle("active", x === b));
      (DATA.cryptos || []).forEach((c) => { if (state.cryptoUsd[c.code]) updateCryptoDomPrice(c.code, state.cryptoUsd[c.code], state.cryptoChange24h[c.code]); });
    }));
  }

  function initSearchFilters() {
    document.querySelectorAll("[data-filter-target]").forEach((input) => {
      input.addEventListener("input", () => {
        const q = input.value.trim().toLowerCase();
        document.getElementById(input.getAttribute("data-filter-target"))?.querySelectorAll("[data-search-text]").forEach((row) => {
          row.style.display = !q || (row.getAttribute("data-search-text") || "").toLowerCase().includes(q) ? "" : "none";
        });
      });
    });
  }

  function initFavorites() {
    document.querySelectorAll(".fav-star[data-fav]").forEach((btn) => {
      const key = btn.getAttribute("data-fav");
      if (state.favs.has(key)) { btn.classList.add("active"); btn.textContent = "★"; }
      btn.addEventListener("click", (e) => {
        e.preventDefault(); e.stopPropagation();
        if (state.favs.has(key)) { state.favs.delete(key); btn.classList.remove("active"); btn.textContent = "☆"; showToast(`Removed ${key} from watchlist`); }
        else { state.favs.add(key); btn.classList.add("active"); btn.textContent = "★"; showToast(`Pinned ${key} to watchlist`); }
        localStorage.setItem("brh_favs", JSON.stringify([...state.favs]));
      });
    });
  }

  function saveAlerts() { localStorage.setItem("brh_alerts", JSON.stringify(state.alerts)); }
  function renderAlerts() {
    const list = document.getElementById("alert-list");
    if (!list) return;
    if (!state.alerts.length) { list.innerHTML = `<li class="alert-item" style="color:var(--muted);justify-content:center;">No active alerts yet.</li>`; return; }
    list.innerHTML = state.alerts.map((a, i) => `<li class="alert-item ${a.triggered ? "triggered" : ""}"><span><strong>${a.asset}</strong> ${a.op === "gte" ? "≥" : "≤"} ${fmt(a.target, a.target < 1 ? 4 : 2)} ${a.triggered ? "✅" : ""}</span><button type="button" class="alert-del" data-del-alert="${i}" aria-label="Delete alert">×</button></li>`).join("");
  }
  function checkAlerts() {
    let changed = false;
    state.alerts.forEach((a) => {
      if (a.triggered) return;
      const cur = state.cryptoUsd[a.asset] || state.ratesToBdt[a.asset];
      if (!cur) return;
      if (a.op === "gte" ? cur >= a.target : cur <= a.target) {
        a.triggered = true; changed = true;
        showToast(`🔔 Alert hit! ${a.asset} reached ${fmt(cur, cur < 1 ? 4 : 2)}`);
        if ("Notification" in window && Notification.permission === "granted") new Notification("BDT Rate Hub Price Alert", { body: `${a.asset} is now ${fmt(cur, cur < 1 ? 4 : 2)}!` });
      }
    });
    if (changed) { saveAlerts(); renderAlerts(); }
  }
  function initAlerts() {
    const form = document.getElementById("alert-form"), list = document.getElementById("alert-list");
    if (!form || !list) return;
    renderAlerts();
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const asset = document.getElementById("alert-asset").value, op = document.getElementById("alert-op").value, target = parseFloat(document.getElementById("alert-target").value);
      if (!Number.isFinite(target) || target <= 0) { showToast("Enter a valid target price"); return; }
      if ("Notification" in window && Notification.permission === "default") Notification.requestPermission().catch(() => {});
      state.alerts.push({ asset, op, target, triggered: false });
      saveAlerts(); renderAlerts(); checkAlerts();
      document.getElementById("alert-target").value = "";
      showToast(`Alert saved for ${asset}`);
    });
    list.addEventListener("click", (e) => {
      const btn = e.target.closest("[data-del-alert]");
      if (!btn) return;
      state.alerts.splice(parseInt(btn.getAttribute("data-del-alert"), 10), 1);
      saveAlerts(); renderAlerts();
    });
  }

  function initFearGreed() {
    const scoreEl = document.getElementById("fg-score"), labelEl = document.getElementById("fg-label"), ptrEl = document.getElementById("fg-pointer");
    if (!scoreEl || !labelEl || !ptrEl) return;
    fetch("https://api.alternative.me/fng/?limit=1").then((r) => (r.ok ? r.json() : null)).then((d) => {
      const item = d?.data?.[0]; if (!item) return;
      const val = Math.max(0, Math.min(100, parseInt(item.value, 10) || 50));
      scoreEl.textContent = val; labelEl.textContent = item.value_classification || "Neutral"; ptrEl.style.left = val + "%";
      scoreEl.style.color = val >= 60 ? "var(--positive)" : val <= 40 ? "var(--negative)" : "var(--gold)";
    }).catch(() => { scoreEl.textContent = "54"; labelEl.textContent = "Neutral"; ptrEl.style.left = "54%"; });
  }

  function initRemittanceCalc() {
    const amtEl = document.getElementById("remit-amt"), curEl = document.getElementById("remit-cur"), feeEl = document.getElementById("remit-fee"), incEl = document.getElementById("remit-incentive"), outEl = document.getElementById("remit-output");
    if (!amtEl || !curEl || !outEl) return;
    const calc = () => {
      const amt = parseFloat(amtEl.value) || 0, feePct = parseFloat(feeEl?.value || 0) || 0, incOn = incEl ? incEl.checked : true;
      const gross = amt * (Number(state.ratesToBdt[curEl.value]) || 1), feeBdt = gross * (feePct / 100), afterFee = gross - feeBdt, bonus = incOn ? afterFee * 0.025 : 0;
      outEl.innerHTML = `<div class="kpi-pair"><div class="kpi-box"><div class="kpi-label">Mid-Market Value</div><div class="kpi-val">৳${fmt(gross, 2)}</div></div><div class="kpi-box"><div class="kpi-label">Est. Fee (${feePct.toFixed(1)}%)</div><div class="kpi-val" style="color:var(--negative);">-৳${fmt(feeBdt, 2)}</div></div><div class="kpi-box"><div class="kpi-label">2.5% Govt. Incentive</div><div class="kpi-val">+৳${fmt(bonus, 2)}</div></div><div class="kpi-box"><div class="kpi-label">Net BDT Payout</div><div class="kpi-val">৳${fmt(afterFee + bonus, 2)}</div></div></div>`;
    };
    amtEl.addEventListener("input", calc); curEl.addEventListener("change", calc);
    feeEl?.addEventListener("input", calc); incEl?.addEventListener("change", calc);
    calc();
  }

  document.addEventListener("DOMContentLoaded", () => {
    initTheme(); initTicker(); initSparklines(); initConverter(); initChartStudio();
    initCryptoCurrencyToggle(); initSearchFilters(); initFavorites(); initAlerts();
    initFearGreed(); initRemittanceCalc(); startLiveCryptoFeeds();
  });
})();
