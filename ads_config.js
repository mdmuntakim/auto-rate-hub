/**
 * Central Ad Configuration for BDT Rate Hub
 * Supports Monetag (active) and Google AdSense (optional).
 *
 * Instructions:
 * 1. To add a Monetag MultiTag / Vignette / In-Page Push script, paste its
 *    exact URL into `monetag.scriptUrl` (and its numeric zone ID into `monetag.tagZoneId`).
 * 2. Every page automatically loads this file and registers the verified sw.js worker.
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
    zoneId: "12604447",
    serviceWorkerPath: "/auto-rate-hub/sw.js",
    // Optional: Paste your MultiTag / In-Page Push / Vignette script URL from Monetag
    scriptUrl: "",
    tagZoneId: ""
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
    // Register verified Monetag Service Worker (zoneId 12604447)
    if (cfg.monetag.serviceWorkerPath && "serviceWorker" in navigator) {
      navigator.serviceWorker
        .register(cfg.monetag.serviceWorkerPath, { scope: "/auto-rate-hub/" })
        .catch(function () {
          // Ignore registration errors on unsupported browsers
        });
    }

    // Load additional Monetag tag script (MultiTag / Vignette / In-Page Push) once added
    if (cfg.monetag.scriptUrl) {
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
