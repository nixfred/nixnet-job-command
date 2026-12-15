(async function () {
  const serverInput = document.getElementById("serverUrl");
  const refInput = document.getElementById("jobRef");
  const connStatus = document.getElementById("connStatus");
  const tabStatus = document.getElementById("tabStatus");
  const btnSave = document.getElementById("btnSave");
  const btnOpen = document.getElementById("btnOpen");
  const btnFill = document.getElementById("btnFill");

  const sendBg = (msg) =>
    new Promise((resolve) =>
      chrome.runtime.sendMessage(msg, (r) => resolve(chrome.runtime.lastError ? { ok: false, error: chrome.runtime.lastError.message } : r))
    );

  async function testServer(url) {
    connStatus.className = "status";
    connStatus.textContent = "Connecting…";
    const r = await sendBg({ type: "TEST_HEALTH", serverUrl: url });
    if (r && r.ok && r.health) {
      connStatus.className = "status ok";
      connStatus.textContent = `Connected ✓ ${r.health.app_name} v${r.health.version} (${r.health.jobs} jobs)`;
      return true;
    }
    connStatus.className = "status err";
    connStatus.textContent = `Failed: ${(r && r.error) || "unreachable"}`;
    return false;
  }

  const cfg = await sendBg({ type: "GET_CONFIG" });
  const base = (cfg && cfg.serverUrl) || "http://127.0.0.1:8742";
  serverInput.value = base;
  await testServer(base);

  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  if (tab && tab.id) {
    const res = await sendBg({ type: "RESOLVE_PAGE_JOB", tabId: tab.id, pageUrl: tab.url || "" });
    if (res && res.ok && res.resolved && res.resolved.ref) {
      refInput.value = res.resolved.ref;
      tabStatus.className = "status ok";
      tabStatus.textContent = `Matched ${res.resolved.ref} (${res.resolved.source})`;
    } else {
      tabStatus.textContent = "Not matched by URL yet — enter a J-ref or click Apply from JCC.";
    }
  }

  btnSave.addEventListener("click", async () => {
    const u = serverInput.value.trim().replace(/\/+$/, "");
    if (!u) return;
    const r = await sendBg({ type: "SET_SERVER_URL", serverUrl: u });
    if (r && r.ok) {
      connStatus.className = "status ok";
      connStatus.textContent = `Saved ✓ ${r.health.app_name} v${r.health.version} (${r.health.jobs} jobs)`;
    } else {
      connStatus.className = "status err";
      connStatus.textContent = `Error: ${(r && r.error) || "could not connect"}`;
    }
  });

  btnOpen.addEventListener("click", () => {
    const u = serverInput.value.trim().replace(/\/+$/, "") || base;
    if (!/^https?:\/\//i.test(u)) return;
    chrome.tabs.create({ url: u + "/queue" });
  });

  btnFill.addEventListener("click", async () => {
    const ref = refInput.value.trim();
    const u = serverInput.value.trim().replace(/\/+$/, "") || base;
    if (!ref || !/^[A-Za-z0-9-]{1,64}$/.test(ref)) {
      tabStatus.className = "status err";
      tabStatus.textContent = "Enter a valid job ref (e.g. J-506) first.";
      return;
    }
    if (!tab || !tab.id) return;
    btnFill.disabled = true;
    tabStatus.className = "status";
    tabStatus.textContent = `Running Prepare + Autofill for ${ref}…`;
    const auth = await sendBg({ type: "AUTHORIZE_TAB_JOB", tabId: tab.id, ref, tabUrl: tab.url || "" });
    if (!auth || !auth.ok) {
      btnFill.disabled = false;
      tabStatus.className = "status err";
      tabStatus.textContent = `Authorization error: ${(auth && auth.error) || "failed"}`;
      return;
    }
    chrome.tabs.sendMessage(tab.id, { type: "RUN_AUTOFILL_NOW", ref, serverUrl: u, tabUrl: tab.url || "", prepareIfMissing: true }, (resp) => {
      btnFill.disabled = false;
      if (chrome.runtime.lastError) {
        tabStatus.className = "status err";
        tabStatus.textContent = `Page error: ${chrome.runtime.lastError.message} (reload the ATS tab and retry)`;
        return;
      }
      const res = resp && resp.result;
      if (res && res.ok) {
        tabStatus.className = "status ok";
        tabStatus.textContent = `Ready for review ✓ (${res.filled?.length || 0} filled, ${res.uploaded?.length || 0} attached)`;
      } else {
        tabStatus.className = "status err";
        tabStatus.textContent = `Hand fill needed — see red HUD on the page & JCC activity log.`;
      }
    });
  });
})();
