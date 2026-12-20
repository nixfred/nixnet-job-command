// NixNet Job Command Autofill — Manifest V3 Background Service Worker
// Handles all cross-origin communication with the JCC server (including binary PDF downloads
// for tailored CVs and Cover Letters) and coordinates 1-click Apply handoffs from the JCC web UI.

const STORAGE_KEYS = {
  serverUrl: "njc_server_url",
  pendingApply: "njc_pending_apply",
  tabJobs: "njc_tab_jobs",
  activeReviewTab: "njc_active_review_tab",
  extPrefs: "njc_ext_prefs",
};

const DEFAULT_EXT_PREFS = {
  previewBeforeTyping: false,
  wizardAutoAdvance: true,
};

async function getExtPrefs() {
  const saved = await chrome.storage.local.get([STORAGE_KEYS.extPrefs]);
  return Object.assign({}, DEFAULT_EXT_PREFS, saved[STORAGE_KEYS.extPrefs] || {});
}

async function setExtPrefs(patch) {
  const cur = await getExtPrefs();
  const next = Object.assign({}, cur);
  if (typeof patch?.previewBeforeTyping === "boolean") next.previewBeforeTyping = patch.previewBeforeTyping;
  if (typeof patch?.wizardAutoAdvance === "boolean") next.wizardAutoAdvance = patch.wizardAutoAdvance;
  await chrome.storage.local.set({ [STORAGE_KEYS.extPrefs]: next });
  return next;
}

const VALID_REF_RE = /^[A-Za-z0-9-]{1,64}$/;
const KNOWN_ATS_HOST_RE = /(?:^|\.)(greenhouse\.io|ashbyhq\.com|lever\.co|workable\.com|myworkdayjobs\.com|myworkdaysite\.com|icims\.com|smartrecruiters\.com|bamboohr\.com|dover\.com|recruitee\.com|jobvite\.com|breezy\.hr|pinpointhq\.com|applytojob\.com|jazzhr\.com|rippling\.com|taleo\.net|ultipro\.com|paylocity\.com|paycomonline\.net|dayforcehcm\.com|linkedin\.com|indeed\.com|wellfound\.com|welcometothejungle\.com|otta\.com|gem\.com|teamtailor\.com|successfactors\.com)$/i;
const NEVER_JOB_HOST_RE = /(?:^|\.)(mail\.google\.com|gmail\.com|calendar\.google\.com|docs\.google\.com|drive\.google\.com|meet\.google\.com|chat\.google\.com|app\.hey\.com|outlook\.live\.com|outlook\.office\.com|outlook\.office365\.com|mail\.yahoo\.com|mail\.proton\.me|protonmail\.com|icloud\.com|web\.whatsapp\.com|discord\.com|slack\.com)$/i;
const MULTI_SERVICE_BASE_DOMAINS = new Set([
  "google.com",
  "microsoft.com",
  "amazon.com",
  "apple.com",
  "meta.com",
  "github.com",
  "yahoo.com",
  "live.com",
  "office.com",
  "outlook.com",
  "icloud.com",
  "proton.me",
  "hey.com",
]);
const SENSITIVE_QUERY_PARAM_RE = /^(token|code|state|sig|signature|key|api[_-]?key|auth|password|passwd|secret|session|sid|access[_-]?token|id[_-]?token|nonce|jwt)$/i;

let launchInFlight = false;
let trackedHostsCache = { base: "", hosts: new Set(), ts: 0 };

function registrableBase(host) {
  const parts = String(host || "").toLowerCase().split(".").filter(Boolean);
  if (parts.length <= 2) return parts.join(".");
  const lastTwo = parts.slice(-2).join(".");
  if (/^(co|com|org|net|gov|edu)\.[a-z]{2}$/.test(lastTwo) && parts.length >= 3) {
    return parts.slice(-3).join(".");
  }
  return lastTwo;
}

