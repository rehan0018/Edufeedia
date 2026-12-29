/**
 * EduFeedia Safe Shield — Background Service Worker (v1.1)
 * - Uses parent-issued device pairing token (Authorization: Bearer <token>)
 * - Sends host/domain only (never full browsing URLs) to the API
 * - Applies local SafeSearch query rewrites for search engines without uploading queries
 * - Fails closed against cached blocked domains when the API is unreachable
 */

const DEFAULT_CONFIG = {
  apiBaseUrl: "",
  appBaseUrl: "",
  deviceToken: "",
  childLabel: "Unpaired Device",
  guardActive: true,
  cachedBlockedDomains: [
    "pornhub.com", "xvideos.com", "onlyfans.com", "chaturbate.com",
    "bet365.com", "stake.com", "1xbet.com", "dream11.com",
    "thepiratebay.org", "omegle.com", "4chan.org", "tinder.com"
  ]
};

let config = { ...DEFAULT_CONFIG };

chrome.storage.local.get(["edufeedia_shield_config"], (res) => {
  if (res.edufeedia_shield_config) {
    config = { ...DEFAULT_CONFIG, ...res.edufeedia_shield_config };
  }
});

function hostMatches(hostname, domain) {
  const h = (hostname || "").toLowerCase().replace(/\.$/, "");
  const d = (domain || "").toLowerCase().replace(/\.$/, "");
  return h === d || h.endsWith("." + d);
}

function getSafeSearchRedirect(rawUrl) {
  try {
    const parsed = new URL(rawUrl);
    const host = parsed.hostname.toLowerCase();
    if ((host === "google.com" || host.endsWith(".google.com") || host === "google.co.in" || host.endsWith(".google.co.in")) && parsed.pathname.includes("/search")) {
      if (parsed.searchParams.get("safe") !== "active") {
        parsed.searchParams.set("safe", "active");
        return parsed.toString();
      }
    } else if (hostMatches(host, "bing.com") && parsed.pathname.includes("/search")) {
      if (parsed.searchParams.get("adlt") !== "strict") {
        parsed.searchParams.set("adlt", "strict");
        return parsed.toString();
      }
    } else if (hostMatches(host, "duckduckgo.com") && parsed.search) {
      if (parsed.searchParams.get("kp") !== "1") {
        parsed.searchParams.set("kp", "1");
        return parsed.toString();
      }
    }
  } catch {
    return null;
  }
  return null;
}

function redirectToBlocked(tabId, category, reason) {
  const base = (config.appBaseUrl || "about:blank").replace(/\/$/, "");
  if (base === "about:blank") {
    chrome.tabs.update(tabId, { url: "about:blank" });
    return;
  }
  const blockUrl = `${base}/?blocked=true&category=${encodeURIComponent(category || "POLICY_BLOCK")}&reason=${encodeURIComponent(reason || "Blocked by EduFeedia Safe Shield")}`;
  chrome.tabs.update(tabId, { url: blockUrl });
}

chrome.webNavigation.onBeforeNavigate.addListener(async (details) => {
  if (details.frameId !== 0 || !config.guardActive) return;

  let parsed;
  try {
    parsed = new URL(details.url);
  } catch {
    return;
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") return;

  const hostname = parsed.hostname.toLowerCase();
  if (config.appBaseUrl) {
    try {
      if (hostname === new URL(config.appBaseUrl).hostname.toLowerCase()) return;
    } catch {
      // ignore invalid appBaseUrl
    }
  }

  // Enforce SafeSearch locally before making any network call (keeps search query private)
  const safeRedirect = getSafeSearchRedirect(details.url);
  if (safeRedirect) {
    chrome.tabs.update(details.tabId, { url: safeRedirect });
    return;
  }

  // Immediate local fail-closed check against cached blocklist
  if ((config.cachedBlockedDomains || []).some((d) => hostMatches(hostname, d))) {
    redirectToBlocked(details.tabId, "CACHED_POLICY_BLOCK", "Site is blocked by cached EduFeedia safety policy.");
    return;
  }

  if (!config.apiBaseUrl || !config.deviceToken) return;

  try {
    const endpoint = `${config.apiBaseUrl.replace(/\/$/, "")}/api/v1/device-protection/verify-url`;
    const res = await fetch(endpoint, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "Authorization": `Bearer ${config.deviceToken}`
      },
      // Privacy invariant: transmit hostname only, never full URLs or paths
      body: JSON.stringify({
        url: `https://${hostname}`,
        client_type: "browser_extension"
      })
    });

    if (res.ok) {
      const decision = await res.json();
      if (!decision.allowed) {
        if (hostname && !config.cachedBlockedDomains.includes(hostname)) {
          config.cachedBlockedDomains = [...config.cachedBlockedDomains.slice(-200), hostname];
          chrome.storage.local.set({ edufeedia_shield_config: config });
        }
        redirectToBlocked(details.tabId, decision.category, decision.reason);
      }
    }
  } catch (err) {
    // Offline: cached policy remains enforced above
    console.warn("[EduFeedia Shield] API unreachable; enforcing cached blocklist.");
  }
});

chrome.runtime.onMessage.addListener((req, _sender, sendResponse) => {
  if (req.type === "GET_CONFIG") {
    sendResponse({
      paired: Boolean(config.apiBaseUrl && config.deviceToken),
      apiBaseUrl: config.apiBaseUrl,
      appBaseUrl: config.appBaseUrl,
      childLabel: config.childLabel,
      guardActive: config.guardActive
    });
  } else if (req.type === "SAVE_CONFIG") {
    config = {
      ...config,
      apiBaseUrl: (req.apiBaseUrl || "").trim(),
      appBaseUrl: (req.appBaseUrl || "").trim(),
      deviceToken: (req.deviceToken || config.deviceToken || "").trim(),
      childLabel: (req.childLabel || config.childLabel || "Paired Device").trim()
    };
    chrome.storage.local.set({ edufeedia_shield_config: config }, () => {
      sendResponse({ ok: true, paired: Boolean(config.apiBaseUrl && config.deviceToken) });
    });
    return true;
  } else if (req.type === "UNPAIR") {
    config = { ...DEFAULT_CONFIG };
    chrome.storage.local.set({ edufeedia_shield_config: config }, () => {
      sendResponse({ ok: true });
    });
    return true;
  }
  return false;
});
