// NixNet Job Command UI Bridge — runs on JCC pages so the web cockpit detects the extension
// live and can trigger 1-click "Prepare & Autofill" launches onto any ATS tab across Tailscale.

(function () {
  function isJccPage() {
    if (document.documentElement.dataset.njcApp === "1") return true;
    const title = (document.title || "").toLowerCase();
    if (title.includes("job command") || title.includes("nixnet job")) return true;
    return Boolean(document.querySelector('meta[name="njc-app"]'));
  }

  function announceReady() {
    if (!isJccPage()) return;
    document.documentElement.dataset.njcExtension = "0.7.0";
    // Auto-remember the JCC server URL whenever the user visits their live JCC UI!
    const origin = window.location.origin;
    if (origin && /^https?:\/\//i.test(origin)) {
      chrome.runtime.sendMessage({ type: "SET_SERVER_URL", serverUrl: origin }, () => {
        void chrome.runtime.lastError;
      });
    }
    window.dispatchEvent(new CustomEvent("njc-extension-ready", { detail: { version: "0.7.0", origin } }));
  }

  window.addEventListener("message", (event) => {
    if (event.source !== window || !event.data || typeof event.data !== "object") return;
    if (event.data.type === "NJC_EXT_PING") {
      announceReady();
      window.postMessage({ type: "NJC_EXT_PONG", version: "0.7.0" }, "*");
      return;
    }
    if (event.data.type === "NJC_LAUNCH_APPLY") {
      const { requestId, ref, applyUrl, prepareFirst } = event.data;
      chrome.runtime.sendMessage(
        {
          type: "LAUNCH_APPLY",
          ref,
          applyUrl,
          serverUrl: window.location.origin,
          prepareFirst: Boolean(prepareFirst),
        },
        (resp) => {
          const err = chrome.runtime.lastError ? chrome.runtime.lastError.message : null;
          window.postMessage(
            {
              type: "NJC_LAUNCH_APPLY_RESULT",
              requestId,
              ok: Boolean(!err && resp && resp.ok),
              error: err || (resp && resp.error) || null,
              tabId: resp && resp.tabId,
            },
            "*"
          );
        }
      );
    }
  });

  announceReady();
  // Next.js static hydration may set title/meta slightly after document_idle
  setTimeout(announceReady, 800);
})();
