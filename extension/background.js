// NixNet Job Command Autofill — Manifest V3 Background Service Worker
// Handles all cross-origin communication with the JCC server (including binary PDF downloads
// for tailored CVs and Cover Letters) and coordinates 1-click Apply handoffs from the JCC web UI.

const STORAGE_KEYS = {
  serverUrl: "njc_server_url",
  pendingApply: "njc_pending_apply",
  tabJobs: "njc_tab_jobs",
};

async function loadDefaultConfig() {
  try {
    const url = chrome.runtime.getURL("config.json");
    const r = await fetch(url);
    if (r.ok) return await r.json();
  } catch {}
  return { server_url: "http://127.0.0.1:8742" };
}

async function getServerUrl() {
  const saved = await chrome.storage.local.get([STORAGE_KEYS.serverUrl]);
  if (saved[STORAGE_KEYS.serverUrl]) {
    return String(saved[STORAGE_KEYS.serverUrl]).replace(/\/+$/, "");
  }
  const cfg = await loadDefaultConfig();
  const base = String(cfg.server_url || "http://127.0.0.1:8742").replace(/\/+$/, "");
  await chrome.storage.local.set({ [STORAGE_KEYS.serverUrl]: base });
  return base;
}

async function setServerUrl(url) {
  const clean = String(url || "").trim().replace(/\/+$/, "");
  if (clean) {
    await chrome.storage.local.set({ [STORAGE_KEYS.serverUrl]: clean });
  }
  return clean;
}

async function apiJson(base, path, method = "GET", body = null, actor = "njc-extension") {
  const url = base.replace(/\/+$/, "") + path;
  const opts = {
    method,
    headers: {
      "Accept": "application/json",
      "X-Actor": actor,
    },
  };
  if (body !== null) {
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(body);
  }
  const r = await fetch(url, opts);
  const text = await r.text();
  let data = null;
  try {
    data = JSON.parse(text);
  } catch {
    data = { raw: text };
  }
  if (!r.ok) {
    throw new Error((data && data.error) || `HTTP ${r.status} on ${path}`);
  }
  return data;
}

async function fetchPdfBase64(base, path) {
  if (!path) return null;
  const url = path.startsWith("http") ? path : base.replace(/\/+$/, "") + path;
  const r = await fetch(url, { headers: { "X-Actor": "njc-extension" } });
  if (!r.ok) {
    throw new Error(`PDF download failed (${r.status}) for ${path}`);
  }
  const buf = await r.arrayBuffer();
  const bytes = new Uint8Array(buf);
  if (bytes.length < 5 || bytes[0] !== 0x25 || bytes[1] !== 0x50 || bytes[2] !== 0x44 || bytes[3] !== 0x46) {
    throw new Error(`Downloaded file from ${path} is not a valid PDF`);
  }
  // Chunked binary -> base64 conversion safe for multi-MB PDFs
  let bin = "";
  const chunk = 0x8000;
  for (let i = 0; i < bytes.length; i += chunk) {
    bin += String.fromCharCode.apply(null, bytes.subarray(i, i + chunk));
  }
  return {
    base64: btoa(bin),
    size: bytes.length,
    contentType: r.headers.get("content-type") || "application/pdf",
  };
}