function hostOf(raw) {
  try {
    const u = new URL(String(raw || "").trim());
    if (u.protocol !== "http:" && u.protocol !== "https:") return "";
    return u.hostname.toLowerCase();
  } catch {
    return "";
  }
}

function hostMatchesJob(tabUrl, applyUrl) {
  const th = hostOf(tabUrl);
  if (!th || NEVER_JOB_HOST_RE.test(th)) return false;
  if (KNOWN_ATS_HOST_RE.test(th)) return true;
  const ah = hostOf(applyUrl);
  if (!ah) return true;
  if (NEVER_JOB_HOST_RE.test(ah)) return false;
  if (th === ah) return true;
  const base = registrableBase(ah);
  if (MULTI_SERVICE_BASE_DOMAINS.has(base)) return false;
  return registrableBase(th) === base;
}

function stripSensitiveParams(rawUrl) {
  try {
    const u = new URL(String(rawUrl || "").trim());
    u.hash = "";
    const keep = [];
    for (const [k, v] of u.searchParams.entries()) {
      if (!SENSITIVE_QUERY_PARAM_RE.test(k)) keep.push([k, v]);
    }
    u.search = "";
    for (const [k, v] of keep) u.searchParams.append(k, v);
    return u.toString();
  } catch {
    return "";
  }
}

async function getTrackedHosts(base) {
  if (trackedHostsCache.base === base && Date.now() - trackedHostsCache.ts < 5 * 60 * 1000) {
    return trackedHostsCache.hosts;
  }
  const hosts = new Set();
  try {
    const jobs = await apiJson(base, "/api/jobs");
    if (Array.isArray(jobs)) {
      for (const j of jobs) {
        if (!j || typeof j !== "object") continue;
        for (const u of [j.apply_url, j.posting_url]) {
          const h = hostOf(u);
          if (h && !NEVER_JOB_HOST_RE.test(h)) {
            hosts.add(h);
            const baseDom = registrableBase(h);
            if (!MULTI_SERVICE_BASE_DOMAINS.has(baseDom)) {
              hosts.add(baseDom);
            }
          }
        }
      }
    }
  } catch {}
  trackedHostsCache = { base, hosts, ts: Date.now() };
  return hosts;
}

async function assertAuthorizedTab(sender, requiredRef = null, allowJccOrigin = false) {
  if (isPopupSender(sender)) return true;
  const base = await getServerUrl();
  const tab = sender && sender.tab;
  if (!tab || !tab.id) {
    throw new Error("Unauthorized extension sender");
  }
  const tabOrigin = originOf(tab.url);
  if (allowJccOrigin && tabOrigin && tabOrigin === originOf(base)) {
    return true;
  }
  const store = await chrome.storage.local.get([STORAGE_KEYS.tabJobs]);
  const tabJobs = store[STORAGE_KEYS.tabJobs] || {};
  const mapped = tabJobs[String(tab.id)];
  if (!mapped || !mapped.ref || Date.now() - (mapped.ts || 0) > 60 * 60 * 1000) {
    throw new Error("Tab is not authorized for NixNet Job Command autofill");
  }
  if (requiredRef && mapped.ref !== requiredRef) {
    throw new Error(`Tab is authorized for ${mapped.ref}, not ${requiredRef}`);
  }
  if (!mapped.manualPopup && mapped.applyUrl && !hostMatchesJob(tab.url, mapped.applyUrl)) {
    delete tabJobs[String(tab.id)];
    await chrome.storage.local.set({ [STORAGE_KEYS.tabJobs]: tabJobs });
    throw new Error("Tab navigated away from authorized job domain");
  }
  return true;
}

function isHttpUrl(raw) {
  try {
    const u = new URL(String(raw || "").trim());
    return u.protocol === "http:" || u.protocol === "https:";
  } catch {
    return false;
  }
}

function originOf(raw) {
  try {
    const u = new URL(String(raw || "").trim());
    if (u.protocol !== "http:" && u.protocol !== "https:") return "";
    return u.origin.toLowerCase();
  } catch {
    return "";
  }
}

