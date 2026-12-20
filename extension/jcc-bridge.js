// NixNet Job Command UI Bridge — runs on JCC pages so the web cockpit detects the extension
// live and can trigger 1-click "Prepare & Autofill" launches onto any ATS tab across Tailscale.

(function () {
  const EXT_VERSION = "0.9.0";

  function isJccPage() {
    if (document.documentElement.dataset.njcApp === "1") return true;
    return Boolean(document.querySelector('meta[name="njc-app"]'));
  }

  let wired = false;
  let verifying = false;

  function wireBridge() {
    if (wired || verifying || !isJccPage()) return;
    verifying = true;
    const origin = window.location.origin;
    if (!origin || !/^https?:\/\//i.test(origin)) {
      verifying = false;
      return;
    }
    chrome.runtime.sendMessage({ type: "CHECK_JCC_ORIGIN" }, (checkResp) => {
      verifying = false;
      if (chrome.runtime.lastError || !checkResp || !checkResp.ok || !checkResp.isJccOrigin) {
        return;
      }
      if (wired) return;
      wired = true;
      document.documentElement.dataset.njcExtension = EXT_VERSION;
      chrome.runtime.sendMessage({ type: "SET_SERVER_URL", serverUrl: origin }, () => {
        void chrome.runtime.lastError;
      });
      window.dispatchEvent(new CustomEvent("njc-extension-ready", { detail: { version: EXT_VERSION, origin } }));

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
          const { requestId, ref, applyUrl, prepareFirst, singleTab, forceNew } = event.data;
          chrome.runtime.sendMessage(
            {
              type: "LAUNCH_APPLY",
              ref,
              applyUrl,
              prepareFirst: Boolean(prepareFirst),
              singleTab: Boolean(singleTab),
              forceNew: Boolean(forceNew),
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
                  activeTabExists: Boolean(resp && resp.activeTabExists),
                  activeRef: (resp && resp.activeRef) || null,
                },
                window.location.origin
              );
            }
          );
        }
      });
    });
  }

  wireBridge();
  // Next.js static hydration may attach markers slightly after document_idle
  setTimeout(wireBridge, 800);
})();