async function resolveTabJob(tabId, pageUrl) {
  const base = await getServerUrl();
  const store = await chrome.storage.local.get([STORAGE_KEYS.tabJobs, STORAGE_KEYS.pendingApply]);
  const tabJobs = store[STORAGE_KEYS.tabJobs] || {};
  const mapped = tabJobs[String(tabId)];
  if (mapped && mapped.ref && Date.now() - (mapped.ts || 0) < 30 * 60 * 1000) {
    return { ref: mapped.ref, serverUrl: mapped.serverUrl || base, autoStart: Boolean(mapped.autoStart), source: "tab_handoff" };
  }
  // Check URL hash (#njc_ref=J-001)
  try {
    const u = new URL(pageUrl);
    const hashParams = new URLSearchParams((u.hash || "").replace(/^#/, ""));
    const hrefRef = hashParams.get("njc_ref");
    if (hrefRef) {
      return { ref: hrefRef, serverUrl: hashParams.get("njc_server") || base, autoStart: true, source: "url_hash" };
    }
  } catch {}
  // Check recent pendingApply handoff (e.g. redirect changed URL right after clicking Apply)
  const pend = store[STORAGE_KEYS.pendingApply];
  if (pend && pend.ref && Date.now() - (pend.ts || 0) < 90 * 1000) {
    return { ref: pend.ref, serverUrl: pend.serverUrl || base, autoStart: true, source: "recent_handoff" };
  }
  // Fallback: ask JCC /api/lookup by URL
  try {
    const cleanUrl = String(pageUrl || "").split("#")[0];
    if (cleanUrl && /^https?:\/\//i.test(cleanUrl) && !cleanUrl.startsWith(base)) {
      const lu = await apiJson(base, "/api/lookup?url=" + encodeURIComponent(cleanUrl));
      if (lu && lu.tracked && lu.match && lu.match.ref) {
        return { ref: lu.match.ref, serverUrl: base, autoStart: false, source: "url_lookup" };
      }
    }
  } catch {}
  return null;
}

chrome.runtime.onInstalled.addListener(async () => {
  await getServerUrl();
});

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  (async () => {
    try {
      if (msg.type === "GET_CONFIG") {
        const serverUrl = await getServerUrl();
        const cfg = await loadDefaultConfig();
        sendResponse({ ok: true, serverUrl, config: cfg });
        return;
      }

      if (msg.type === "SET_SERVER_URL") {
        const serverUrl = await setServerUrl(msg.serverUrl);
        const health = await apiJson(serverUrl, "/api/health");
        sendResponse({ ok: true, serverUrl, health });
        return;
      }

      if (msg.type === "TEST_HEALTH") {
        const base = msg.serverUrl || (await getServerUrl());
        const health = await apiJson(base, "/api/health");
        sendResponse({ ok: true, serverUrl: base, health });
        return;
      }

      if (msg.type === "LAUNCH_APPLY") {
        const base = msg.serverUrl ? await setServerUrl(msg.serverUrl) : await getServerUrl();
        const ref = String(msg.ref || "").trim();
        const applyUrl = String(msg.applyUrl || "").trim();
        if (!ref || !applyUrl) throw new Error("Missing ref or applyUrl");

        // Optionally ensure CV + Cover Letter PDFs are prepared right before launching
        if (msg.prepareFirst) {
          await apiJson(base, `/api/jobs/${encodeURIComponent(ref)}/prepare`, "POST", {
            crawl: true,
            tailor: true,
            cover_letter: true,
            render_pdf: true,
            ai_answers: true,
            force_answers: false,
            reveal: false,
          });
        }

        const tab = await chrome.tabs.create({ url: applyUrl, active: true });
        const store = await chrome.storage.local.get([STORAGE_KEYS.tabJobs]);
        const tabJobs = store[STORAGE_KEYS.tabJobs] || {};
        tabJobs[String(tab.id)] = { ref, serverUrl: base, applyUrl, autoStart: true, ts: Date.now() };
        await chrome.storage.local.set({
          [STORAGE_KEYS.tabJobs]: tabJobs,
          [STORAGE_KEYS.pendingApply]: { ref, serverUrl: base, applyUrl, tabId: tab.id, ts: Date.now() },
        });
        sendResponse({ ok: true, tabId: tab.id, ref });
        return;
      }

      if (msg.type === "RESOLVE_PAGE_JOB") {
        const tabId = sender.tab ? sender.tab.id : msg.tabId;
        const pageUrl = msg.pageUrl || (sender.tab ? sender.tab.url : "");
        const resolved = await resolveTabJob(tabId, pageUrl);
        // Consume autoStart once the main frame claims it so page reloads don't double-fire unexpectedly
        if (resolved && resolved.source === "recent_handoff" && msg.claim && tabId) {
          const store = await chrome.storage.local.get([STORAGE_KEYS.tabJobs]);
          const tabJobs = store[STORAGE_KEYS.tabJobs] || {};
          tabJobs[String(tabId)] = { ref: resolved.ref, serverUrl: resolved.serverUrl, autoStart: true, ts: Date.now() };
          await chrome.storage.local.set({ [STORAGE_KEYS.tabJobs]: tabJobs });
          await chrome.storage.local.remove([STORAGE_KEYS.pendingApply]);
        }
        sendResponse({ ok: true, resolved });
        return;
      }

      if (msg.type === "FETCH_PACKET_AND_FILES") {
        const base = msg.serverUrl || (await getServerUrl());
        const ref = String(msg.ref || "").trim();
        if (!ref) throw new Error("Missing job ref");

        if (msg.prepareIfMissing) {
          const pre = await apiJson(base, `/api/jobs/${encodeURIComponent(ref)}/packet`);
          if (!pre.resume?.tailored || !pre.cover_letter?.generated) {
            await apiJson(base, `/api/jobs/${encodeURIComponent(ref)}/prepare`, "POST", {
              crawl: true,
              tailor: true,
              cover_letter: true,
              render_pdf: true,
              ai_answers: true,
              force_answers: false,
              reveal: false,
            });
          }
        }

        const packet = await apiJson(base, `/api/jobs/${encodeURIComponent(ref)}/packet`);
        let resumePdf = null;
        let coverPdf = null;
        const fileErrors = [];

        const resUrl = packet.resume && packet.resume.download_url;
        if (resUrl) {
          try {
            const pdf = await fetchPdfBase64(base, resUrl);
            resumePdf = { filename: packet.resume.filename || `${ref}_Resume.pdf`, ...pdf };
          } catch (e) {
            fileErrors.push(`Resume PDF: ${e.message}`);
          }
        } else {
          fileErrors.push("Resume PDF URL missing in packet");
        }

        const clUrl = packet.cover_letter && packet.cover_letter.download_url;
        if (clUrl) {
          try {
            const pdf = await fetchPdfBase64(base, clUrl);
            coverPdf = { filename: packet.cover_letter.filename || `${ref}_CoverLetter.pdf`, ...pdf };
          } catch (e) {
            fileErrors.push(`Cover letter PDF: ${e.message}`);
          }
        }

        let opInfo = null;
        try {
          opInfo = await apiJson(base, `/api/jobs/${encodeURIComponent(ref)}/onepassword`);
        } catch {}

        sendResponse({ ok: true, serverUrl: base, packet, resumePdf, coverPdf, fileErrors, opInfo });
        return;
      }

      if (msg.type === "REPORT_FILL_OUTCOME") {
        const base = msg.serverUrl || (await getServerUrl());
        const ref = String(msg.ref || "").trim();
        const res = await apiJson(base, `/api/jobs/${encodeURIComponent(ref)}/fill-report`, "POST", msg.report || {});
        sendResponse({ ok: true, result: res });
        return;
      }

      if (msg.type === "SAVE_CONFIRMED_FACT") {
        const base = msg.serverUrl || (await getServerUrl());
        const res = await apiJson(base, "/api/profile/facts", "POST", { q: msg.q, a: msg.a });
        sendResponse({ ok: true, result: res });
        return;
      }

      if (msg.type === "DRAFT_OPEN_QUESTIONS") {
        const base = msg.serverUrl || (await getServerUrl());
        const ref = String(msg.ref || "").trim();
        if (!ref) throw new Error("Missing job ref");
        const res = await apiJson(base, `/api/jobs/${encodeURIComponent(ref)}/draft-answers`, "POST", {
          questions: Array.isArray(msg.questions) ? msg.questions : [],
          include_why_company: true,
          force: Boolean(msg.force),
        });
        sendResponse({ ok: true, result: res });
        return;
      }

      sendResponse({ ok: false, error: `Unknown message type: ${msg.type}` });
    } catch (err) {
      sendResponse({ ok: false, error: err && err.message ? err.message : String(err) });
    }
  })();
  return true;
});

chrome.tabs.onRemoved.addListener(async (tabId) => {
  try {
    const store = await chrome.storage.local.get([STORAGE_KEYS.tabJobs]);
    const tabJobs = store[STORAGE_KEYS.tabJobs] || {};
    if (tabJobs[String(tabId)]) {
      delete tabJobs[String(tabId)];
      await chrome.storage.local.set({ [STORAGE_KEYS.tabJobs]: tabJobs });
    }
  } catch {}
});
