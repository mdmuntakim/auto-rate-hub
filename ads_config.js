/**
 * Central Ad Configuration for BDT Rate Hub
 * Supports Monetag (active) and Google AdSense (optional).
 *
 * Instructions:
 * 1. The Monetag MultiTag script is embedded directly in <head> of every HTML page
 *    so Monetag's static installation checker detects it immediately.
 * 2. Every page also loads this file to register sw.js and hide empty AdSense placeholders.
 */
window.ADS_CONFIG = {
  enabled: true,
  provider: "monetag", // "adsense" | "monetag" | "both"

  adsense: {
    client: "ca-pub-XXXXXXXXXXXXXXXX",
    slots: {
      top: "1111111111",
      in_content: "2222222222",
      sidebar: "3333333333"
    }
  },

  monetag: {
    // Verified Service Worker zone (sw.js)
    zoneId: "12604709",
    serviceWorkerPath: "/auto-rate-hub/sw.js",
    // Active Monetag MultiTag / Zone tag (also embedded directly in <head>)
    scriptUrl: "https://quge5.com/88/tag.min.js",
    tagZoneId: "329654"
  }
};

(function initAds() {
  const cfg = window.ADS_CONFIG;
  if (!cfg || !cfg.enabled) return;

  const useAdsense = cfg.provider === "adsense" || cfg.provider === "both";
  const useMonetag = cfg.provider === "monetag" || cfg.provider === "both";
  const adsenseReady =
    useAdsense && cfg.adsense.client && !cfg.adsense.client.includes("XXXX");

  // Hide empty placeholder boxes so real visitors see a clean site
  if (!adsenseReady) {
    document.querySelectorAll(".ad-slot[data-ad-position]").forEach(function (el) {
      el.style.display = "none";
    });
  }

  if (adsenseReady) {
    const s = document.createElement("script");
    s.async = true;
    s.crossOrigin = "anonymous";
    s.src =
      "https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=" +
      encodeURIComponent(cfg.adsense.client);
    document.head.appendChild(s);

    document.querySelectorAll(".ad-slot[data-ad-position]").forEach(function (container) {
      const pos = container.getAttribute("data-ad-position");
      const slotId = cfg.adsense.slots[pos];
      if (!slotId) return;

      container.innerHTML = "";
      const ins = document.createElement("ins");
      ins.className = "adsbygoogle";
      ins.style.display = "block";
      ins.setAttribute("data-ad-client", cfg.adsense.client);
      ins.setAttribute("data-ad-slot", slotId);
      ins.setAttribute("data-ad-format", "auto");
      ins.setAttribute("data-full-width-responsive", "true");
      container.appendChild(ins);

      try {
        (window.adsbygoogle = window.adsbygoogle || []).push({});
      } catch (e) {
        // AdSense script still loading
      }
    });
  }

  if (useMonetag) {
    // Register verified Monetag Service Worker (zoneId 12604709)
    if (cfg.monetag.serviceWorkerPath && "serviceWorker" in navigator) {
      navigator.serviceWorker
        .register(cfg.monetag.serviceWorkerPath, { scope: "/auto-rate-hub/" })
        .catch(function () {
          // Ignore registration errors on unsupported browsers
        });
    }

    // Avoid duplicate script injection if already embedded in <head>
    if (
      cfg.monetag.scriptUrl &&
      !document.querySelector('script[src="' + cfg.monetag.scriptUrl + '"]')
    ) {
      const ms = document.createElement("script");
      ms.async = true;
      ms.dataset.cfasync = "false";
      ms.src = cfg.monetag.scriptUrl;
      if (cfg.monetag.tagZoneId || cfg.monetag.zoneId) {
        ms.setAttribute("data-zone", cfg.monetag.tagZoneId || cfg.monetag.zoneId);
      }
      document.head.appendChild(ms);
    }
  }
})();