function isPopupSender(sender) {
  return Boolean(sender && !sender.tab && sender.id === chrome.runtime.id);
}

function isVerifiedJccHealth(health) {
  return Boolean(
    health &&
      typeof health === "object" &&
      health.ok === true &&
      typeof health.version === "string" &&
      typeof health.app_name === "string"
  );
}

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
  if (saved[STORAGE_KEYS.serverUrl] && isHttpUrl(saved[STORAGE_KEYS.serverUrl])) {
    return String(saved[STORAGE_KEYS.serverUrl]).replace(/\/+$/, "");
  }
  const cfg = await loadDefaultConfig();
  const base = String(cfg.server_url || "http://127.0.0.1:8742").replace(/\/+$/, "");
  await chrome.storage.local.set({ [STORAGE_KEYS.serverUrl]: base });
  return base;
}

async function setServerUrl(url) {
  const clean = String(url || "").trim().replace(/\/+$/, "");
  if (!isHttpUrl(clean)) {
    throw new Error("Server URL must start with http:// or https://");
  }
  await chrome.storage.local.set({ [STORAGE_KEYS.serverUrl]: clean });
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
  const cleanBase = base.replace(/\/+$/, "");
  const url = path.startsWith("http") ? path : cleanBase + path;
  if (!isHttpUrl(url) || originOf(url) !== originOf(cleanBase)) {
    throw new Error(`Refused PDF download from unexpected origin: ${path}`);
  }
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

function requireReady(packet, ref) {
  if (packet?.ref !== ref || !packet?.resume?.tailored || !packet?.readiness?.ready_for_autofill ||
      !packet?.blocker_tags?.includes("ready") || packet.company_paused || packet.status !== "To apply") {
    throw new Error(packet?.stop_reasons?.join(" ") || "Review this role in Job Command before autofilling.");
  }
}

async function prepareRole(base, ref) {
  const result = await apiJson(base, `/api/jobs/${encodeURIComponent(ref)}/prepare`, "POST", {
    crawl: true, tailor: true, cover_letter: true, render_pdf: true, force_answers: false, reveal: false,
  });
  if (!result.ok || result.blocked || result.live === false) {
    throw new Error(result.packet?.stop_reasons?.join(" ") || result.errors?.join(" ") ||
      (result.live === false ? "Posting closed." : "Preparation stopped. Check the role in Job Command."));
  }
  return result.packet;
}

async function resolveTabJob(tabId, pageUrl, tabUrl, opts = {}) {
  const { isTopClaim = false, allowUrlLookup = false } = typeof opts === "boolean"
    ? { isTopClaim: opts, allowUrlLookup: false }
    : (opts || {});
  const base = await getServerUrl();
  const topUrl = tabUrl || pageUrl || "";
  const store = await chrome.storage.local.get([STORAGE_KEYS.tabJobs, STORAGE_KEYS.pendingApply]);
  const tabJobs = store[STORAGE_KEYS.tabJobs] || {};
  const mapped = tabJobs[String(tabId)];
  if (mapped && mapped.ref && Date.now() - (mapped.ts || 0) < 30 * 60 * 1000) {
    if (!mapped.manualPopup && mapped.applyUrl && topUrl && !hostMatchesJob(topUrl, mapped.applyUrl)) {
      delete tabJobs[String(tabId)];
      await chrome.storage.local.set({ [STORAGE_KEYS.tabJobs]: tabJobs });
    } else {
      const canAutoTop = Boolean(mapped.autoStart && !mapped.topClaimed);
      const canAutoSub = Boolean(mapped.autoStart && Date.now() < (mapped.autoStartUntil || 0));
      return {
        ref: mapped.ref,
        serverUrl: base,
        autoStart: isTopClaim ? canAutoTop : canAutoSub,
        source: "tab_handoff",
        tabUrl: topUrl,
      };
    }
  }
  // Check recent pendingApply handoff ONLY for the exact tab created by LAUNCH_APPLY
  const pend = store[STORAGE_KEYS.pendingApply];
  if (
    pend &&
    pend.ref &&
    pend.tabId &&
    tabId &&
    Number(pend.tabId) === Number(tabId) &&
    Date.now() - (pend.ts || 0) < 90 * 1000 &&
    (!pend.applyUrl || !topUrl || hostMatchesJob(topUrl, pend.applyUrl))
  ) {
    return { ref: pend.ref, serverUrl: base, autoStart: true, source: "recent_handoff", tabUrl: topUrl, applyUrl: pend.applyUrl || "" };
  }
  // Fallback: ask saved JCC /api/lookup ONLY when the user explicitly opens the extension popup
  // (never passively on page loads, never on webmail/personal apps, never leaking sensitive params).
  if (allowUrlLookup) {
    try {
      const cleanUrl = stripSensitiveParams(topUrl);
      const topHost = hostOf(cleanUrl);
      if (cleanUrl && topHost && !NEVER_JOB_HOST_RE.test(topHost) && originOf(cleanUrl) !== originOf(base)) {
        const trackedHosts = KNOWN_ATS_HOST_RE.test(topHost) ? null : await getTrackedHosts(base);
        const topBase = registrableBase(topHost);
        const hostEligible =
          KNOWN_ATS_HOST_RE.test(topHost) ||
          (trackedHosts && (trackedHosts.has(topHost) || (!MULTI_SERVICE_BASE_DOMAINS.has(topBase) && trackedHosts.has(topBase))));
        if (hostEligible) {
          const lu = await apiJson(base, "/api/lookup?url=" + encodeURIComponent(cleanUrl));
          if (lu && lu.tracked && lu.match && lu.match.ref) {
            return { ref: lu.match.ref, serverUrl: base, autoStart: false, source: "url_lookup", tabUrl: topUrl };
          }
        }
      }
    } catch {}
  }
  return null;
}

chrome.runtime.onInstalled.addListener(async () => {
  await getServerUrl();
});

chrome.runtime.onMessage.addListener((msg, sender, sendResponse) => {
  (async () => {
    try {
      if (msg.type === "CHECK_JCC_ORIGIN") {
        const base = await getServerUrl();
        const senderOrigin = sender && sender.tab ? originOf(sender.tab.url) : "";
        sendResponse({ ok: true, isJccOrigin: Boolean(senderOrigin && senderOrigin === originOf(base)) });
        return;
      }

      if (msg.type === "GET_CONFIG") {
        if (!isPopupSender(sender)) {
          throw new Error("GET_CONFIG is restricted to the extension popup");
        }
        const serverUrl = await getServerUrl();
        const cfg = await loadDefaultConfig();
        sendResponse({ ok: true, serverUrl, config: cfg });
        return;
      }

      if (msg.type === "AUTHORIZE_TAB_JOB") {
        if (!isPopupSender(sender)) {
          throw new Error("AUTHORIZE_TAB_JOB is restricted to the extension popup");
        }
        const tabId = Number(msg.tabId);
        const ref = String(msg.ref || "").trim();
        if (!tabId || !ref || !VALID_REF_RE.test(ref)) {
          throw new Error("Invalid tabId or job ref");
        }
        const base = await getServerUrl();
        const store = await chrome.storage.local.get([STORAGE_KEYS.tabJobs]);
        const tabJobs = store[STORAGE_KEYS.tabJobs] || {};
        tabJobs[String(tabId)] = {
          ref,
          serverUrl: base,
          applyUrl: String(msg.tabUrl || ""),
          autoStart: false,
          manualPopup: true,
          ts: Date.now(),
        };
        await chrome.storage.local.set({ [STORAGE_KEYS.tabJobs]: tabJobs });
        sendResponse({ ok: true, tabId, ref });
        return;
      }

      if (msg.type === "SET_SERVER_URL") {
        const candidate = String(msg.serverUrl || "").trim().replace(/\/+$/, "");
        if (!isHttpUrl(candidate)) {
          throw new Error("Server URL must start with http:// or https://");
        }
        const currentBase = await getServerUrl();
        const fromPopup = isPopupSender(sender);
        const senderOrigin = sender && sender.tab ? originOf(sender.tab.url) : "";
        // Only the extension popup may retarget to a different server origin.
        // Content scripts from the JCC tab may only re-confirm the already-saved origin.
        if (!fromPopup) {
          if (!senderOrigin || senderOrigin !== originOf(candidate) || senderOrigin !== originOf(currentBase)) {
            throw new Error("Only the extension popup can change the saved JCC server URL");
          }
        }
        // Verify /api/health BEFORE persisting!
        const health = await apiJson(candidate, "/api/health");
        if (!isVerifiedJccHealth(health)) {
          throw new Error("Target URL did not return a valid NixNet Job Command /api/health response");
        }
        const serverUrl = await setServerUrl(candidate);
        sendResponse({ ok: true, serverUrl, health });
        return;
      }

      if (msg.type === "TEST_HEALTH") {
        const fromPopup = isPopupSender(sender);
        const base = fromPopup && msg.serverUrl ? String(msg.serverUrl).trim().replace(/\/+$/, "") : await getServerUrl();
        if (!isHttpUrl(base)) throw new Error("Server URL must start with http:// or https://");
        const health = await apiJson(base, "/api/health");
        sendResponse({ ok: true, serverUrl: base, health });
        return;
      }

      if (msg.type === "LAUNCH_APPLY") {
        const base = await getServerUrl();
        const fromPopup = isPopupSender(sender);
        const senderOrigin = sender && sender.tab ? originOf(sender.tab.url) : "";
        if (!fromPopup && (!senderOrigin || senderOrigin !== originOf(base))) {
          throw new Error(`Refused LAUNCH_APPLY from unauthorized origin (${senderOrigin || "unknown"})`);
        }

        const ref = String(msg.ref || "").trim();
        let applyUrl = String(msg.applyUrl || "").trim();
        if (!ref || !VALID_REF_RE.test(ref)) throw new Error("Missing or invalid job ref");
        if (!applyUrl || !isHttpUrl(applyUrl)) {
          throw new Error("applyUrl must be an http:// or https:// URL");
        }
        if (launchInFlight) {
          throw new Error("Another apply tab launch is already in progress. Wait a moment.");
        }
        launchInFlight = true;
        try {
          // Feature 2.5: Single active review tab guard (never tab-bomb when stepping through batch-ready queue!)
          if (msg.singleTab && !msg.forceNew) {
            const stPrev = await chrome.storage.local.get([STORAGE_KEYS.activeReviewTab]);
            const prev = stPrev[STORAGE_KEYS.activeReviewTab];
            if (prev && prev.tabId) {
              try {
                const existingTab = await chrome.tabs.get(prev.tabId);
                if (existingTab && existingTab.id) {
                  await chrome.tabs.update(existingTab.id, { active: true });
                  if (existingTab.windowId) {
                    await chrome.windows.update(existingTab.windowId, { focused: true }).catch(() => {});
                  }
                  sendResponse({
                    ok: false,
                    activeTabExists: true,
                    tabId: existingTab.id,
                    activeRef: prev.ref || "",
                    error: `Review tab for ${prev.ref || "another role"} is still open. Review/close it before opening the next one.`,
                  });
                  return;
                }
              } catch {
                await chrome.storage.local.remove([STORAGE_KEYS.activeReviewTab]);
              }
            }
          }

          const packet = msg.prepareFirst ? await prepareRole(base, ref)
            : await apiJson(base, `/api/jobs/${encodeURIComponent(ref)}/packet`);
          requireReady(packet, ref);
          applyUrl = packet.apply_url;
          if (!isHttpUrl(applyUrl)) throw new Error("No valid application URL in the current packet.");
          // Register the handoff before navigation, even for an instantly cached form.
          const tab = await chrome.tabs.create({ url: "about:blank", active: true });
          const store = await chrome.storage.local.get([STORAGE_KEYS.tabJobs]);
          const tabJobs = store[STORAGE_KEYS.tabJobs] || {};
          tabJobs[String(tab.id)] = {
            ref,
            serverUrl: base,
            applyUrl,
            autoStart: true,
            topClaimed: false,
            autoStartUntil: Date.now() + 25 * 1000,
            ts: Date.now(),
          };
          await chrome.storage.local.set({
            [STORAGE_KEYS.tabJobs]: tabJobs,
            [STORAGE_KEYS.pendingApply]: { ref, serverUrl: base, applyUrl, tabId: tab.id, ts: Date.now() },
            [STORAGE_KEYS.activeReviewTab]: { tabId: tab.id, ref, ts: Date.now() },
          });
          await chrome.tabs.update(tab.id, { url: applyUrl });
          sendResponse({ ok: true, tabId: tab.id, ref });
          return;
        } finally {
          launchInFlight = false;
        }
      }

      if (msg.type === "RESOLVE_PAGE_JOB") {
        const fromPopup = isPopupSender(sender);
        const tabId = sender.tab ? sender.tab.id : (fromPopup ? msg.tabId : null);
        const tabUrl = (sender.tab && sender.tab.url) || (fromPopup ? msg.pageUrl : "") || "";
        const pageUrl = msg.pageUrl || tabUrl;
        const resolved = await resolveTabJob(tabId, pageUrl, tabUrl, {
          isTopClaim: Boolean(msg.claim),
          allowUrlLookup: Boolean(fromPopup),
        });
        // Consume top-frame autoStart immediately (so reloads NEVER re-fire), while leaving a brief
        // 20s window for immediate embedded ATS iframes loaded during that same initial page load.
        if (resolved && msg.claim && tabId && (resolved.source === "tab_handoff" || resolved.source === "recent_handoff")) {
          const store = await chrome.storage.local.get([STORAGE_KEYS.tabJobs]);
          const tabJobs = store[STORAGE_KEYS.tabJobs] || {};
          const cur = tabJobs[String(tabId)] || {
            ref: resolved.ref,
            serverUrl: resolved.serverUrl,
            applyUrl: resolved.applyUrl || tabUrl,
            ts: Date.now(),
          };
          const nextAutoUntil = resolved.autoStart ? Date.now() + 20 * 1000 : 0;
          tabJobs[String(tabId)] = Object.assign({}, cur, {
            autoStart: resolved.autoStart,
            topClaimed: true,
            autoStartUntil: nextAutoUntil,
            ts: Date.now(),
          });
          await chrome.storage.local.set({ [STORAGE_KEYS.tabJobs]: tabJobs });
          await chrome.storage.local.remove([STORAGE_KEYS.pendingApply]);
        }
        sendResponse({ ok: true, resolved });
        return;
      }

      if (msg.type === "FETCH_PACKET_AND_FILES") {
        const base = await getServerUrl();
        const ref = String(msg.ref || "").trim();
        if (!ref || !VALID_REF_RE.test(ref)) throw new Error("Missing or invalid job ref");
        await assertAuthorizedTab(sender, ref);

        let packet = await apiJson(base, `/api/jobs/${encodeURIComponent(ref)}/packet`);
        if (msg.prepareIfMissing && packet.can_prepare) packet = await prepareRole(base, ref);
        requireReady(packet, ref);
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

        if (fileErrors.length) throw new Error(fileErrors.join(" "));
        let opInfo = null;
        try {
          opInfo = await apiJson(base, `/api/jobs/${encodeURIComponent(ref)}/onepassword`);
        } catch {}

        sendResponse({ ok: true, serverUrl: base, packet, resumePdf, coverPdf, fileErrors, opInfo });
        return;
      }

      if (msg.type === "REPORT_FILL_OUTCOME") {
        const base = await getServerUrl();
        const ref = String(msg.ref || "").trim();
        if (!ref || !VALID_REF_RE.test(ref)) throw new Error("Missing or invalid job ref");
        await assertAuthorizedTab(sender, ref);
        const res = await apiJson(base, `/api/jobs/${encodeURIComponent(ref)}/fill-report`, "POST", msg.report || {});
        sendResponse({ ok: true, result: res });
        return;
      }

      if (msg.type === "SAVE_CONFIRMED_FACT") {
        await assertAuthorizedTab(sender, null, true);
        const base = await getServerUrl();
        const res = await apiJson(base, "/api/profile/facts", "POST", { q: msg.q, a: msg.a });
        sendResponse({ ok: true, result: res });
        return;
      }

      if (msg.type === "DRAFT_OPEN_QUESTIONS") {
        const base = await getServerUrl();
        const ref = String(msg.ref || "").trim();
        if (!ref || !VALID_REF_RE.test(ref)) throw new Error("Missing or invalid job ref");
        await assertAuthorizedTab(sender, ref);
        const res = await apiJson(base, `/api/jobs/${encodeURIComponent(ref)}/draft-answers`, "POST", {
          questions: Array.isArray(msg.questions) ? msg.questions : [],
          include_why_company: true,
          force: Boolean(msg.force),
        });
        sendResponse({ ok: true, result: res });
        return;
      }

      if (msg.type === "SYNC_DOM_QUESTIONS") {
        const base = await getServerUrl();
        const ref = String(msg.ref || "").trim();
        if (!ref || !VALID_REF_RE.test(ref)) throw new Error("Missing or invalid job ref");
        await assertAuthorizedTab(sender, ref);
        // Strictly labels & schema metadata ONLY (strip any accidental value/answer keys!)
        const rawQs = Array.isArray(msg.questions) ? msg.questions : [];
        const cleanQs = rawQs.slice(0, 120).map((q) => ({
          label: String((q && q.label) || "").slice(0, 280),
          name: String((q && q.name) || "").slice(0, 120),
          type: String((q && q.type) || "input_text").slice(0, 40),
          required: Boolean(q && q.required),
          options: Array.isArray(q && q.options)
            ? q.options.slice(0, 60).map((o) => (typeof o === "string" ? o.slice(0, 160) : String((o && o.label) || "").slice(0, 160))).filter(Boolean)
            : [],
        }));
        const res = await apiJson(base, `/api/jobs/${encodeURIComponent(ref)}/questions/sync`, "POST", {
          ats: String(msg.ats || ""),
          url: String(msg.url || ""),
          questions: cleanQs,
        });
        sendResponse({ ok: true, result: res });
        return;
      }

      if (msg.type === "GET_EXT_PREFS") {
        await assertAuthorizedTab(sender, null, true);
        const prefs = await getExtPrefs();
        sendResponse({ ok: true, prefs });
        return;
      }

      if (msg.type === "SET_EXT_PREFS") {
        await assertAuthorizedTab(sender, null, true);
        const prefs = await setExtPrefs(msg.prefs || {});
        sendResponse({ ok: true, prefs });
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
    const store = await chrome.storage.local.get([STORAGE_KEYS.tabJobs, STORAGE_KEYS.pendingApply, STORAGE_KEYS.activeReviewTab]);
    const tabJobs = store[STORAGE_KEYS.tabJobs] || {};
    if (tabJobs[String(tabId)]) {
      delete tabJobs[String(tabId)];
      await chrome.storage.local.set({ [STORAGE_KEYS.tabJobs]: tabJobs });
    }
    const pend = store[STORAGE_KEYS.pendingApply];
    if (pend && Number(pend.tabId) === Number(tabId)) {
      await chrome.storage.local.remove([STORAGE_KEYS.pendingApply]);
    }
    const active = store[STORAGE_KEYS.activeReviewTab];
    if (active && Number(active.tabId) === Number(tabId)) {
      await chrome.storage.local.remove([STORAGE_KEYS.activeReviewTab]);
    }
  } catch {}
});
