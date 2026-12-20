// NixNet Job Command Autofill — Universal Multi-ATS Content Script (MV3)
// Supports Greenhouse (classic, React, iframe embeds), Ashby, Lever, Workday, SmartRecruiters,
// iCIMS, Workable, BambooHR, Rippling, JazzHR, Breezy, Dover, LinkedIn Easy Apply, and generic forms.
//
// Hard-coded safety invariants:
//   - NEVER clicks Submit / Apply / Send Application.
//   - NEVER checks legal consent, privacy, arbitration, background-check, or human-attestation boxes.
//   - NEVER fills voluntary demographic / EEO fields.
//   - NEVER solves or bypasses CAPTCHAs or login walls (pauses and flags loudly for the candidate).

(function () {
  if (window.__NJC_AUTOFILL_LOADED__) return;
  window.__NJC_AUTOFILL_LOADED__ = true;

  // Don't run form-autofill logic inside Job Command Center itself.
  if (document.documentElement.dataset.njcApp === "1" || document.querySelector('meta[name="njc-app"]')) {
    return;
  }

  const CONSENT_RE = /privacy|consent|certify|acknowledg|declar|arbitration|background\s+check|terms\s+(of|and)|data\s+processing|gdpr|ccpa|agree\s+to|at-will|ai\s+in\s+evaluating|automated\s+decision|non-?compete|post-?employment|sanctions|export\s+control|human\s+being|automated\s+program/i;
  const VOLUNTARY_EEO_RE = /\b(gender|sex|race|ethnic|hispanic|latino|latina|latinx|veteran|protected\s+veteran|disability|disabled|pronouns?|sexual\s+orientation|lgbtq|transgender|eeo|eeoc|ofccp|demographic|self-?identif)\b/i;
  const RESUME_RE = /\b(r[eé]sum[eé]|cv|curriculum\s+vitae)\b/i;
  const COVER_RE = /\bcover\s*letter\b/i;
  const SECRET_LABEL_RE = /password|passphrase|secret|token|\bpin\b|\bssn\b|social\s+security|api[_\s-]?key|\btotp\b|\b2fa\b|recovery/i;
  const LABEL_CLEAN_RE = /(?:\s*\*+\s*|\s*\((?:required|optional)\)\s*|\s*\[(?:required|optional)\]\s*)+$/i;

  // Feature 2.1: Bounded multi-step wizard walker allowlist/denylist (NEVER clicks Submit/Apply/Send/Consent/Login!)
  const MAX_WIZARD_STEPS = 6;
  const NEXT_STEP_ALLOW_RE = /^(next|continue|save\s+and\s+continue|save\s*&\s*continue|proceed|review|review\s+application|next\s+step|continue\s+to\s+next\s+step)(\s*[>→▸])?$/i;
  const NEVER_CLICK_DENY_RE = /\b(submit|apply|send|complete|confirm|finish|accept|agree|acknowledge|consent|authorize|certify|withdraw|decline|reject|sign\s+in|log\s+in|create\s+account|register)\b|place\s+application/i;

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  function cleanLabel(s) {
    return String(s || "").replace(/\s+/g, " ").trim().replace(LABEL_CLEAN_RE, "").trim();
  }

  function norm(s) {
    return cleanLabel(s).toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
  }

  function sendBg(msg) {
    return new Promise((resolve) => {
      try {
        chrome.runtime.sendMessage(msg, (resp) => {
          if (chrome.runtime.lastError) {
            resolve({ ok: false, error: chrome.runtime.lastError.message });
          } else {
            resolve(resp || { ok: false, error: "Empty extension response" });
          }
        });
      } catch (e) {
        resolve({ ok: false, error: String(e) });
      }
    });
  }

  // Deep DOM query crossing open Shadow DOM roots (SmartRecruiters, Workday web components)
  function queryAllDeep(root, selector) {
    const out = [];
    const seen = new Set();
    function walk(node) {
      if (!node || !node.querySelectorAll) return;
      try {
        for (const el of node.querySelectorAll(selector)) {
          if (!seen.has(el)) {
            seen.add(el);
            out.push(el);
          }
        }
        for (const el of node.querySelectorAll("*")) {
          if (el.shadowRoot) walk(el.shadowRoot);
        }
      } catch {}
    }
    walk(root);
    return out;
  }

  function isVisible(el) {
    if (!el || !el.getBoundingClientRect) return false;
    const style = window.getComputedStyle(el);
    if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") return false;
    const r = el.getBoundingClientRect();
    return r.width > 1 && r.height > 1;
  }

  function detectATS() {
    const host = (window.location.hostname || "").toLowerCase();
    if (host.includes("greenhouse.io") || document.getElementById("application_form") || document.querySelector("[data-gh-form]")) return "Greenhouse";
    if (host.includes("ashbyhq.com") || document.querySelector(".ashby-application-form-field-entry")) return "Ashby";
    if (host.includes("lever.co") || document.querySelector(".application-form .application-question")) return "Lever";
    if (host.includes("myworkdayjobs.com") || host.includes("myworkdaysite.com") || document.querySelector('[data-automation-id*="legalName"], [data-automation-id="file-upload-input-ref"]')) return "Workday";
    if (host.includes("smartrecruiters.com")) return "SmartRecruiters";
    if (host.includes("icims.com")) return "iCIMS";
    if (host.includes("workable.com")) return "Workable";
    if (host.includes("bamboohr.com")) return "BambooHR";
    if (host.includes("rippling.com")) return "Rippling";
    if (host.includes("applytojob.com") || host.includes("jazzhr.com")) return "JazzHR";
    if (host.includes("linkedin.com")) return "LinkedIn";
    if (host.includes("dover.com")) return "Dover";
    return "Generic";
  }

  // LinkedIn Easy Apply renders inside a modal; scope controls to the modal when open!
  function getFormRoot(ats) {
    if (ats === "LinkedIn") {
      const modal = document.querySelector('.jobs-easy-apply-modal, [role="dialog"][aria-label*="Apply"], .artdeco-modal[role="dialog"]');
      if (modal) return modal;
    }
    return document;
  }

  function getFieldLabel(el) {
    const root = el.getRootNode && el.getRootNode().querySelector ? el.getRootNode() : document;
    try {
      if (el.id) {
        const lbl = root.querySelector(`label[for="${CSS.escape(el.id)}"]`);
        if (lbl && lbl.innerText.trim()) return cleanLabel(lbl.innerText);
      }
    } catch {}
    const aria = el.getAttribute("aria-label");
    if (aria && aria.trim()) return cleanLabel(aria);
    const ariaBy = el.getAttribute("aria-labelledby");
    if (ariaBy) {
      const txt = ariaBy
        .split(/\s+/)
        .map((id) => (root.getElementById ? root.getElementById(id) : document.getElementById(id))?.innerText || "")
        .join(" ");
      if (txt.trim()) return cleanLabel(txt);
    }
    // Implicit wrapping <label>First Name <input></label>
    const parentLabel = el.closest("label");
    if (parentLabel) {
      const clone = parentLabel.cloneNode(true);
      clone.querySelectorAll("input, select, textarea, button").forEach((n) => n.remove());
      const txt = (clone.textContent || "").trim();
      if (txt) return cleanLabel(txt);
    }
    // ATS-specific field wrappers (Ashby, Greenhouse, Lever, Workday, SmartRecruiters)
    const wrap = el.closest(
      '.ashby-application-form-field-entry, .field, .application-question, .application-field, [data-automation-id^="formField-"], [data-field], .form-group, .jobs-easy-apply-form-element, fieldset'
    );
    if (wrap) {
      const l = wrap.querySelector(
        'label, .ashby-application-form-question-title, .application-label, legend, [data-automation-id*="label"], h4, .label'
      );
      if (l && l !== el) {
        const clone = l.cloneNode(true);
        clone.querySelectorAll("input, select, textarea, button").forEach((n) => n.remove());
        const txt = (clone.textContent || "").trim();
        if (txt) return cleanLabel(txt);
      }
    }
    // Workday data-automation-id fallback (e.g. formField-legalName--firstName -> first name)
    const autoId = el.getAttribute("data-automation-id") || wrap?.getAttribute("data-automation-id") || "";
    if (autoId) {
      const tail = autoId.split("--").pop().replace(/^formField-/, "").replace(/([a-z])([A-Z])/g, "$1 $2");
      if (tail) return cleanLabel(tail);
    }
    return cleanLabel(el.getAttribute("placeholder") || el.getAttribute("name") || el.id || "");
  }

  function isFieldRequired(el) {
    if (el.required || el.getAttribute("aria-required") === "true") return true;
    const wrap = el.closest('.ashby-application-form-field-entry, .field, .application-question, [data-automation-id^="formField-"], .form-group');
    if (wrap) {
      const reqEl = wrap.querySelector('[class*="_required_"], .asterisk, .required, [aria-label="required"]');
      if (reqEl) return true;
      const lbl = wrap.querySelector("label, legend");
      if (lbl && /\*\s*$/.test((lbl.textContent || "").trim())) return true;
    }
    return false;
  }

  // Distinguish REAL blocking CAPTCHA / login walls from passive reCAPTCHA v3 legal footers!
  function detectBlockers(root) {
    const blockers = [];
    const frames = queryAllDeep(document, "iframe");
    for (const fr of frames) {
      const src = (fr.getAttribute("src") || "").toLowerCase();
      if (!src) continue;
      if (src.includes("recaptcha") || src.includes("hcaptcha") || src.includes("challenges.cloudflare.com")) {
        const rect = fr.getBoundingClientRect();
        // Passive v3 badges are small corner chips; interactive bframe/Turnstile challenges are larger visible widgets.
        const isChallengeFrame =
          src.includes("bframe") ||
          src.includes("hcaptcha.com/captcha") ||
          src.includes("challenges.cloudflare.com/cdn-cgi") ||
          (isVisible(fr) && rect.width >= 150 && rect.height >= 60 && !src.includes("anchor"));
        if (isChallengeFrame && isVisible(fr)) {
          blockers.push({ kind: "captcha", detail: `Visible verification challenge (${src.slice(0, 70)})` });
        }
      }
    }
    const text = ((root === document ? document.body?.innerText : root.innerText) || "").slice(0, 8000);
    if (/no longer accepting applications|this (job|position) (is|has) (expired|closed)|position has been filled/i.test(text)) {
      blockers.push({ kind: "closed", detail: "Posting indicates it is closed or no longer accepting applications." });
    }
    // Login wall: visible password input OR email-first sign-in gate (no file upload or application name fields)
    const hasPasswordInput = queryAllDeep(root, 'input[type="password"]').some(isVisible);
    const hasFileInput = queryAllDeep(root, 'input[type="file"]').length > 0;
    const hasEmailNameForm = queryAllDeep(root, 'input[name*="first"], input[id*="first_name"], input[name="_systemfield_name"]').length > 0;
    const visibleTextInputs = queryAllDeep(root, 'input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"]):not([type="submit"]):not([type="button"]):not([type="file"])').filter(isVisible);
    const looksEmailFirstLogin =
      !hasFileInput &&
      !hasEmailNameForm &&
      visibleTextInputs.length > 0 &&
      visibleTextInputs.length <= 2 &&
      /\b(sign\s+in|log\s+in|create\s+(?:an?\s+)?account|returning\s+candidate|enter\s+your\s+email\s+to\s+(?:sign\s+in|continue)|workday\s+account)\b/i.test(text);
    if ((hasPasswordInput && !hasFileInput && !hasEmailNameForm) || looksEmailFirstLogin) {
      blockers.push({
        kind: "login",
        detail: "Portal sign-in screen detected. Use 1Password to sign in, then click 'Autofill This Page'.",
      });
    }
    return blockers;
  }

  // Check if text violates any standing profile never_say rules.
  function violatesRules(text, rules) {
    const s = String(text || "").toLowerCase();
    for (const r of rules || []) {
      for (const phrase of r.never_say || []) {
        const p = String(phrase || "").trim().toLowerCase();
        if (p && s.includes(p)) return `${phrase} (${r.rule || "rule"})`;
      }
    }
    return null;
  }

  function matchOption(value, options) {
    if (!value || !options || !options.length) return null;
    const valLow = String(value).trim().toLowerCase();
    const valNorm = norm(value);
    const clean = options
      .map((o) => ({ o, low: String(o.label || "").trim().toLowerCase(), n: norm(o.label || "") }))
      .filter((x) => x.n && !["select", "select one", "choose", "choose one", "please select"].includes(x.n));

    for (const x of clean) {
      if (x.low === valLow || String(x.o.value || "").toLowerCase() === valLow || x.n === valNorm) return x.o;
    }
    const yn = /^(yes|true|i am|authorized)\b/i.test(valLow) ? "yes" : /^(no|false|never|none|not|i do not|i will not)\b/i.test(valLow) ? "no" : null;
    if (yn) {
      const exact = clean.find((x) => x.n === yn);
      if (exact) return exact.o;
      const prefs = clean.filter((x) => x.n.startsWith(yn + " "));
      if (prefs.length === 1) return prefs[0].o;
    }
    const hasUS = clean.some((x) => ["united states", "united states of america", "usa", "us"].includes(x.n));
    for (const x of clean) {
      if (x.n.length < 4) continue;
      if (x.n === "georgia" && hasUS && (valNorm.includes("atlanta") || valNorm.includes("united states"))) continue;
      if (new RegExp(`(?<![a-z0-9])${x.n.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![a-z0-9])`).test(valNorm)) return x.o;
    }
    if (valNorm.length >= 4) {
      for (const x of clean) {
        if (new RegExp(`(?<![a-z0-9])${valNorm.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?![a-z0-9])`).test(x.n)) return x.o;
      }
    }
    return null;
  }

  function sanitizeFieldValue(val, label, name) {
    let s = String(val || "").trim();
    if (!s) return s;
    const hint = `${label || ""} ${name || ""}`.toLowerCase();
    if (hint.includes("linkedin") || /linkedin\.com\/in\//i.test(s)) {
      const m = s.match(/^(https?:\/\/(?:www\.)?linkedin\.com\/in\/)([a-z0-9_-]{4,})\2\/?$/i);
      if (m) s = m[1] + m[2];
    }
    if (hint.includes("website") || hint.includes("blog") || hint.includes("portfolio") || /\/ai\/?$/i.test(s)) {
      s = s.replace(/^(https?:\/\/[^/]+)\/ai\/?$/i, "$1");
    }
    return s;
  }

  function isOpenEndedCandidate(label, ftype, isCombo) {
    if (isCombo) return false;
    const lab = cleanLabel(label);
    if (!lab || lab.length < 8 || /\byears?\b.*\bexperience\b|\bexperience\b.*\byears?\b/i.test(lab)) return false;
    if (VOLUNTARY_EEO_RE.test(lab) || CONSENT_RE.test(lab)) return false;
    const skipFactRe = /^(first|last|middle|full|legal|preferred)\s*(first\s*)?name\b|\blegal\s+name\b|\bemail\b|\bphone\b|\bmobile\b|\baddress\b|\bcity\b|\bstate\b|\bzip\b|\bpostal\b|^\s*country(\s+of\s+residence)?\s*$|\blocation\b|\blinkedin(\s+(profile|url))?\b|\bgithub(\s+(profile|url))?\b|\bwebsite(\s+url)?\b|authori[sz]ed\s+to\s+work|(visa|immigration|work)\s+sponsor|\bsponsorship\b|over\s+(the\s+age\s+of\s+)?18|salary|compensation|notice\s+period|start\s+date|relocat|\btravel\b|clearance|how\s+did\s+you\s+hear|referr(er|al)\s+name|current\s+company/i;
    if (skipFactRe.test(lab)) {
      if (!(ftype === "textarea" && /walk\s+through|use\s+case|challenge|tech\s+stack|explain|describe|why\s+/i.test(lab))) {
        return false;
      }
    }
    if (ftype === "textarea") return true;
    return /\bwhy\b|explain|describe|tell\s+us|walk\s+through|share\s+a|what\s+was|how\s+did\s+you|what\s+(excites|interests)|project|challenge|tech\s+stack|interacted|clients?|customers?|propose\s+solutions?|experience\s+with|built|shipped|proud|additional\s+info|anything\s+else|motivation|technical\s+talk|recording|demo/i.test(lab);
  }

  function resolveFieldPlan(label, name, ftype, packet, optionTexts = []) {
    const lab = cleanLabel(label);
    const nm = String(name || "").trim();
    const optBlob = Array.isArray(optionTexts) && optionTexts.length ? optionTexts.join(" ") : "";
    if (VOLUNTARY_EEO_RE.test(lab) || VOLUNTARY_EEO_RE.test(nm) || (optBlob && VOLUNTARY_EEO_RE.test(optBlob))) {
      return { action: "skip_voluntary", value: "", source: "policy:voluntary_eeo" };
    }
    if (CONSENT_RE.test(lab) || CONSENT_RE.test(nm) || (optBlob && CONSENT_RE.test(optBlob))) {
      return { action: "human_consent", value: "", source: "policy:human_consent" };
    }

    const nLab = norm(lab);
    // 1. Pre-computed server field_plan (Greenhouse / Ashby / Lever / Workable)
    // ALWAYS respect explicit server "do not fill" plans (human_consent, skip_voluntary, ask_human, skip_optional, upload, review_ai_draft)
    // even when fp.value is empty, so we never fall through to guessing over a server safety decision!
    const STOP_PLAN_ACTIONS = new Set(["human_consent", "skip_voluntary", "ask_human", "skip_optional", "upload", "review_ai_draft"]);
    const plans = (packet.field_plan || []).filter((fp) => fp.value || STOP_PLAN_ACTIONS.has(fp.action));
    const sameName = (fp) => nm && fp.name && fp.name.toLowerCase() === nm.toLowerCase();
    const labelled = plans.filter((fp) => nLab && norm(fp.label) === nLab);
    const byLabel = labelled.find(sameName) || labelled[0];
    if (byLabel) return byLabel;

    // A repeated generic field name on a wizard cannot identify a specific skill or legal fact.
    const sourceQuestion = /how\s+did\s+you\s+hear|where\s+did\s+you\s+(hear|find)/i.test(lab);
    const duration = /\byears?\b.*\bexperience\b|\bexperience\b.*\byears?\b/.test(nLab);
    const overall = /^(?:(?:how many|number of) )?(?:total )?years of (?:(?:total|overall|relevant|professional|work|industry) )?experience(?: do you have)?$/.test(nLab);
    if (sourceQuestion || (duration && !overall) || /\b(passport|citizenship|nationality)\b/.test(nLab)) {
      const exact = (packet.job_answers || []).find((a) => a.a && norm(a.q) === nLab);
      if (exact) return packJobAnswer(exact, false);
      if (sourceQuestion && packet.job_source) return { action: "fill", value: packet.job_source, source: "job:source", match_kind: "exact" };
      const fact = (packet.facts || []).find((f) => f.a && norm(f.q) === nLab);
      return fact ? { action: "fill", value: fact.a, source: "fact:" + fact.q, match_kind: "exact" }
        : { action: "ask_human", value: "", source: "missing" };
    }
    const named = plans.filter(sameName);
    if (named.length === 1) return named[0];

    // 2. Identity match (legal vs preferred already decided by server packet!)
    const id = packet.identity || {};
    const labLow = lab.toLowerCase();
    const nmLow = nm.toLowerCase();
    const guardSkipId = /authori[sz]|eligib|sponsor|visa|citizen|sanction|worked\s+for|previous|hear\s+about|why\s+/i.test(labLow);
    if (!guardSkipId) {
      // Combined "LinkedIn profile, personal website or blog" -> prefer main website
      if (/linkedin.*(website|blog|portfolio)|(website|blog|portfolio).*linkedin/i.test(labLow)) {
        const w = id.website || id.portfolio || id.linkedin;
        if (w) return { action: "fill", value: w, source: "identity:website" };
      }
      const idChecks = [
        [/\blegal\s*(full\s*)?name\b|^legal_name$/i, "legal_name"],
        [/\bpreferred\s*(first\s*)?name\b|^preferred_name$/i, "preferred_name"],
        [/\bfirst\s*name\b|^first_name$|^firstname$|legalname.*firstname/i, "first_name"],
        [/\blast\s*name\b|\bsurname\b|\bfamily\s*name\b|^last_name$|^lastname$|legalname.*lastname/i, "last_name"],
        [/^(full\s*)?name$|^name$|^_systemfield_name$/i, "full_name"],
        [/\bemail\b|^_systemfield_email$/i, "email"],
        [/\bphone\b|\bmobile\b|\btelephone\b|^_systemfield_phone$/i, "phone"],
        [/\blinkedin\b/i, "linkedin"],
        [/\bgithub\b/i, "github"],
        [/\bportfolio\b/i, "portfolio"],
        [/\bwebsite\b|\bpersonal\s+url\b|\bblog\b|\bhomepage\b/i, "website"],
        [/\bstreet\s*address\b|^address$|addressline1/i, "address"],
        [/\bcity\b/i, "city"],
        [/\bstate\b|\bprovince\b|countryregion/i, "state"],
        [/\bzip\b|\bpostal\b/i, "zip"],
        [/^\s*country(\s+of\s+residence)?\s*$|^country$/i, "country"],
        [/\blocation\b|\bwhere\s+(are\s+you|do\s+you\s+intend\s+to)\s+(located|based|work)\b/i, "location"],
      ];
      for (const [rx, key] of idChecks) {
        if ((rx.test(labLow) || rx.test(nmLow)) && id[key]) {
          return { action: "fill", value: id[key], source: "identity:" + key, match_kind: "identity" };
        }
      }
    }

    // 3. Cover letter textarea
    if (ftype === "textarea" && COVER_RE.test(labLow) && packet.cover_letter?.text) {
      return { action: "fill", value: packet.cover_letter.text, source: "cover_letter_text" };
    }

    // 4. Job answers (with accept-then-fill gate on flagged unapproved AI drafts!)
    function packJobAnswer(a, isSub) {
      if (a.ai_drafted && a.needs_review && !a.approved) {
        return {
          action: "review_ai_draft",
          value: "",
          draft_value: a.a,
          source: "ai_draft",
          needs_review: true,
          ai_drafted: true,
          grounding_issues: Array.isArray(a.grounding_issues) ? a.grounding_issues : (a.review_note ? [a.review_note] : []),
        };
      }
      return {
        action: "fill",
        value: a.a,
        source: a.ai_drafted ? "ai_draft" : "job_answer",
        needs_review: Boolean(a.needs_review),
        ai_drafted: Boolean(a.ai_drafted),
        match_kind: isSub ? "substring" : "exact",
      };
    }
    for (const a of packet.job_answers || []) {
      const aq = norm(a.q);
      if (!a.a || !aq) continue;
      if (aq === nLab) return packJobAnswer(a, false);
      if (nLab.length >= 12 && aq.length >= 12 && (aq.includes(nLab) || nLab.includes(aq))) {
        return packJobAnswer(a, true);
      }
    }
    if (/why\s+.*(work\s+(here|at|with|for)|interested\s+in|join|this\s+(company|role)|us\b)/i.test(labLow)) {
      const whyAns = (packet.job_answers || []).find((a) => a.a && /why\s+.*(work|join|interested|company|us\b)/i.test(a.q || ""));
      if (whyAns) return packJobAnswer(whyAns, false);
    }

    // 4B. Learned verified label mappings from past clean fills (never consent/EEO/secret)
    if (packet.learned_map && nLab && !SECRET_LABEL_RE.test(lab)) {
      const rec = packet.learned_map[nLab];
      if (rec && rec.target_type === "identity" && rec.target_key && id[rec.target_key]) {
        return { action: "fill", value: id[rec.target_key], source: "learned:identity:" + rec.target_key, match_kind: "learned" };
      }
      if (rec && rec.target_type === "fact" && rec.target_key) {
        const wantKey = norm(rec.target_key);
        const hitF = (packet.facts || []).find((f) => f.a && (f.q === rec.target_key || (wantKey && norm(f.q) === wantKey)));
        if (hitF) return { action: "fill", value: hitF.a, source: "learned:fact:" + hitF.q, match_kind: "learned" };
      }
    }

    for (const f of packet.facts || []) {
      if (f.a && norm(f.q) === nLab) return { action: "fill", value: f.a, source: "fact:" + f.q, match_kind: "exact" };
    }

    // CRITICAL ORDER: "without sponsorship" -> authorized to work, then check sponsorship BEFORE work-auth!
    const topics = [
      [/currently\s+in\s+full-?time\s+education|currently\s+enrolled|\bstudent\b/i, "full-time education"],
      [/without\s+(?:the\s+need\s+for\s+)?(?:visa\s+|work\s+|immigration\s+)?sponsorship/i, "authorized to work"],
      [/(visa|immigration|work)\s+(?:authorization\s+)?sponsor|need\s+.*sponsorship|require\s+.*sponsorship|\bsponsorship\b/i, "sponsorship"],
      [/authori[sz]ed\s+to\s+work|eligib\w*\s+to\s+work|legally\s+eligib|work\s+authorization|right\s+to\s+work/i, "authorized to work"],
      [/over\s+(the\s+age\s+of\s+)?18|at\s+least\s+18/i, "over the age of 18"],
      [/notice\s+period/i, "notice period"],
      [/when\s+can\s+you\s+start|start\s+date|earliest\s+start|available\s+to\s+start/i, "when can you start"],
      [/relocat/i, "willing to relocate"],
      [/\btravel\b/i, "willing to travel"],
      [/salary|compensation|pay\s+expect|desired\s+pay|desired\s+salary/i, "salary expectations"],
      [/accommodat/i, "accommodations"],
      [/\byears?\s+of\s+(?:total\s+|overall\s+|relevant\s+|professional\s+|work\s+|industry\s+)?experience\b/i, "years of relevant experience"],
      [/\beducation\b|\bdegree\b|\buniversity\b|\bschool\b/i, "education"],
    ];
    for (const [rx, target] of topics) {
      if (rx.test(labLow)) {
        const hitF = (packet.facts || []).find((f) => f.a && norm(f.q).includes(target));
        if (hitF) return { action: "fill", value: hitF.a, source: "fact:" + hitF.q, match_kind: "topic" };
        const hitL = (packet.answers_lib || []).find((a) => a.answer && norm(a.question).includes(target));
        if (hitL) return { action: "fill", value: hitL.answer, source: "answer_library:" + (hitL.id || hitL.question), match_kind: "topic" };
        if (target === "full-time education") return { action: "unmatched", value: "", source: "none" };
      }
    }

    // Calibrated Jaccard similarity over confirmed facts
    const qWords = new Set(nLab.split(" ").filter((w) => w.length > 2));
    let best = null;
    for (const f of packet.facts || []) {
      const fq = norm(f.q);
      if (!fq || !f.a) continue;
      if (fq.length >= 12 && nLab.length >= 12 && (fq.includes(nLab) || nLab.includes(fq))) {
        return { action: "fill", value: f.a, source: "fact:" + f.q, match_kind: "substring" };
      }
      const fw = new Set(fq.split(" ").filter((w) => w.length > 2));
      let inter = 0;
      fw.forEach((w) => { if (qWords.has(w)) inter++; });
      const union = new Set([...fw, ...qWords]).size || 1;
      const jac = inter / union;
      const rec = inter / (fw.size || 1);
      if (inter >= 2 && jac >= 0.45 && rec >= 0.65 && (!best || jac > best.jac)) {
        best = { jac, value: f.a, source: "fact:" + f.q, match_kind: "fuzzy" };
      }
    }
    if (best) return { action: "fill", value: best.value, source: best.source, match_kind: best.match_kind };

    // Clean answer library direct match
    for (const a of packet.answers_lib || []) {
      const aq = norm(a.question);
      if (aq && a.answer && (aq === nLab || (aq.length >= 12 && nLab.length >= 12 && (aq.includes(nLab) || nLab.includes(aq))))) {
        return { action: "fill", value: a.answer, source: "answer_library:" + (a.id || a.question), match_kind: aq === nLab ? "exact" : "substring" };
      }
    }

    // Custom answers (open-ended essays)
    const ca = packet.custom_answers || [];
    const byId = Object.fromEntries(ca.map((x) => [x.id, x]));
    for (const item of ca) {
      const iq = norm(item.q);
      if (iq && item.a && (iq === nLab || (nLab.length >= 14 && iq.length >= 12 && (iq.includes(nLab) || nLab.includes(iq))))) {
        return { action: "fill", value: item.a, source: "custom_answer:" + (item.id || "matched"), needs_review: Boolean(item.needs_review), match_kind: iq === nLab ? "exact" : "substring" };
      }
    }
    if (/why\s+.*(work\s+(here|at|with|for)|interested|join|this\s+(company|role)|role\b)/i.test(labLow)) {
      const pick = /\brole\b/i.test(labLow) && byId.why_role ? byId.why_role : (byId.why_here || byId.why_company || byId.why_role);
      if (pick?.a) return { action: "fill", value: pick.a, source: "custom_answer:" + pick.id, needs_review: Boolean(pick.needs_review) };
    }
    if (/proud|project|built|shipped/i.test(labLow) && byId.proud_project?.a) {
      return { action: "fill", value: byId.proud_project.a, source: "custom_answer:proud_project", needs_review: Boolean(byId.proud_project.needs_review) };
    }
    if (/experience|background|good\s+fit|tell\s+us\s+about/i.test(labLow) && byId.experience?.a) {
      return { action: "fill", value: byId.experience.a, source: "custom_answer:experience", needs_review: Boolean(byId.experience.needs_review) };
    }

    return { action: "unmatched", value: "", source: "none" };
  }

  function normalizeForCompare(s, inputType) {
    const raw = String(s || "").trim();
    if (inputType === "tel") return raw.replace(/\D+/g, "").replace(/^1(?=\d{10}$)/, "");
    if (inputType === "number") return raw.replace(/[^0-9.\-]/g, "");
    if (inputType === "url") return raw.replace(/\/+$/, "").toLowerCase();
    return raw.replace(/\s+/g, " ").toLowerCase();
  }

  // React 16+/19 + Angular + Vue safe input setter with readback verification
  async function setTextInputSafe(el, rawVal) {
    const inputType = (el.getAttribute("type") || (el.tagName === "TEXTAREA" ? "textarea" : "text")).toLowerCase();
    let val = String(rawVal || "");
    if (inputType === "number") {
      const num = val.replace(/[^0-9.\-]/g, "");
      if (!num) return { ok: false, error: `Non-numeric value '${val}' for number input` };
      val = num;
    }
    if (el.readOnly || el.disabled) {
      return { ok: false, error: "Field is read-only or disabled" };
    }

    const proto = el.tagName === "TEXTAREA" ? window.HTMLTextAreaElement.prototype : window.HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, "value")?.set;

    const applyVal = (v) => {
      el.focus();
      const tracker = el._valueTracker;
      if (tracker && typeof tracker.setValue === "function") {
        tracker.setValue("__njc_prev__" + Math.random());
      }
      if (setter) setter.call(el, v);
      else el.value = v;
      // Dispatch standard Event("input") rather than InputEvent(insertText, data=v) so custom URL/React handlers never append onto prefilled text!
      el.dispatchEvent(new Event("input", { bubbles: true, cancelable: true }));
      el.dispatchEvent(new Event("change", { bubbles: true }));
      el.dispatchEvent(new Event("blur", { bubbles: true }));
    };

    // Always wipe any stale/parser-prefilled value first (prevents doubled slugs like linkedin.com/in/handlehandle)
    if (el.value) {
      applyVal("");
      await sleep(30);
    }

    // Attempt 1: Native prototype setter + _valueTracker reset + standard input event
    applyVal(val);
    await sleep(60);
    if (normalizeForCompare(el.value, inputType) === normalizeForCompare(val, inputType)) {
      return { ok: true, method: "native_setter" };
    }

    // Attempt 2: Clear then re-set with keyboard focus events
    applyVal("");
    await sleep(40);
    el.dispatchEvent(new KeyboardEvent("keydown", { key: "a", bubbles: true }));
    applyVal(val);
    el.dispatchEvent(new KeyboardEvent("keyup", { key: "Enter", bubbles: true }));
    await sleep(80);
    if (normalizeForCompare(el.value, inputType) === normalizeForCompare(val, inputType)) {
      return { ok: true, method: "setter_retry" };
    }

    return { ok: false, error: `Readback mismatch (got '${String(el.value || "").slice(0, 40)}')` };
  }

  // React-Select v5 / ARIA combobox handler (Greenhouse, Ashby, Lever, Radix)
  async function fillCombobox(inputEl, targetValue) {
    const container =
      inputEl.closest('[class*="select__control"], [class*="select-shell"], [class*="-container"], [role="combobox"], .ashby-application-form-field-entry, .field') ||
      inputEl.parentElement;
    if (!container) return { ok: false, error: "Combobox container not found" };

    const findVisibleOptions = () => {
      const listId = inputEl.getAttribute("aria-controls") || inputEl.getAttribute("aria-owns");
      if (listId) {
        const listEl = document.getElementById(listId);
        if (listEl) {
          const direct = Array.from(listEl.querySelectorAll('[role="option"], [class*="-option"], [class*="select__option"], li')).filter(isVisible);
          if (direct.length) return direct;
        }
      }
      return queryAllDeep(document, '[role="option"], [class*="-option"], [class*="select__option"], ul[role="listbox"] li').filter(isVisible);
    };

    const clickOption = async (optEl, label) => {
      optEl.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, cancelable: true }));
      optEl.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
      optEl.dispatchEvent(new MouseEvent("mouseup", { bubbles: true, cancelable: true }));
      optEl.click();
      await sleep(140);
      return { ok: true, method: "combobox", selected: label };
    };

    // Open menu via control pointer/mouse sequence (handles Greenhouse React-Select v5 portals cleanly)
    const control = container.querySelector('[class*="select__control"], [class*="-control"], button[aria-label*="Toggle"]') || container;
    control.dispatchEvent(new PointerEvent("pointerdown", { bubbles: true, cancelable: true }));
    control.dispatchEvent(new MouseEvent("mousedown", { bubbles: true, cancelable: true }));
    control.dispatchEvent(new MouseEvent("mouseup", { bubbles: true, cancelable: true }));
    control.click();
    inputEl.focus();
    inputEl.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    await sleep(220);

    // First pass: pick directly from open menu BEFORE typing (avoids filtering bugs on Yes/No dropdowns!)
    // Store index as `idx` (NEVER `value: String(idx)`) so numeric answers ("0", "2") never match array indices!
    let optEls = findVisibleOptions();
    let opts = optEls.map((el, idx) => ({ label: (el.textContent || "").trim(), value: "", idx, el }));
    let hit = matchOption(targetValue, opts);
    if (hit && hit.el) {
      return await clickOption(hit.el, hit.label);
    }

    // Second pass: type filter query for searchable / async comboboxes (e.g. Location / Country)
    const setter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value")?.set;
    const tracker = inputEl._valueTracker;
    if (tracker && typeof tracker.setValue === "function") tracker.setValue("");
    if (setter) setter.call(inputEl, targetValue);
    else inputEl.value = targetValue;
    inputEl.dispatchEvent(new Event("input", { bubbles: true }));
    inputEl.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true }));
    inputEl.dispatchEvent(new KeyboardEvent("keyup", { key: "ArrowDown", bubbles: true }));
    await sleep(360);

    optEls = findVisibleOptions();
    opts = optEls.map((el, idx) => ({ label: (el.textContent || "").trim(), value: "", idx, el }));
    hit = matchOption(targetValue, opts);
    if (hit && hit.el) {
      return await clickOption(hit.el, hit.label);
    }
    inputEl.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    return { ok: false, error: `No matching combobox option for '${targetValue}' (${opts.length} options visible)` };
  }

  // Workday / ARIA button[aria-haspopup="listbox"] dropdowns
  async function fillAriaListboxButton(btn, targetValue) {
    btn.click();
    await sleep(300);
    const optEls = queryAllDeep(document, 'ul[role="listbox"] [role="option"], [data-automation-id="promptOption"], [role="listbox"] li').filter(isVisible);
    const opts = optEls.map((el, idx) => ({ label: (el.textContent || "").trim(), value: "", idx, el }));
    const hit = matchOption(targetValue, opts);
    if (hit && hit.el) {
      hit.el.click();
      await sleep(120);
      return { ok: true, method: "aria_listbox", selected: hit.label };
    }
    document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    return { ok: false, error: `No matching listbox option for '${targetValue}'` };
  }

  // DataTransfer + DragEvent('drop') PDF file attachment
  function base64ToFile(pdfObj) {
    const bin = atob(pdfObj.base64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new File([bytes], pdfObj.filename, { type: "application/pdf", lastModified: Date.now() });
  }

  async function attachFileToInput(fileInput, pdfObj) {
    try {
      const file = base64ToFile(pdfObj);
      const dt = new DataTransfer();
      dt.items.add(file);
      fileInput.files = dt.files;
      fileInput.dispatchEvent(new Event("input", { bubbles: true }));
      fileInput.dispatchEvent(new Event("change", { bubbles: true }));

      // Also dispatch synthetic drop on any Workday/Ashby/Greenhouse dropzone wrapper
      const dropzone = fileInput.closest('[data-automation-id*="drop-zone"], [class*="dropzone"], [class*="Dropzone"], [class*="upload"]');
      if (dropzone) {
        try {
          dropzone.dispatchEvent(new DragEvent("drop", { bubbles: true, cancelable: true, dataTransfer: dt }));
        } catch {}
      }
      await sleep(250);
      const attached = fileInput.files && fileInput.files.length > 0 && fileInput.files[0].name === pdfObj.filename;
      return attached ? { ok: true, filename: pdfObj.filename } : { ok: false, error: "Browser file input did not retain attached FileList" };
    } catch (e) {
      return { ok: false, error: String(e) };
    }
  }

  function highlightGate(el, color, title) {
    try {
      el.style.outline = `2px solid ${color}`;
      el.style.outlineOffset = "2px";
      if (title && !el.title) el.title = title;
    } catch {}
  }

  // ---------------- Floating Cyberpunk Status HUD (Top Frame, Closed Shadow DOM) ----------------
  let hudHost = null;
  let hudShadow = null;
  let hudEl = null;
  let activeRunId = 0;
  let isRunning = false;
  let lateHealTimer = null;
  let pendingPreviewResolver = null;
  const userEditedEls = new WeakSet();

  function cancelPendingPreview() {
    if (typeof pendingPreviewResolver === "function") {
      const fn = pendingPreviewResolver;
      pendingPreviewResolver = null;
      fn({ selected: new Set(), cancelled: true });
    }
  }

  function ensureHud() {
    if (window !== window.top) return null;
    if (hudHost && document.body && document.body.contains(hudHost) && hudEl) return hudEl;
    hudHost = document.createElement("div");
    hudHost.id = "njc-autofill-hud-host";
    Object.assign(hudHost.style, {
      position: "fixed",
      bottom: "16px",
      right: "16px",
      zIndex: "2147483647",
      all: "initial",
    });
    hudHost.style.position = "fixed";
    hudHost.style.bottom = "16px";
    hudHost.style.right = "16px";
    hudHost.style.zIndex = "2147483647";
    // Closed ShadowRoot prevents page scripts from reading JCC URLs, preview values, op hints, or clicking HUD buttons!
    hudShadow = hudHost.attachShadow({ mode: "closed" });
    hudEl = document.createElement("div");
    hudEl.id = "njc-autofill-hud";
    Object.assign(hudEl.style, {
      width: "min(360px, calc(100vw - 32px))",
      boxSizing: "border-box",
      overflowWrap: "anywhere",
      maxHeight: "75vh",
      overflowY: "auto",
      background: "#0a0f18",
      color: "#e2e8f0",
      border: "1px solid #00f0b5",
      borderRadius: "10px",
      boxShadow: "0 12px 36px rgba(0, 0, 0, 0.72)",
      fontFamily: "'JetBrains Mono', ui-monospace, Menlo, monospace",
      fontSize: "12px",
      lineHeight: "1.45",
      padding: "12px 14px",
      boxSizing: "border-box",
    });
    hudShadow.appendChild(hudEl);
    document.body.appendChild(hudHost);
    return hudEl;
  }

  function escHtml(s) {
    return String(s || "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  }

  let extPrefsCache = { previewBeforeTyping: false, wizardAutoAdvance: true };

  function renderHud(state) {
    const el = ensureHud();
    if (!el) return;
    const borderColor = state.status === "error" ? "#ff4d6d" : state.status === "warn" ? "#f59e0b" : "#00f0b5";
    el.style.borderColor = borderColor;
    const badgeBg = state.status === "error" ? "#7f1d1d" : state.status === "warn" ? "#78350f" : "#064e3b";
    const badgeColor = state.status === "error" ? "#fecaca" : state.status === "warn" ? "#fde68a" : "#6ee7b7";

    let bodyHtml = "";
    if (state.message) {
      bodyHtml += `<div style="margin:6px 0;color:#cbd5e1">${escHtml(state.message)}</div>`;
    }
    if (state.opHint || (state.opMatches && state.opMatches.length)) {
      const matchRows = (state.opMatches || []).slice(0, 3).map((m, idx) => `
        <div style="margin-top:4px;padding-top:4px;border-top:1px solid #1e3a5f;display:flex;align-items:center;justify-content:space-between;gap:6px">
          <div style="min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap">
            <span style="color:#e0f2fe;font-weight:700">${escHtml(m.title)}</span>
            ${m.vault ? `<span style="color:#7dd3fc"> (${escHtml(m.vault)})</span>` : ""}
          </div>
          ${m.op_hint ? `<button data-njc-copy-op="${idx}" style="background:#0ea5e9;color:#051019;border:none;border-radius:4px;padding:2px 6px;font-weight:700;cursor:pointer;font-size:10px;flex-shrink:0">Copy op</button>` : ""}
        </div>`).join("");
      bodyHtml += `<div style="margin:6px 0;padding:6px 8px;background:#111c2d;border:1px solid #38bdf8;border-radius:6px;color:#bae6fd">
        <div><b>1Password:</b> ${escHtml(state.opHint || "Unlock locally with 1Password")}</div>
        ${matchRows}
      </div>`;
    }
    if (state.uploaded && state.uploaded.length) {
      bodyHtml += `<div style="margin:6px 0;color:#6ee7b7"><b>Attached:</b> ${state.uploaded.map((u) => escHtml(u.file)).join(" · ")}</div>`;
    }
    if (state.summary) {
      bodyHtml += `<div style="margin:6px 0;color:#94a3b8">${escHtml(state.summary)}</div>`;
    }
    if (state.previewItems && state.previewItems.length) {
      bodyHtml += `<div style="margin:8px 0;padding:8px;background:#0f172a;border:1px solid #38bdf8;border-radius:6px">
        <div style="color:#7dd3fc;font-weight:700;margin-bottom:4px">PREVIEW BEFORE TYPING (${state.previewItems.length} fields)</div>
        <div style="color:#94a3b8;font-size:10px;margin-bottom:6px">Uncheck any row to skip. Flagged AI/fuzzy rows start unchecked.</div>
        <div style="max-height:220px;overflow-y:auto;display:flex;flex-direction:column;gap:5px">
          ${state.previewItems.map((p, idx) => `
            <label style="display:flex;align-items:flex-start;gap:6px;padding:4px 6px;border-radius:4px;background:${p.flagged ? "#261a08" : "#111827"};border:1px solid ${p.flagged ? "#f59e0b" : "#1e293b"};cursor:pointer">
              <input type="checkbox" data-njc-preview-idx="${idx}" ${p.checked ? "checked" : ""} style="margin-top:2px" />
              <div style="min-width:0;flex:1">
                <div style="display:flex;flex-wrap:wrap;gap:4px;align-items:center">
                  <span style="color:#e2e8f0;font-weight:700">${escHtml(p.label)}</span>
                  <span style="padding:1px 4px;border-radius:3px;background:#1e293b;color:${p.flagged ? "#fcd34d" : "#6ee7b7"};font-size:10px">${escHtml(p.source)}</span>
                  ${p.flagReason ? `<span style="color:#fbbf24;font-size:10px">⚠ ${escHtml(p.flagReason)}</span>` : ""}
                </div>
                <div style="color:#94a3b8;font-size:11px;white-space:pre-wrap;word-break:break-word;margin-top:2px">${escHtml(String(p.value || "").slice(0, 220))}${String(p.value || "").length > 220 ? "…" : ""}</div>
              </div>
            </label>`).join("")}
        </div>
        <div style="display:flex;gap:6px;margin-top:8px">
          <button id="njc-btn-apply-preview" style="flex:1;background:#00f0b5;color:#051019;border:none;border-radius:6px;padding:6px 10px;font-weight:800;cursor:pointer">Apply Selected Fields</button>
          <button id="njc-btn-cancel-preview" style="background:#1e293b;color:#cbd5e1;border:1px solid #334155;border-radius:6px;padding:6px 8px;cursor:pointer">Skip Typing</button>
        </div>
      </div>`;
    }
    if (state.reasons && state.reasons.length) {
      bodyHtml += `<div style="margin:8px 0;padding:8px;background:#2a0f18;border:1px solid #ff4d6d;border-radius:6px">
        <div style="color:#fda4af;font-weight:700;margin-bottom:4px">HAND FILL NEEDED (${state.reasons.length})</div>
        <ul style="margin:0;padding-left:16px;color:#fecdd3">${state.reasons.slice(0, 8).map((r) => `<li>${escHtml(r)}</li>`).join("")}</ul>
      </div>`;
    }
    if (state.humanGates && state.humanGates.length) {
      bodyHtml += `<div style="margin:8px 0;padding:8px;background:#261a08;border:1px solid #f59e0b;border-radius:6px">
        <div style="color:#fcd34d;font-weight:700;margin-bottom:4px">YOUR REVIEW & CONSENT (${state.humanGates.length})</div>
        <ul style="margin:0;padding-left:16px;color:#fde68a">${state.humanGates.slice(0, 6).map((g) => `<li>${escHtml(g.label)}</li>`).join("")}</ul>
      </div>`;
    }
    if (state.unmatched && state.unmatched.length) {
      bodyHtml += `<div style="margin:8px 0;padding:8px;background:#1e1b2e;border:1px solid #a78bfa;border-radius:6px">
        <div style="color:#ddd6fe;font-weight:700;margin-bottom:4px">UNMATCHED REQUIRED FIELDS</div>
        ${state.unmatched.slice(0, 5).map((u, idx) => `
          <div style="margin-top:4px;display:flex;gap:4px;align-items:center">
            <input data-njc-fact-q="${escHtml(u.label)}" id="njc-fq-${idx}" placeholder="${escHtml(u.label)}" style="flex:1;background:#0f172a;color:#e2e8f0;border:1px solid #475569;border-radius:4px;padding:3px 6px;font-size:11px" />
            <button data-njc-save-fact="${idx}" style="background:#00f0b5;color:#051019;border:none;border-radius:4px;padding:3px 6px;font-weight:700;cursor:pointer;font-size:11px">Save</button>
          </div>`).join("")}
      </div>`;
    }

    el.innerHTML = `
      <div style="display:flex;align-items:center;justify-content:space-between;gap:8px;border-bottom:1px solid #1e293b;padding-bottom:6px">
        <div>
          <span style="font-weight:800;color:#00f0b5">NJC AUTOFILL</span>
          ${state.ref ? `<span style="margin-left:6px;color:#94a3b8">${escHtml(state.ref)}</span>` : ""}
        </div>
        <span style="padding:2px 6px;border-radius:4px;background:${badgeBg};color:${badgeColor};font-weight:700;font-size:10px">${escHtml(state.badge || "READY")}</span>
      </div>
      ${bodyHtml}
      <div style="display:flex;flex-wrap:wrap;gap:10px;margin-top:8px;padding-top:6px;border-top:1px solid #1e293b;font-size:10px;color:#94a3b8">
        <label style="display:flex;align-items:center;gap:4px;cursor:pointer">
          <input type="checkbox" id="njc-pref-preview" ${extPrefsCache.previewBeforeTyping ? "checked" : ""} />
          <span>Preview before typing</span>
        </label>
        <label style="display:flex;align-items:center;gap:4px;cursor:pointer">
          <input type="checkbox" id="njc-pref-wizard" ${extPrefsCache.wizardAutoAdvance ? "checked" : ""} />
          <span>Wizard Next (stops at Review)</span>
        </label>
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:6px;margin-top:8px">
        <button id="njc-btn-rerun" ${isRunning ? "disabled" : ""} style="flex:1;background:#00f0b5;color:#051019;border:none;border-radius:6px;padding:6px 10px;font-weight:800;cursor:${isRunning ? "wait" : "pointer"};opacity:${isRunning ? "0.6" : "1"}">${isRunning ? "Running…" : "Autofill This Page"}</button>
        ${state.jccJobUrl ? `<a href="${escHtml(state.jccJobUrl)}" target="_blank" rel="noopener noreferrer" style="background:#1e293b;color:#e2e8f0;text-decoration:none;border:1px solid #334155;border-radius:6px;padding:6px 8px">Open JCC ↗</a>` : ""}
        <button id="njc-btn-close" style="background:transparent;color:#94a3b8;border:1px solid #334155;border-radius:6px;padding:6px 8px;cursor:pointer">✕</button>
      </div>
    `;

    el.querySelector("#njc-btn-close")?.addEventListener("click", (ev) => {
      if (!ev.isTrusted) return;
      cancelPendingPreview();
      if (hudHost) hudHost.remove();
      hudHost = null;
      hudShadow = null;
      hudEl = null;
    });
    el.querySelector("#njc-btn-rerun")?.addEventListener("click", (ev) => {
      if (!ev.isTrusted || isRunning) return;
      if (activeContext) runAutofill(activeContext.ref, activeContext.serverUrl, { prepareIfMissing: false });
    });
    el.querySelector("#njc-pref-preview")?.addEventListener("change", async (ev) => {
      if (!ev.isTrusted) return;
      const checked = Boolean(ev.target && ev.target.checked);
      extPrefsCache.previewBeforeTyping = checked;
      await sendBg({ type: "SET_EXT_PREFS", prefs: { previewBeforeTyping: checked } });
    });
    el.querySelector("#njc-pref-wizard")?.addEventListener("change", async (ev) => {
      if (!ev.isTrusted) return;
      const checked = Boolean(ev.target && ev.target.checked);
      extPrefsCache.wizardAutoAdvance = checked;
      await sendBg({ type: "SET_EXT_PREFS", prefs: { wizardAutoAdvance: checked } });
    });
    el.querySelectorAll("[data-njc-copy-op]").forEach((btn) => {
      btn.addEventListener("click", async (ev) => {
        if (!ev.isTrusted) return;
        const idx = Number(btn.getAttribute("data-njc-copy-op"));
        const m = (state.opMatches || [])[idx];
        if (!m || !m.op_hint) return;
        try {
          await navigator.clipboard.writeText(m.op_hint);
          btn.textContent = "Copied ✓";
          setTimeout(() => { btn.textContent = "Copy op"; }, 1400);
        } catch {
          btn.textContent = "Copy err";
        }
      });
    });
    el.querySelectorAll("[data-njc-save-fact]").forEach((btn) => {
      btn.addEventListener("click", async (ev) => {
        if (!ev.isTrusted) return;
        const idx = btn.getAttribute("data-njc-save-fact");
        const inp = el.querySelector(`#njc-fq-${idx}`);
        const q = inp?.getAttribute("data-njc-fact-q");
        const a = (inp?.value || "").trim();
        if (!q || !a || !activeContext) return;
        btn.textContent = "…";
        const r = await sendBg({ type: "SAVE_CONFIRMED_FACT", serverUrl: activeContext.serverUrl, q, a });
        btn.textContent = r.ok ? "Saved ✓" : "Err";
        if (r.ok) {
          await sleep(300);
          runAutofill(activeContext.ref, activeContext.serverUrl, { prepareIfMissing: false });
        }
      });
    });
    if (typeof state.onPreviewApply === "function") {
      el.querySelector("#njc-btn-apply-preview")?.addEventListener("click", (ev) => {
        if (!ev.isTrusted) return;
        const selected = new Set();
        el.querySelectorAll("[data-njc-preview-idx]").forEach((cb) => {
          if (cb.checked) selected.add(Number(cb.getAttribute("data-njc-preview-idx")));
        });
        state.onPreviewApply({ selected, cancelled: false });
      });
      el.querySelector("#njc-btn-cancel-preview")?.addEventListener("click", (ev) => {
        if (!ev.isTrusted) return;
        state.onPreviewApply({ selected: new Set(), cancelled: true });
      });
    }
  }

  function isExcludedChromeEl(el) {
    return Boolean(
      el.closest("#njc-autofill-hud-host, #njc-autofill-hud, nav, header, footer, [role='navigation'], [id*='cookie' i], [class*='cookie' i], [id*='onetrust' i], [class*='consent-banner' i]")
    );
  }

  // Feature 2.7: Collect live DOM question schema LABELS ONLY (zero typed values, skips nav/footer/passwords/hidden/secrets)
  function collectDomQuestionSchema(root) {
    const out = [];
    const seen = new Set();
    const pushQ = (q) => {
      const lab = cleanLabel(q.label);
      const nm = String(q.name || "").trim();
      if (!lab && !nm) return;
      if (SECRET_LABEL_RE.test(lab) || SECRET_LABEL_RE.test(nm)) return;
      const key = `${nm.toLowerCase()}||${norm(lab)}`;
      if (seen.has(key)) return;
      seen.add(key);
      out.push({
        label: lab || nm,
        name: nm,
        type: q.type || "input_text",
        required: Boolean(q.required),
        options: Array.isArray(q.options) ? q.options.slice(0, 50) : [],
      });
    };

    for (const fi of queryAllDeep(root, 'input[type="file"]')) {
      if (isExcludedChromeEl(fi)) continue;
      pushQ({ label: getFieldLabel(fi), name: fi.getAttribute("name") || fi.id || "", type: "input_file", required: isFieldRequired(fi) });
    }
    for (const el of queryAllDeep(
      root,
      'input:not([type="hidden"]):not([type="file"]):not([type="submit"]):not([type="button"]):not([type="reset"]):not([type="image"]):not([type="checkbox"]):not([type="radio"]):not([type="password"]):not([type="search"]), textarea'
    ).filter((e) => isVisible(e) && !isExcludedChromeEl(e))) {
      const tag = el.tagName.toLowerCase();
      const itype = tag === "textarea" ? "textarea" : (el.getAttribute("type") || "text").toLowerCase();
      pushQ({ label: getFieldLabel(el), name: el.getAttribute("name") || el.id || "", type: itype === "textarea" ? "textarea" : "input_text", required: isFieldRequired(el) });
    }
    for (const sel of queryAllDeep(root, "select").filter((e) => isVisible(e) && !isExcludedChromeEl(e))) {
      const opts = Array.from(sel.options)
        .map((o) => o.text.trim())
        .filter((t) => t && !/^(select|choose|please\s+select)/i.test(t));
      pushQ({ label: getFieldLabel(sel), name: sel.getAttribute("name") || sel.id || "", type: "select", required: isFieldRequired(sel), options: opts });
    }
    for (const btn of queryAllDeep(root, 'button[aria-haspopup="listbox"]').filter((e) => isVisible(e) && !isExcludedChromeEl(e))) {
      pushQ({ label: getFieldLabel(btn), name: btn.getAttribute("data-automation-id") || btn.id || "", type: "select", required: isFieldRequired(btn) });
    }
    const rGroups = new Map();
    for (const r of queryAllDeep(root, 'input[type="radio"]')) {
      if (isExcludedChromeEl(r)) continue;
      const rVis = isVisible(r) || (r.closest("label") && isVisible(r.closest("label")));
      if (!rVis) continue;
      const gn = r.getAttribute("name") || getFieldLabel(r);
      if (!gn) continue;
      if (!rGroups.has(gn)) rGroups.set(gn, []);
      rGroups.get(gn).push(r);
    }
    for (const [gn, radios] of rGroups.entries()) {
      const wrap = radios[0].closest("fieldset, .field, .application-question, .ashby-application-form-field-entry, [role='radiogroup']");
      const ql = cleanLabel(wrap?.querySelector("legend, .ashby-application-form-question-title, label")?.textContent || gn);
      const opts = radios.map((r) => getFieldLabel(r) || r.value).filter(Boolean);
      pushQ({ label: ql, name: gn, type: "radio", required: radios.some(isFieldRequired), options: opts });
    }
    return out.slice(0, 120);
  }

  // Feature 2.1: Bounded multi-step wizard helpers (HARD DENY on Submit/Apply/Send/Consent/Login!)
  function buttonMetaBlob(btn) {
    return [
      btn.textContent || "",
      btn.getAttribute("aria-label") || "",
      btn.getAttribute("title") || "",
      btn.getAttribute("name") || "",
      btn.id || "",
      btn.getAttribute("value") || "",
      btn.getAttribute("data-automation-id") || "",
    ].join(" ");
  }

  function findSafeNextButton(root) {
    const candidates = queryAllDeep(root, 'button, a[role="button"], input[type="button"]').filter(isVisible);
    for (const btn of candidates) {
      if (btn.disabled || btn.getAttribute("aria-disabled") === "true") continue;
      if (isExcludedChromeEl(btn)) continue;
      const tag = btn.tagName.toLowerCase();
      // Never click a native submit input!
      if (tag === "input" && (btn.getAttribute("type") || "").toLowerCase() === "submit") continue;
      const label = (btn.innerText || btn.textContent || btn.getAttribute("aria-label") || btn.value || "").replace(/\s+/g, " ").trim();
      const meta = buttonMetaBlob(btn);
      if (NEVER_CLICK_DENY_RE.test(meta) || NEVER_CLICK_DENY_RE.test(label)) continue;
      // ALWAYS require the visible button label itself to match the strict Next/Continue allowlist!
      if (!NEXT_STEP_ALLOW_RE.test(label)) continue;
      // Default <button> inside a <form> has type === "submit": only allow it inside known multi-step wizard footers!
      const aid = (btn.getAttribute("data-automation-id") || "").toLowerCase();
      const isKnownWizardFooter =
        aid === "bottom-navigation-next-button" ||
        aid === "pagefooter-nextbutton" ||
        Boolean(btn.closest('.jobs-easy-apply-modal, [data-automation-id="bottom-navigation"], [data-automation-id*="pageFooter"]'));
      if (tag === "button" && String(btn.type || "").toLowerCase() === "submit" && !isKnownWizardFooter) {
        continue;
      }
      return btn;
    }
    return null;
  }

  function isReviewOrSubmitStep(root) {
    const submitBtn = queryAllDeep(root, 'button, input[type="submit"]').find((b) => {
      if (!isVisible(b) || isExcludedChromeEl(b)) return false;
      const t = (b.innerText || b.textContent || b.value || "").replace(/\s+/g, " ").trim();
      const aid = (b.getAttribute("data-automation-id") || "").toLowerCase();
      return /\b(submit(\s+application)?|send\s+application|complete\s+application|apply\s+now)\b/i.test(t) || aid.includes("submit");
    });
    if (submitBtn) return true;
    const headings = queryAllDeep(root, "h1, h2, h3").filter(isVisible).map((h) => (h.textContent || "").trim()).join(" ");
    if (/\breview(\s+your)?\s+application\b/i.test(headings) && !findSafeNextButton(root)) return true;
    return false;
  }

  function domStepSignature(root) {
    const labels = queryAllDeep(root, "input, textarea, select")
      .filter((e) => isVisible(e) && !isExcludedChromeEl(e))
      .slice(0, 30)
      .map((el) => `${el.tagName}:${el.getAttribute("name") || el.id || getFieldLabel(el)}`);
    return `${window.location.href}||${labels.join("|")}`;
  }

  function waitForPreviewDecision(hudState) {
    if (window !== window.top) {
      // Subframes cannot render HUD: NEVER silently type flagged/fuzzy/AI rows; only apply clean verified rows when previewBeforeTyping is off!
      const clean = new Set();
      if (!extPrefsCache.previewBeforeTyping) {
        (hudState.previewItems || []).forEach((p, idx) => {
          if (p.checked && !p.flagged) clean.add(idx);
        });
      }
      return Promise.resolve({ selected: clean, cancelled: Boolean(extPrefsCache.previewBeforeTyping) });
    }
    cancelPendingPreview();
    return new Promise((resolve) => {
      pendingPreviewResolver = resolve;
      renderHud({
        ...hudState,
        onPreviewApply: (decision) => {
          pendingPreviewResolver = null;
          resolve(decision);
        },
      });
    });
  }

  let activeContext = null;

  async function runAutofill(ref, serverUrl, opts = {}) {
    const myRunId = ++activeRunId;
    isRunning = true;
    cancelPendingPreview();
    if (lateHealTimer) {
      clearTimeout(lateHealTimer);
      lateHealTimer = null;
    }
    try {
      return await _runAutofillInner(myRunId, ref, serverUrl, opts);
    } finally {
      if (myRunId === activeRunId) {
        isRunning = false;
        // The final HUD is rendered while the promise is still running.
        const retry = hudEl?.querySelector("#njc-btn-rerun");
        if (retry) {
          retry.disabled = false;
          retry.textContent = "Autofill This Page";
          retry.style.cursor = "pointer";
          retry.style.opacity = "1";
        }
      }
    }
  }

  async function _runAutofillInner(myRunId, ref, serverUrl, opts = {}) {
    activeContext = { ref, serverUrl };
    const ats = detectATS();
    const jccJobUrl = serverUrl ? `${serverUrl.replace(/\/+$/, "")}/job?ref=${encodeURIComponent(ref)}` : "";

    const prefResp = await sendBg({ type: "GET_EXT_PREFS" });
    if (prefResp && prefResp.ok && prefResp.prefs) {
      extPrefsCache = Object.assign({}, extPrefsCache, prefResp.prefs);
    }

    renderHud({
      ref,
      status: "ok",
      badge: "PREPARING",
      message: `Fetching tailored CV, Cover Letter & packet from ${serverUrl} (${ats})…`,
      jccJobUrl,
    });

    const bundle = await sendBg({
      type: "FETCH_PACKET_AND_FILES",
      ref,
      serverUrl,
      prepareIfMissing: opts.prepareIfMissing !== false,
    });

    if (!bundle || !bundle.ok) {
      const err = (bundle && bundle.error) || "Could not reach NixNet Job Command server.";
      renderHud({
        ref,
        status: "error",
        badge: "SERVER ERROR",
        reasons: [err],
        jccJobUrl,
      });
      return { ok: false, error: err };
    }

    const { packet, resumePdf, coverPdf, fileErrors, opInfo } = bundle;
    const opMatches = (opInfo && opInfo.portal_logins && Array.isArray(opInfo.portal_logins.matches)) ? opInfo.portal_logins.matches : [];
    const opHint = opInfo && opInfo.identity
      ? `Identity: ${opInfo.identity} (vault: ${opInfo.vault || "Identity"})${opMatches.length ? ` · ${opMatches.length} saved login(s)` : ""}`
      : packet.onepassword_identity
        ? `Identity: ${packet.onepassword_identity}`
        : "";

    // Ashby overview -> click Application tab automatically before filling!
    if (ats === "Ashby" && !window.location.pathname.endsWith("/application")) {
      const appBtn = document.querySelector('a[href$="/application"], button[aria-controls*="application"]');
      if (appBtn && isVisible(appBtn)) {
        appBtn.click();
        await sleep(1600);
      }
    }

    const filled = [];
    const uploaded = [];
    const failed = [];
    const skipped = [];
    const unmatchedRequired = [];
    const humanGates = [];
    const pendingAiSkipped = [];
    let resumeUploaded = false;
    let coverUploaded = false;
    let wizardStepsWalked = 0;

    for (const fe of fileErrors || []) {
      failed.push({ label: "PDF fetch", error: fe });
    }

    const maxSteps = extPrefsCache.wizardAutoAdvance ? MAX_WIZARD_STEPS : 1;
    const syncedStepSigs = new Set();
    const visitedStepSigs = new Set();

    for (let step = 1; step <= maxSteps; step++) {
      if (myRunId !== activeRunId) return { ok: false, cancelled: true };
      wizardStepsWalked = step;
      const root = getFormRoot(ats);
      const curStepSig = domStepSignature(root);
      visitedStepSigs.add(curStepSig);
      const blockers = detectBlockers(root);
      if (blockers.length) {
        const report = {
          ok: false,
          ats,
          wizard_steps: wizardStepsWalked,
          url: window.location.href,
          blockers,
          filled,
          uploaded,
          failed,
          unmatched_required: unmatchedRequired,
          pending_ai_skipped: pendingAiSkipped,
          human_gates: humanGates.length ? humanGates : (packet.human_gates || []),
        };
        await sendBg({ type: "REPORT_FILL_OUTCOME", ref, serverUrl, report });
        renderHud({
          ref,
          status: "error",
          badge: blockers[0].kind.toUpperCase(),
          opHint,
          opMatches,
          uploaded,
          reasons: blockers.map((b) => b.detail),
          jccJobUrl,
        });
        return report;
      }

      const stepFailedStart = failed.length;
      const stepUnmatchedStart = unmatchedRequired.length;
      const stepGatesStart = humanGates.length;
      const stepPendingAiStart = pendingAiSkipped.length;

      // STEP 1: Attach Tailored Resume PDF & Tailored Cover Letter PDF FIRST!
      const fileInputs = queryAllDeep(root, 'input[type="file"]').filter((e) => !isExcludedChromeEl(e));
      let attachedResumeThisStep = false;
      for (const fi of fileInputs) {
        const label = getFieldLabel(fi);
        const name = fi.getAttribute("name") || fi.id || "";
        const combo = `${label} ${name}`;
        const uploadKey = combo.replace(/_/g, " ");
        if (COVER_RE.test(uploadKey)) {
          if (!coverPdf && isFieldRequired(fi)) {
            unmatchedRequired.push({ label: label || "Cover Letter", name, type: "file" });
          }
          if (coverPdf && !coverUploaded) {
            const r = await attachFileToInput(fi, coverPdf);
            if (r.ok) {
              coverUploaded = true;
              uploaded.push({ label: label || "Cover Letter", file: coverPdf.filename });
            } else {
              failed.push({ label: label || "Cover Letter", error: r.error });
            }
          }
          continue;
        }
        if (!RESUME_RE.test(uploadKey)) {
          skipped.push({ label: label || name, reason: "other_document_upload" });
          if (isFieldRequired(fi)) unmatchedRequired.push({ label: label || name || "Document", name, type: "file" });
          continue;
        }
        if (!resumeUploaded && resumePdf) {
          const r = await attachFileToInput(fi, resumePdf);
          if (r.ok) {
            resumeUploaded = true;
            attachedResumeThisStep = true;
            uploaded.push({ label: label || "Resume", file: resumePdf.filename });
          } else {
            failed.push({ label: label || "Resume", error: r.error });
          }
        }
      }

      if (attachedResumeThisStep) {
        renderHud({
          ref,
          status: "ok",
          badge: "PARSING CV",
          message: "Attached tailored CV PDF. Waiting 2s for ATS resume parser to settle before filling verified fields…",
          uploaded,
          opHint,
          opMatches,
          jccJobUrl,
        });
        await sleep(2200);
        if (myRunId !== activeRunId) return { ok: false, cancelled: true };
      }

      if (!coverUploaded && packet.cover_letter?.text) {
        const manualCl = queryAllDeep(root, "button, a").find(
          (b) => isVisible(b) && !isExcludedChromeEl(b) && /enter\s+manually|paste.*cover\s+letter/i.test(b.textContent || "") && /cover/i.test((b.closest(".field, div")?.textContent || "").slice(0, 120))
        );
        if (manualCl) {
          manualCl.click();
          await sleep(250);
        }
      }

      // Feature 2.7: Sync live DOM discovered question LABELS ONLY back to JCC (at most once per step signature!)
      const domQuestions = collectDomQuestionSchema(root);
      if (domQuestions.length && serverUrl && !syncedStepSigs.has(curStepSig)) {
        const knownLabels = new Set((packet.field_plan || []).map((fp) => norm(fp.label || "")).filter(Boolean));
        const knownNames = new Set((packet.field_plan || []).map((fp) => String(fp.name || "").trim().toLowerCase()).filter(Boolean));
        const hasNewLabels = domQuestions.some((dq) => {
          const nl = norm(dq.label);
          const nm = String(dq.name || "").trim().toLowerCase();
          return (nl && !knownLabels.has(nl)) && (!nm || !knownNames.has(nm));
        });
        if (packet.form_probe?.fill_mode === "needs_browser_probe" || (packet.field_plan || []).length === 0 || hasNewLabels) {
          syncedStepSigs.add(curStepSig);
          const syncRes = await sendBg({
            type: "SYNC_DOM_QUESTIONS",
            ref,
            ats,
            url: window.location.href,
            questions: domQuestions,
          });
          if (myRunId !== activeRunId) return { ok: false, cancelled: true };
          if (syncRes && syncRes.ok && syncRes.result && syncRes.result.packet) {
            Object.assign(packet, syncRes.result.packet);
          }
        }
      }

      // STEP 2A: Live DOM AI Pre-Scan for open-ended questions (NEVER consent/EEO/unapproved AI/ask_human/skip_optional!)
      const textControls = queryAllDeep(
        root,
        'input:not([type="hidden"]):not([type="file"]):not([type="submit"]):not([type="button"]):not([type="reset"]):not([type="image"]):not([type="checkbox"]):not([type="radio"]):not([type="password"]):not([type="search"]), textarea'
      ).filter((e) => isVisible(e) && !isExcludedChromeEl(e));

      const openEndedMissing = [];
      for (const el of textControls) {
        const label = getFieldLabel(el);
        const name = el.getAttribute("name") || el.id || "";
        const tag = el.tagName.toLowerCase();
        const itype = tag === "textarea" ? "textarea" : (el.getAttribute("type") || "text").toLowerCase();
        const isCombo =
          el.getAttribute("role") === "combobox" ||
          el.getAttribute("aria-autocomplete") === "list" ||
          /^react-select-/.test(el.id || "");
        if (!isOpenEndedCandidate(label, itype, isCombo)) continue;
        const curPlan = resolveFieldPlan(label, name, itype, packet);
        if (curPlan && ["human_consent", "skip_voluntary", "ask_human", "skip_optional", "upload", "review_ai_draft"].includes(curPlan.action)) {
          continue;
        }
        const hasStrongAnswer = Boolean(
          curPlan &&
            curPlan.value &&
            (curPlan.source === "job_answer" || curPlan.source === "ai_draft" || String(curPlan.source || "").startsWith("fact:"))
        );
        if (!hasStrongAnswer) {
          openEndedMissing.push({ label: cleanLabel(label), type: itype, required: isFieldRequired(el) });
        }
      }

      if (openEndedMissing.length && serverUrl) {
        renderHud({
          ref,
          status: "ok",
          badge: "AI DRAFTING",
          message: `Pre-scanning ${openEndedMissing.length} open-ended question${openEndedMissing.length === 1 ? "" : "s"} with grounded AI from your CV…`,
          uploaded,
          opHint,
          opMatches,
          jccJobUrl,
        });
        const aiRes = await sendBg({
          type: "DRAFT_OPEN_QUESTIONS",
          ref,
          serverUrl,
          questions: openEndedMissing,
        });
        if (myRunId !== activeRunId) return { ok: false, cancelled: true };
        if (aiRes && aiRes.ok && aiRes.result) {
          if (aiRes.result.packet) {
            Object.assign(packet, aiRes.result.packet);
          } else if (Array.isArray(aiRes.result.answers)) {
            packet.job_answers = aiRes.result.answers;
          }
        }
      }

      // STEP 2B: Dry-run build ALL planned actions for this step (Feature 2.8 Per-Field Preview Gate!)
      const stepOps = [];
      const stepUnmatched = [];
      const stepHumanGates = [];
      const stepFailed = [];

      function queuePlanOp(op) {
        const plan = op.plan;
        if (plan.action === "upload") return;
        if (plan.action === "skip_voluntary" || plan.action === "skip_optional") {
          skipped.push({ label: op.label || op.name, reason: plan.action });
          return;
        }
        if (plan.action === "human_consent") {
          if (op.highlightEl) highlightGate(op.highlightEl, "#f59e0b", "Human consent / compliance required");
          stepHumanGates.push({ kind: "consent", label: op.label || op.name });
          return;
        }
        if (plan.action === "ask_human") {
          if (op.isMissingRequired()) {
            if (op.highlightEl) highlightGate(op.highlightEl, "#a78bfa", "Missing confirmed fact");
            stepUnmatched.push({ label: op.label || op.name, name: op.name, type: op.ftype });
          } else {
            skipped.push({ label: op.label || op.name, reason: "ask_human_optional" });
          }
          return;
        }
        if (plan.action === "review_ai_draft") {
          const draftTxt = sanitizeFieldValue(plan.draft_value || "", op.label, op.name);
          const gNote = (plan.grounding_issues && plan.grounding_issues[0]) || "Flagged AI draft requires review";
          if (op.highlightEl) highlightGate(op.highlightEl, "#f59e0b", gNote);
          if (draftTxt) {
            const ruleHit = violatesRules(draftTxt, packet.rules);
            if (ruleHit) {
              stepFailed.push({ label: op.label || op.name, error: "Blocked by profile rule: " + ruleHit });
              return;
            }
            stepOps.push({
              ...op,
              value: draftTxt,
              source: "ai_draft (flagged)",
              match_kind: "ai_draft",
              ai_drafted: true,
              flagged: true,
              flagReason: gNote,
              checked: false,
              isReviewAiDraft: true,
            });
          } else {
            pendingAiSkipped.push(op.label || op.name);
          }
          return;
        }

        const cleanVal = sanitizeFieldValue(plan.value, op.label, op.name);
        if (!cleanVal) {
          if (op.isMissingRequired()) {
            if (op.highlightEl) highlightGate(op.highlightEl, "#a78bfa", "Missing confirmed fact");
            stepUnmatched.push({ label: op.label || op.name, name: op.name, type: op.ftype });
          } else {
            skipped.push({ label: op.label || op.name, reason: "unmatched_optional" });
          }
          return;
        }
        const ruleHit = violatesRules(cleanVal, packet.rules);
        if (ruleHit) {
          if (op.highlightEl) highlightGate(op.highlightEl, "#ff4d6d", "Blocked by standing profile rule: " + ruleHit);
          stepFailed.push({ label: op.label || op.name, error: "Blocked by profile rule: " + ruleHit });
          return;
        }
        const isSubOrFuzzy = plan.match_kind === "substring" || plan.match_kind === "fuzzy" || plan.match_kind === "composer";
        const isFlagged = Boolean(plan.needs_review || isSubOrFuzzy);
        const flagReason = plan.needs_review
          ? "Needs review"
          : isSubOrFuzzy
            ? `${plan.match_kind} match`
            : "";
        stepOps.push({
          ...op,
          value: cleanVal,
          source: plan.source || "packet",
          match_kind: plan.match_kind || "exact",
          ai_drafted: Boolean(plan.ai_drafted || plan.source === "ai_draft"),
          flagged: isFlagged,
          flagReason,
          // Flagged AI/substring/fuzzy rows ALWAYS start unchecked as advertised!
          checked: !isFlagged,
        });
      }

      for (const el of textControls) {
        const label = getFieldLabel(el);
        const name = el.getAttribute("name") || el.id || "";
        const tag = el.tagName.toLowerCase();
        const itype = tag === "textarea" ? "textarea" : (el.getAttribute("type") || "text").toLowerCase();
        const required = isFieldRequired(el);
        const isCombo =
          el.getAttribute("role") === "combobox" ||
          el.getAttribute("aria-autocomplete") === "list" ||
          /^react-select-/.test(el.id || "");
        queuePlanOp({
          kind: isCombo ? "combobox" : "text",
          el,
          highlightEl: el,
          label,
          name,
          ftype: itype,
          required,
          plan: resolveFieldPlan(label, name, itype, packet),
          isMissingRequired: () => required && !String(el.value || "").trim(),
        });
      }

      for (const sel of queryAllDeep(root, "select").filter((e) => isVisible(e) && !isExcludedChromeEl(e))) {
        const label = getFieldLabel(sel);
        const name = sel.getAttribute("name") || sel.id || "";
        const required = isFieldRequired(sel);
        const optTexts = Array.from(sel.options).map((o) => o.text.trim()).filter(Boolean);
        queuePlanOp({
          kind: "select",
          el: sel,
          highlightEl: sel,
          label,
          name,
          ftype: "select",
          required,
          plan: resolveFieldPlan(label, name, "select", packet, optTexts),
          isMissingRequired: () => required && !sel.value,
        });
      }

      for (const btn of queryAllDeep(root, 'button[aria-haspopup="listbox"]').filter((e) => isVisible(e) && !isExcludedChromeEl(e))) {
        const label = getFieldLabel(btn);
        const name = btn.getAttribute("data-automation-id") || btn.id || "";
        const required = isFieldRequired(btn);
        queuePlanOp({
          kind: "listbox",
          el: btn,
          highlightEl: btn,
          label,
          name,
          ftype: "listbox",
          required,
          plan: resolveFieldPlan(label, name, "select", packet),
          isMissingRequired: () => required && /^(select|choose|--\s*select|\s*)$/i.test((btn.textContent || "").trim()),
        });
      }

      const radioGroups = new Map();
      for (const r of queryAllDeep(root, 'input[type="radio"]')) {
        if (isExcludedChromeEl(r)) continue;
        const rVis = isVisible(r) || (r.closest("label") && isVisible(r.closest("label")));
        if (!rVis) continue;
        const gname = r.getAttribute("name") || getFieldLabel(r);
        if (!gname) continue;
        if (!radioGroups.has(gname)) radioGroups.set(gname, []);
        radioGroups.get(gname).push(r);
      }
      for (const [gname, radios] of radioGroups.entries()) {
        const wrap = radios[0].closest("fieldset, .field, .application-question, .ashby-application-form-field-entry, [role='radiogroup']");
        const qLabel = cleanLabel(wrap?.querySelector("legend, .ashby-application-form-question-title, label")?.textContent || gname);
        const req = radios.some(isFieldRequired);
        const optTexts = radios.map((r) => getFieldLabel(r) || r.value).filter(Boolean);
        queuePlanOp({
          kind: "radio",
          radios,
          highlightEl: wrap || radios[0],
          label: qLabel,
          name: gname,
          ftype: "radio",
          required: req,
          plan: resolveFieldPlan(qLabel, gname, "radio", packet, optTexts),
          isMissingRequired: () => req && !radios.some((r) => r.checked),
        });
      }

      for (const entry of queryAllDeep(root, ".ashby-application-form-field-entry")) {
        if (isExcludedChromeEl(entry)) continue;
        const btns = Array.from(entry.querySelectorAll('button[type="button"]')).filter(isVisible);
        if (btns.length !== 2) continue;
        const texts = btns.map((b) => norm(b.textContent));
        if (!(texts.includes("yes") && texts.includes("no"))) continue;
        const qLabel = cleanLabel(entry.querySelector(".ashby-application-form-question-title, label")?.textContent || "");
        const req = Boolean(entry.querySelector('[class*="_required_"]'));
        queuePlanOp({
          kind: "ashby_toggle",
          btns,
          texts,
          highlightEl: entry,
          label: qLabel,
          name: "",
          ftype: "boolean",
          required: req,
          plan: resolveFieldPlan(qLabel, "", "boolean", packet),
          isMissingRequired: () => req,
        });
      }

      // Highlight human consent checkboxes — scan native (including sr-only/opacity:0 with visible label) AND ARIA [role="checkbox"] AND server field_plan!
      const seenConsent = new Set();
      for (const cb of queryAllDeep(root, 'input[type="checkbox"], [role="checkbox"]')) {
        if (isExcludedChromeEl(cb)) continue;
        const wrapLbl = cb.closest("label");
        if (!isVisible(cb) && !(wrapLbl && isVisible(wrapLbl))) continue;
        const label = getFieldLabel(cb);
        const name = cb.getAttribute("name") || cb.id || "";
        const fpMatch = (packet.field_plan || []).find((fp) => fp.action === "human_consent" && (
          (name && fp.name && fp.name.toLowerCase() === name.toLowerCase()) ||
          (label && fp.label && norm(fp.label) === norm(label))
        ));
        if (CONSENT_RE.test(label) || CONSENT_RE.test(name) || fpMatch) {
          const ck = norm(label || name);
          if (ck && seenConsent.has(ck)) continue;
          if (ck) seenConsent.add(ck);
          highlightGate(wrapLbl || cb, "#f59e0b", "Consent checkbox — candidate must review & check");
          stepHumanGates.push({ kind: "consent", label: label || name });
        }
      }

      stepFailed.forEach((f) => failed.push(f));
      stepUnmatched.forEach((u) => unmatchedRequired.push(u));
      stepHumanGates.forEach((g) => humanGates.push(g));

      // Feature 2.8: Pause for interactive Preview Checklist if user enabled it OR any row is flagged (AI/fuzzy)
      let approvedIndices = new Set(stepOps.map((_, idx) => idx));
      let userSkippedPreview = false;
      const hasFlagged = stepOps.some((o) => o.flagged);
      if (stepOps.length && (extPrefsCache.previewBeforeTyping || hasFlagged)) {
        const decision = await waitForPreviewDecision({
          ref,
          status: hasFlagged ? "warn" : "ok",
          badge: `STEP ${step} PREVIEW`,
          message: hasFlagged
            ? "Flagged AI/fuzzy draft detected. Review checked fields before typing."
            : "Review planned fields below, then click Apply Selected Fields.",
          opHint,
          opMatches,
          uploaded,
          previewItems: stepOps.map((o) => ({
            label: o.label || o.name,
            source: o.source,
            value: o.value,
            flagged: o.flagged,
            flagReason: o.flagReason,
            checked: o.checked,
          })),
          jccJobUrl,
        });
        if (myRunId !== activeRunId) return { ok: false, cancelled: true };
        approvedIndices = decision && decision.selected instanceof Set ? decision.selected : new Set();
        userSkippedPreview = Boolean(decision && decision.cancelled);
      }

      // STEP 3: Execute ONLY approved operations for this step
      const filledElements = [];
      for (let idx = 0; idx < stepOps.length; idx++) {
        const op = stepOps[idx];
        const fillMeta = {
          ai_drafted: Boolean(op.ai_drafted || op.isReviewAiDraft),
          flagged: Boolean(op.flagged),
          match_kind: op.match_kind || "exact",
        };
        if (!approvedIndices.has(idx)) {
          skipped.push({ label: op.label || op.name, reason: op.isReviewAiDraft ? "unapproved_ai_draft" : "unchecked_in_preview" });
          if (op.isReviewAiDraft) {
            pendingAiSkipped.push(op.label || op.name);
          } else if (op.required && op.isMissingRequired()) {
            unmatchedRequired.push({ label: op.label || op.name, name: op.name, type: op.ftype });
          }
          continue;
        }
        if (op.kind === "combobox") {
          const res = await fillCombobox(op.el, op.value);
          if (res.ok) {
            filled.push({ label: op.label || op.name, source: op.source, method: res.method, value: res.selected, verified: true, ...fillMeta });
          } else {
            highlightGate(op.el, "#ff4d6d", res.error);
            failed.push({ label: op.label || op.name, error: res.error });
          }
        } else if (op.kind === "text") {
          const res = await setTextInputSafe(op.el, op.value);
          if (res.ok) {
            const entry = { label: op.label || op.name, source: op.source, method: res.method, verified: true, ...fillMeta };
            filled.push(entry);
            filledElements.push({ el: op.el, expected: op.value, inputType: op.ftype, label: op.label || op.name, reportEntry: entry });
            op.el.addEventListener("input", (ev) => {
              if (ev.isTrusted) userEditedEls.add(op.el);
            }, { once: true });
            if (op.ai_drafted || op.isReviewAiDraft) {
              highlightGate(op.el, "#38bdf8", "AI drafted from your CV — review before Submit");
            }
          } else {
            highlightGate(op.el, "#ff4d6d", res.error);
            failed.push({ label: op.label || op.name, error: res.error });
          }
        } else if (op.kind === "select") {
          const opts = Array.from(op.el.options).map((o) => ({ label: o.text.trim(), value: o.value }));
          const hit = matchOption(op.value, opts);
          if (hit) {
            op.el.value = hit.value;
            op.el.dispatchEvent(new Event("input", { bubbles: true }));
            op.el.dispatchEvent(new Event("change", { bubbles: true }));
            filled.push({ label: op.label || op.name, source: op.source, method: "select", value: hit.label, verified: true, ...fillMeta });
          } else if (op.required) {
            highlightGate(op.el, "#ff4d6d", "Dropdown option did not match cleanly");
            failed.push({ label: op.label || op.name, error: `No option matched '${op.value}'` });
          }
        } else if (op.kind === "listbox") {
          const res = await fillAriaListboxButton(op.el, op.value);
          if (res.ok) filled.push({ label: op.label || op.name, source: op.source, method: res.method, value: res.selected, verified: true, ...fillMeta });
          else if (op.required) failed.push({ label: op.label || op.name, error: res.error });
        } else if (op.kind === "radio") {
          const opts = op.radios.map((r) => ({ label: getFieldLabel(r) || r.value, value: r.value, el: r }));
          const hit = matchOption(op.value, opts);
          if (hit && hit.el) {
            hit.el.click();
            hit.el.dispatchEvent(new Event("change", { bubbles: true }));
            filled.push({ label: op.label || op.name, source: op.source, method: "radio", value: hit.label, verified: true, ...fillMeta });
          } else if (op.required) {
            failed.push({ label: op.label || op.name, error: `No radio matched '${op.value}'` });
          }
        } else if (op.kind === "ashby_toggle") {
          const wantYes = /^(yes|true|i am|authorized)\b/i.test(String(op.value));
          const wantNo = /^(no|false|never|none|not)\b/i.test(String(op.value));
          const targetBtn = wantYes ? op.btns[op.texts.indexOf("yes")] : wantNo ? op.btns[op.texts.indexOf("no")] : null;
          if (targetBtn) {
            targetBtn.click();
            filled.push({ label: op.label, source: op.source, method: "ashby_toggle", value: wantYes ? "Yes" : "No", verified: true, ...fillMeta });
          } else if (op.required) {
            highlightGate(op.highlightEl || op.btns[0], "#ff4d6d", `Yes/No toggle did not match '${op.value}'`);
            failed.push({ label: op.label, error: `Yes/No toggle did not match '${op.value}'` });
          }
        }
      }

      // STEP 4: Final full-form readback audit + auto-heal
      await sleep(300);
      if (myRunId !== activeRunId) return { ok: false, cancelled: true };
      let stepReadbackFailed = false;
      for (const item of filledElements) {
        const actual = normalizeForCompare(item.el.value, item.inputType);
        const exp = normalizeForCompare(item.expected, item.inputType);
        if (actual !== exp) {
          const retry = await setTextInputSafe(item.el, item.expected);
          if (!retry.ok) {
            item.reportEntry.verified = false;
            stepReadbackFailed = true;
            highlightGate(item.el, "#ff4d6d", "Field reverted after blur");
            failed.push({ label: item.label, error: "Reverted after blur on final readback audit" });
          }
        }
      }
      if (attachedResumeThisStep && filledElements.length) {
        const healRunId = myRunId;
        const healSnapshot = filledElements.slice();
        lateHealTimer = window.setTimeout(async () => {
          lateHealTimer = null;
          if (healRunId !== activeRunId) return;
          for (const item of healSnapshot) {
            if (healRunId !== activeRunId) return;
            if (!document.contains(item.el) || userEditedEls.has(item.el)) continue;
            const actual = normalizeForCompare(item.el.value, item.inputType);
            const exp = normalizeForCompare(item.expected, item.inputType);
            if (actual !== exp && (item.inputType === "url" || /linkedin|website|email|name|phone/i.test(item.label))) {
              await setTextInputSafe(item.el, item.expected);
            }
          }
        }, 2200);
      }

      // Feature 2.1: Bounded multi-step wizard advance (ONLY if clean step — ZERO failures/gates/skips, NOT review/submit!)
      const canAdvance =
        step < maxSteps &&
        window === window.top &&
        !stepReadbackFailed &&
        !userSkippedPreview &&
        failed.length === stepFailedStart &&
        unmatchedRequired.length === stepUnmatchedStart &&
        humanGates.length === stepGatesStart &&
        pendingAiSkipped.length === stepPendingAiStart &&
        !isReviewOrSubmitStep(root);

      if (!canAdvance) break;
      const nextBtn = findSafeNextButton(root);
      if (!nextBtn) break;

      if (lateHealTimer) {
        clearTimeout(lateHealTimer);
        lateHealTimer = null;
      }
      const beforeSig = domStepSignature(root);
      renderHud({
        ref,
        status: "ok",
        badge: `STEP ${step} → ${step + 1}`,
        message: `Advancing multi-step form via "${(nextBtn.innerText || nextBtn.textContent || "Next").trim()}" (will stop at Review)…`,
        uploaded,
        opHint,
        opMatches,
        jccJobUrl,
      });
      nextBtn.click();
      await sleep(1600);
      if (myRunId !== activeRunId) return { ok: false, cancelled: true };
      const afterSig = domStepSignature(getFormRoot(ats));
      if (afterSig === beforeSig || visitedStepSigs.has(afterSig)) {
        // Validation error, unchanged step, or loop — stop cleanly so candidate sees what the page flagged
        break;
      }
    }

    // Highlight Submit button visually (NEVER click it!)
    const finalRoot = getFormRoot(ats);
    const submitBtn = queryAllDeep(finalRoot, 'button[type="submit"], input[type="submit"], button[data-automation-id="bottom-navigation-submit-button"]')
      .find((b) => isVisible(b) && !isExcludedChromeEl(b) && /submit|apply/i.test(b.textContent || b.value || ""));
    if (submitBtn) {
      highlightGate(submitBtn, "#00f0b5", "Review form carefully, then YOU click Submit");
    }

    // Check if an empty top frame actually hosts a live embedded ATS iframe (don't overwrite the iframe's passing fill report!)
    const hasEmbeddedAtsFrame =
      window === window.top &&
      !filled.length &&
      !uploaded.length &&
      !failed.length &&
      !unmatchedRequired.length &&
      queryAllDeep(document, "iframe").some((fr) => {
        const src = String(fr.getAttribute("src") || "").toLowerCase();
        return KNOWN_ATS_EMBED_DOMAINS.some((d) => src.includes(d));
      });
    if (hasEmbeddedAtsFrame) {
      renderHud({
        ref,
        status: "ok",
        badge: "IFRAME FORM",
        opHint,
        opMatches,
        message: "Embedded ATS application iframe detected — autofill runs directly inside the ATS frame.",
        jccJobUrl,
      });
      return { ok: true, delegated_to_iframe: true, ats };
    }

    const reasons = [];
    failed.forEach((f) => reasons.push(`${f.label}: ${f.error}`));
    unmatchedRequired.forEach((u) => reasons.push(`Missing required: ${u.label}`));
    pendingAiSkipped.forEach((q) => reasons.push(`Unapproved AI draft left blank: ${q}`));
    if (!filled.length && !uploaded.length) {
      reasons.push("No fillable form controls found on this page (may be a redirect landing page, iframe, or unsupported SPA).");
    }
    const ok = reasons.length === 0;

    const report = {
      ok,
      ats,
      wizard_steps: wizardStepsWalked,
      url: window.location.href,
      filled,
      uploaded,
      failed,
      skipped,
      unmatched_required: unmatchedRequired,
      pending_ai_skipped: pendingAiSkipped,
      blockers: [],
      human_gates: humanGates,
      submitted: false,
    };

    if (window === window.top || filled.length > 0 || uploaded.length > 0 || failed.length > 0 || unmatchedRequired.length > 0 || pendingAiSkipped.length > 0) {
      await sendBg({ type: "REPORT_FILL_OUTCOME", ref, serverUrl, report });
    }

    const stepSummary = wizardStepsWalked > 1 ? ` · Steps: ${wizardStepsWalked}` : "";
    renderHud({
      ref,
      status: ok ? (humanGates.length ? "warn" : "ok") : "error",
      badge: ok ? "REVIEW APPLICATION" : "HAND FILL NEEDED",
      opHint,
      opMatches,
      uploaded,
      summary: `ATS: ${ats}${stepSummary} · Filled & verified: ${filled.length} · Attached: ${uploaded.length} · Failed: ${failed.length} · Unmatched req: ${unmatchedRequired.length}. STOPPED BEFORE SUBMIT.`,
      reasons,
      humanGates,
      unmatched: unmatchedRequired,
      jccJobUrl,
    });
    return report;
  }

  // Subframe safety guard: never write candidate PII into third-party chat/analytics/ad iframes.
  const KNOWN_ATS_EMBED_DOMAINS = [
    "greenhouse.io",
    "ashbyhq.com",
    "lever.co",
    "workable.com",
    "myworkdayjobs.com",
    "icims.com",
    "smartrecruiters.com",
    "bamboohr.com",
    "dover.com",
    "recruitee.com",
    "jobvite.com",
    "breezy.hr",
    "pinpointhq.com",
    "applytojob.com",
    "rippling.com",
    "taleo.net",
    "ultipro.com",
    "paylocity.com",
    "paycomonline.net",
    "dayforcehcm.com",
  ];

  function registrableBase(host) {
    const parts = String(host || "").toLowerCase().split(".").filter(Boolean);
    if (parts.length <= 2) return parts.join(".");
    const lastTwo = parts.slice(-2).join(".");
    if (/^(co|com|org|net|gov|edu)\.[a-z]{2}$/.test(lastTwo) && parts.length >= 3) {
      return parts.slice(-3).join(".");
    }
    return lastTwo;
  }

  function isAllowedAutofillFrame(tabUrl) {
    if (window === window.top) return true;
    const frameHost = (window.location.hostname || "").toLowerCase();
    if (!frameHost) return false;
    if (KNOWN_ATS_EMBED_DOMAINS.some((d) => frameHost === d || frameHost.endsWith("." + d))) {
      return true;
    }
    if (tabUrl) {
      try {
        const topHost = new URL(tabUrl).hostname.toLowerCase();
        if (topHost && (frameHost === topHost || registrableBase(frameHost) === registrableBase(topHost))) {
          return true;
        }
      } catch {}
    }
    return false;
  }

  // Listen for manual trigger from extension popup
  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (msg.type === "RUN_AUTOFILL_NOW") {
      if (!isAllowedAutofillFrame(msg.tabUrl || "")) {
        return;
      }
      runAutofill(msg.ref, msg.serverUrl, { prepareIfMissing: msg.prepareIfMissing !== false }).then((res) =>
        sendResponse({ ok: true, result: res })
      );
      return true;
    }
    if (msg.type === "DETECT_PAGE_INFO") {
      const ats = detectATS();
      sendResponse({
        ok: true,
        ats,
        url: window.location.href,
        fileInputs: queryAllDeep(document, 'input[type="file"]').length,
        inputs: queryAllDeep(document, "input, textarea, select").filter(isVisible).length,
      });
      return false;
    }
  });

  // Auto-start when opened via JCC's 1-click "Prepare & Autofill" button
  (async () => {
    const res = await sendBg({
      type: "RESOLVE_PAGE_JOB",
      pageUrl: window.location.href,
      claim: window === window.top,
    });
    const resolved = res && res.ok ? res.resolved : null;
    if (!resolved || !resolved.ref) return;
    if (!isAllowedAutofillFrame(resolved.tabUrl)) return;
    activeContext = { ref: resolved.ref, serverUrl: resolved.serverUrl };
    if (resolved.autoStart) {
      await sleep(900);
      await runAutofill(resolved.ref, resolved.serverUrl, { prepareIfMissing: true });
    } else if (window === window.top && resolved.source === "tab_handoff") {
      // Only show the ready HUD on tabs explicitly launched via JCC Apply (e.g. after 1Password sign-in reload).
      // Never pop up unsolicited HUD overlays on passive browsing.
      renderHud({
        ref: resolved.ref,
        status: "ok",
        badge: "MATCHED",
        message: `Tracked job ${resolved.ref} ready (${detectATS()}). Click 'Autofill This Page' to attach tailored CV + Cover Letter and fill form.`,
        jccJobUrl: `${resolved.serverUrl.replace(/\/+$/, "")}/job?ref=${encodeURIComponent(resolved.ref)}`,
      });
    }
  })();
})();
