/**
 * Central Ad Configuration for BDT Rate Hub
 * Supports Google AdSense and Monetag.
 *
 * Instructions:
 * 1. Set `enabled: true` once your ad network approves your domain.
 * 2. Choose `provider: "adsense"` or `"monetag"` (or `"both"`).
 * 3. Paste your Publisher ID / Zone IDs below.
 * 4. Every page automatically loads this file and fills the ad slots.
 */
window.ADS_CONFIG = {
  enabled: false,
  provider: "adsense", // "adsense" | "monetag" | "both"

  adsense: {
    client: "ca-pub-XXXXXXXXXXXXXXXX", // Replace with your AdSense Publisher ID
    slots: {
      top: "1111111111",        // <!-- AD_SLOT_TOP -->
      in_content: "2222222222", // <!-- AD_SLOT_IN_CONTENT -->
      sidebar: "3333333333"     // <!-- AD_SLOT_SIDEBAR -->
    }
  },

  monetag: {
    // Optional: Paste your Monetag script URL or zone tag snippet
    // Example: "https://alwingulla.com/88/tag.min.js"
    scriptUrl: "",
    zoneId: ""
  }
};

(function initAds() {
  const cfg = window.ADS_CONFIG;
  if (!cfg || !cfg.enabled) return;

  const useAdsense = cfg.provider === "adsense" || cfg.provider === "both";
  const useMonetag = cfg.provider === "monetag" || cfg.provider === "both";

  if (useAdsense && cfg.adsense.client && !cfg.adsense.client.includes("XXXX")) {
    const s = document.createElement("script");
    s.async = true;
    s.crossOrigin = "anonymous";
    s.src = "https://pagead2.googlesyndication.com/pagead/js/adsbygoogle.js?client=" +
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

  if (useMonetag && cfg.monetag.scriptUrl) {
    const ms = document.createElement("script");
    ms.async = true;
    ms.dataset.cfasync = "false";
    ms.src = cfg.monetag.scriptUrl;
    if (cfg.monetag.zoneId) {
      ms.setAttribute("data-zone", cfg.monetag.zoneId);
    }
    document.head.appendChild(ms);
  }
})();
