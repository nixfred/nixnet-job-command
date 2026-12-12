// NixNet Job Command UI Bridge — runs on JCC pages so the web cockpit detects the extension
// live and can trigger 1-click "Prepare & Autofill" launches onto any ATS tab across Tailscale.

(function () {
  const EXT_VERSION = "0.7.3";

  function isJccPage() {
    if (document.documentElement.dataset.njcApp === "1") return true;
    return Boolean(document.querySelector('meta[name="njc-app"]'));
  }

  let wired = false;

  function wireBridge() {
    if (!isJccPage()) return;
    document.documentElement.dataset.njcExtension = EXT_VERSION;
    const origin = window.location.origin;
    if (origin && /^https?:\/\//i.test(origin)) {
      chrome.runtime.sendMessage({ type: "SET_SERVER_URL", serverUrl: origin }, () => {
        void chrome.runtime.lastError;
      });
    }
    window.dispatchEvent(new CustomEvent("njc-extension-ready", { detail: { version: EXT_VERSION, origin } }));

    if (wired) return;
    wired = true;

    window.addEventListener("message", (event) => {
      if (event.source !== window || event.origin !== window.location.origin) return;
      if (!isJccPage() || !event.data || typeof event.data !== "object") return;

      if (event.data.type === "NJC_EXT_PING") {
        document.documentElement.dataset.njcExtension = EXT_VERSION;
        window.dispatchEvent(new CustomEvent("njc-extension-ready", { detail: { version: EXT_VERSION, origin } }));
        window.postMessage({ type: "NJC_EXT_PONG", version: EXT_VERSION }, window.location.origin);
        return;
      }

      if (event.data.type === "NJC_LAUNCH_APPLY") {
        const { requestId, ref, applyUrl, prepareFirst } = event.data;
        chrome.runtime.sendMessage(
          {
            type: "LAUNCH_APPLY",
            ref,
            applyUrl,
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
              window.location.origin
            );
          }
        );
      }
    });
  }

  wireBridge();
  // Next.js static hydration may attach markers slightly after document_idle
  setTimeout(wireBridge, 800);
})();
