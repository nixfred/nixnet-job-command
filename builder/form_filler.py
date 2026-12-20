#!/usr/bin/env python3
"""Live Chrome/Brave/Chromium ATS form filler for NixNet Job Command (v0.7).

Connects to your signed-in Chrome or Brave browser via CDP (--cdp http://127.0.0.1:9222)
OR launches a persistent user profile (--profile-dir ~/.cache/njc-browser), reads the
job's self-contained pre-flight Application Packet (GET /api/jobs/<ref>/packet), downloads
tailored CV + Cover Letter PDFs from JCC over Tailscale (keeping them cached on disk so
open --cdp review tabs never lose their files), fills forms across iframes + Shadow DOM
(React-Select, Ashby toggles, Workday listboxes, radios, selects, textareas), performs a
final full-form readback audit, takes a verification screenshot, reports structured results
to POST /api/jobs/<ref>/fill-report (FAILING LOUDLY and flagging hand_fill_needed whenever
anything breaks), and ALWAYS stops on the Review page for you to submit.

Hard-coded safety gates (cannot be overridden):
  - NEVER clicks Submit / Apply / Send Application.
  - NEVER checks consent, privacy, declaration, arbitration, or background-check boxes.
  - NEVER fills voluntary demographic / EEO fields.
  - NEVER solves or works around CAPTCHAs, Cloudflare Turnstile, or login walls.

Requires Playwright (`uv run --with playwright python3 builder/form_filler.py ...`).
Not imported by app/server.py (`make run` stays stdlib-only).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import platform
import random
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote, urlparse

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "app"))

import autofill as AF  # noqa: E402
import config as CFG_MOD  # noqa: E402
import profile_rules as PR  # noqa: E402


CLOSED_RE = re.compile(r"no longer accepting applications|this job (is|has) (expired|closed)|position has been filled|job not found", re.I)

# Feature 2.1: Bounded multi-step wizard walker allowlist/denylist (NEVER clicks Submit/Apply/Send/Consent/Login!)
MAX_WIZARD_STEPS = 6
NEXT_STEP_ALLOW_RE = re.compile(
    r"^(next|continue|save\s+and\s+continue|save\s*&\s*continue|proceed|review|review\s+application|next\s+step|continue\s+to\s+next\s+step)(\s*[>→▸])?$",
    re.I,
)
NEVER_CLICK_DENY_RE = re.compile(
    r"\b(submit|apply|send|complete|confirm|finish|accept|agree|acknowledge|consent|authorize|certify|withdraw|decline|reject|sign\s+in|log\s+in|create\s+account|register)\b|place\s+application",
    re.I,
)
KNOWN_ATS_EMBED_DOMAINS = (
    "greenhouse.io", "ashbyhq.com", "lever.co", "workable.com", "myworkdayjobs.com",
    "icims.com", "smartrecruiters.com", "bamboohr.com", "dover.com", "recruitee.com",
    "jobvite.com", "breezy.hr", "pinpointhq.com", "applytojob.com", "rippling.com",
    "taleo.net", "ultipro.com", "paylocity.com", "paycomonline.net", "dayforcehcm.com",
)


def _reg_base(host):
    parts = [p for p in str(host or "").lower().split(".") if p]
    if len(parts) <= 2:
        return ".".join(parts)
    last_two = ".".join(parts[-2:])
    if re.match(r"^(co|com|org|net|gov|edu)\.[a-z]{2}$", last_two) and len(parts) >= 3:
        return ".".join(parts[-3:])
    return last_two


def is_allowed_frame_url(frame_url, top_url):
    """Subframe safety guard: allow only same-registrable-domain or known ATS embed iframes (never about:blank/srcdoc)."""
    u = str(frame_url or "").strip()
    if not u or u in ("about:blank", "about:srcdoc"):
        return False
    p = urlparse(u)
    if p.scheme not in ("http", "https"):
        return False
    fh = (p.hostname or "").lower()
    if not fh:
        return False
    if any(fh == d or fh.endswith("." + d) for d in KNOWN_ATS_EMBED_DOMAINS):
        return True
    th = (urlparse(str(top_url or "")).hostname or "").lower()
    return bool(th and (fh == th or _reg_base(fh) == _reg_base(th)))


def is_safe_wizard_button(label, meta_blob="", input_type="", is_known_wizard_footer=False, tag_name="button"):
    """Return True ONLY for bounded Next/Continue buttons, strictly refusing Submit/Apply/Send/Consent/Login."""
    tag = str(tag_name or "button").lower()
    itype = str(input_type or "").lower()
    # Always refuse <input type="submit">; only allow <button type="submit"> inside verified multi-step wizard footers!
    if tag == "input" and itype == "submit":
        return False
    if itype == "submit" and not is_known_wizard_footer:
        return False
    clean_lbl = re.sub(r"\s+", " ", str(label or "")).strip()
    meta = str(meta_blob or "")
    if NEVER_CLICK_DENY_RE.search(clean_lbl) or NEVER_CLICK_DENY_RE.search(meta):
        return False
    return bool(NEXT_STEP_ALLOW_RE.match(clean_lbl))


def _allowed_frames(page):
    return [page.main_frame] + [
        fr for fr in page.frames
        if fr != page.main_frame and is_allowed_frame_url(fr.url, page.url)
    ]


def is_review_or_submit_step(page):
    """Return True if a visible Submit/Send Application button is on screen across Shadow DOM & allowed frames."""
    js = """() => {
        const vis = el => {
            if (!el || !el.getBoundingClientRect) return false;
            const s = getComputedStyle(el);
            if (s.display === 'none' || s.visibility === 'hidden' || s.opacity === '0') return false;
            const r = el.getBoundingClientRect();
            return r.width > 1 && r.height > 1;
        };
        const deep = (root, sel) => {
            const out = [];
            const walk = n => {
                if (!n || !n.querySelectorAll) return;
                try {
                    out.push(...n.querySelectorAll(sel));
                    for (const el of n.querySelectorAll('*')) if (el.shadowRoot) walk(el.shadowRoot);
                } catch {}
            };
            walk(root);
            return out;
        };
        const btns = deep(document, 'button, input[type="submit"]').filter(vis);
        return btns.some(b => {
            if (b.closest('nav, header, footer, [role="navigation"]')) return false;
            const t = (b.innerText || b.textContent || b.value || '').replace(/\\s+/g, ' ').trim();
            const aid = (b.getAttribute('data-automation-id') || '').toLowerCase();
            return /\\b(submit(\\s+application)?|send\\s+application|complete\\s+application|apply\\s+now)\\b/i.test(t) || aid.includes('submit');
        });
    }"""
    try:
        for fr in _allowed_frames(page):
            try:
                if fr.evaluate(js):
                    return True
            except Exception:
                continue
        return False
    except Exception:
        return True


def find_safe_next_button(page):
    """Find a visible enabled Next/Continue wizard button that passes strict allowlist/denylist."""
    for fr in _allowed_frames(page):
        try:
            locs = fr.locator("button, a[role='button'], input[type='button']")
            cnt = min(locs.count(), 80)
            for i in range(cnt):
                loc = locs.nth(i)
                try:
                    if not loc.is_visible() or loc.is_disabled():
                        continue
                    info = loc.evaluate("""el => {
                        if (el.closest('nav, header, footer, [role="navigation"], [id*="cookie" i], [class*="cookie" i], [id*="onetrust" i], [class*="consent-banner" i]')) {
                            return { excluded: true };
                        }
                        const aid = (el.getAttribute('data-automation-id') || '').toLowerCase();
                        const footer = aid === 'bottom-navigation-next-button' || aid === 'pagefooter-nextbutton' ||
                            Boolean(el.closest('.jobs-easy-apply-modal, [data-automation-id="bottom-navigation"], [data-automation-id*="pageFooter"]'));
                        return {
                            excluded: false,
                            tag: el.tagName.toLowerCase(),
                            label: (el.innerText || el.textContent || el.getAttribute('aria-label') || el.value || '').replace(/\\s+/g, ' ').trim(),
                            meta: [el.textContent||'', el.getAttribute('aria-label')||'', el.getAttribute('title')||'', el.name||'', el.id||'', el.value||'', el.getAttribute('data-automation-id')||''].join(' '),
                            itype: el.tagName === 'BUTTON' ? (el.type || '') : (el.getAttribute('type') || ''),
                            footer: footer
                        };
                    }""")
                    if info.get("excluded"):
                        continue
                    if is_safe_wizard_button(
                        info.get("label"),
                        info.get("meta"),
                        info.get("itype"),
                        is_known_wizard_footer=bool(info.get("footer")),
                        tag_name=info.get("tag") or "button",
                    ):
                        return loc, info.get("label") or "Next"
                except Exception:
                    continue
        except Exception:
            continue
    return None, None


def dom_step_signature(page):
    js = """() => {
        const vis = el => { const r = el.getBoundingClientRect(); return r.width > 1 && r.height > 1; };
        const deep = (root, sel) => {
            const out = [];
            const walk = n => {
                if (!n || !n.querySelectorAll) return;
                try {
                    out.push(...n.querySelectorAll(sel));
                    for (const el of n.querySelectorAll('*')) if (el.shadowRoot) walk(el.shadowRoot);
                } catch {}
            };
            walk(root);
            return out;
        };
        return deep(document, 'input, textarea, select').filter(vis).slice(0, 30)
            .map(el => el.tagName + ':' + (el.name || el.id || el.getAttribute('aria-label') || '')).join('|');
    }"""
    parts = [page.url]
    try:
        for fr in _allowed_frames(page):
            try:
                s = fr.evaluate(js)
                if s:
                    parts.append(s)
            except Exception:
                continue
    except Exception:
        pass
    return "||".join(parts)


def default_server_url():
    for k in ("NJC_URL", "JCC_URL"):
        v = os.environ.get(k)
        if v:
            return v.rstrip("/")
    cfg = CFG_MOD.Config()
    if cfg.public_url:
        return cfg.public_url.rstrip("/")
    return "http://127.0.0.1:%d" % cfg.port


def api_call(base, path, method="GET", body=None, actor="form-filler", timeout=90):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"X-Actor": actor, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    url = path if path.startswith(("http://", "https://")) else (base.rstrip("/") + path)
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        ct = r.headers.get("Content-Type") or ""
        if "json" in ct:
            return json.loads(raw.decode("utf-8", "replace"))
        return raw


def materialize_pdf(base, info, cache_dir, fallback_name):
    """Ensure PDF exists locally on THIS client (uses local file if present, else downloads via HTTP)."""
    if not isinstance(info, dict):
        return None, None
    local = info.get("pdf_path")
    if local and os.path.isfile(local):
        return local, None
    dl_url = info.get("download_url")
    fn = os.path.basename(str(info.get("filename") or fallback_name).strip())
    if not fn or fn in (".", ".."):
        fn = os.path.basename(str(fallback_name)) or "document.pdf"
    if not dl_url:
        return None, "No PDF download URL available in packet"
    try:
        blob = api_call(base, dl_url, method="GET")
        if isinstance(blob, (bytes, bytearray)) and len(blob) > 512 and blob[:5] == b"%PDF-":
            os.makedirs(cache_dir, exist_ok=True)
            dest = os.path.join(cache_dir, fn)
            with open(dest, "wb") as f:
                f.write(blob)
            return dest, None
        return None, "Downloaded response from %s was not a valid PDF" % dl_url
    except Exception as e:
        return None, "Failed to download %s: %s" % (fn, e)


def _norm(s):
    return AF._norm(s)


def _norm_compare(val, itype):
    s = str(val or "").strip()
    if itype == "tel":
        d = re.sub(r"\D+", "", s)
        return d[1:] if len(d) == 11 and d.startswith("1") else d
    if itype == "number":
        return re.sub(r"[^0-9.\-]", "", s)
    if itype == "url":
        return s.rstrip("/").lower()
    return re.sub(r"\s+", " ", s).lower()


def lookup_field_value(label, name, ftype, packet, option_texts=None):
    """Resolve a live DOM field using the self-contained server packet (never client-local profile.json!)."""
    clean_lab = AF._clean_label(label)
    opt_blob = " ".join(str(x) for x in (option_texts or []) if x)
    if AF.VOLUNTARY_EEO_RE.search(clean_lab) or AF.VOLUNTARY_EEO_RE.search(name) or (opt_blob and AF.VOLUNTARY_EEO_RE.search(opt_blob)):
        return {"action": "skip_voluntary", "value": "", "source": "policy:voluntary_eeo"}
    if AF.CONSENT_RE.search(clean_lab) or AF.CONSENT_RE.search(name) or (opt_blob and AF.CONSENT_RE.search(opt_blob)):
        return {"action": "human_consent", "value": "", "source": "policy:human_consent"}

    n_label = _norm(clean_lab)
    plans = packet.get("field_plan") or []
    named = [fp for fp in plans if name and str(fp.get("name") or "").lower() == name.lower()]
    labelled = [fp for fp in plans if n_label and _norm(fp.get("label")) == n_label]
    if labelled:
        return next((fp for fp in labelled if fp in named), labelled[0])
    if len(named) == 1 and not (AF._exact_only(clean_lab) or AF.SOURCE_RE.search(clean_lab)):
        return named[0]

    # Cover letter textarea directly from packet
    if ftype == "textarea" and AF.COVER_UPLOAD_RE.search(clean_lab):
        cl_text = ((packet.get("cover_letter") or {}).get("text") or "").strip()
        if cl_text:
            return {"action": "fill", "value": cl_text, "source": "cover_letter_text", "match_kind": "exact"}

    # Full packet matching: identity -> unapproved AI gate -> job_answers -> learned -> facts -> answers_lib -> custom_answers
    val, src = AF._identity_match(clean_lab, name, packet.get("identity") or {})
    if val:
        return {"action": "fill", "value": val, "source": src, "match_kind": "identity"}
    ja_hit = AF._match_job_answer_entry(clean_lab, packet.get("job_answers") or [])
    if ja_hit and ja_hit.get("ai_drafted") and ja_hit.get("needs_review") and not ja_hit.get("approved"):
        return {
            "action": "review_ai_draft",
            "value": "",
            "draft_value": str(ja_hit.get("a") or "").strip(),
            "source": "ai_draft",
            "match_kind": "ai_draft",
            "needs_review": True,
        }
    val, src, rev, mk = AF._fact_or_library_match_ex(
        clean_lab,
        packet.get("facts") or [],
        packet.get("job_answers") or [],
        packet.get("answers_lib") or [],
        packet.get("custom_answers"),
        learned_map=packet.get("learned_map") or {},
        ident=packet.get("identity") or {},
        source=packet.get("job_source") or "",
    )
    if val:
        return {"action": "fill", "value": val, "source": src, "needs_review": rev, "match_kind": mk or "exact"}
    return {"action": "unmatched", "value": "", "source": "none"}


def read_field_label(loc):
    """Shadow-DOM & ATS-aware label extractor (Ashby, Greenhouse, Lever, Workday, SmartRecruiters, standard HTML)."""
    try:
        return loc.evaluate("""el => {
            const clean = s => (s || '').replace(/\\s+/g, ' ').trim();
            const root = (el.getRootNode && el.getRootNode().querySelector) ? el.getRootNode() : document;
            if (el.id) {
                try {
                    const lbl = root.querySelector('label[for="' + CSS.escape(el.id) + '"]');
                    if (lbl && clean(lbl.innerText)) return clean(lbl.innerText);
                } catch {}
            }
            const aria = el.getAttribute('aria-label');
            if (clean(aria)) return clean(aria);
            const ariaBy = el.getAttribute('aria-labelledby');
            if (ariaBy) {
                const txt = ariaBy.split(/\\s+/).map(id => (root.getElementById ? root.getElementById(id) : document.getElementById(id))?.innerText || '').join(' ');
                if (clean(txt)) return clean(txt);
            }
            const parentLabel = el.closest('label');
            if (parentLabel) {
                const clone = parentLabel.cloneNode(true);
                clone.querySelectorAll('input, select, textarea, button').forEach(n => n.remove());
                if (clean(clone.textContent)) return clean(clone.textContent);
            }
            const wrap = el.closest('.ashby-application-form-field-entry, .field, .application-question, .application-field, [data-automation-id^="formField-"], [data-field], .form-group, fieldset');
            if (wrap) {
                const l = wrap.querySelector('label, .ashby-application-form-question-title, .application-label, legend, [data-automation-id*="label"], h4, .label');
                if (l && l !== el) {
                    const clone = l.cloneNode(true);
                    clone.querySelectorAll('input, select, textarea, button').forEach(n => n.remove());
                    if (clean(clone.textContent)) return clean(clone.textContent);
                }
            }
            const aid = el.getAttribute('data-automation-id') || wrap?.getAttribute('data-automation-id') || '';
            if (aid) {
                const tail = aid.split('--').pop().replace(/^formField-/, '').replace(/([a-z])([A-Z])/g, '$1 $2');
                if (clean(tail)) return clean(tail);
            }
            return clean(el.getAttribute('placeholder') || el.getAttribute('name') || el.id || '');
        }""")
    except Exception:
        return ""


def is_field_required(loc):
    try:
        return bool(loc.evaluate("""el => {
            if (el.required || el.getAttribute('aria-required') === 'true') return true;
            const wrap = el.closest('.ashby-application-form-field-entry, .field, .application-question, [data-automation-id^="formField-"], .form-group');
            if (!wrap) return false;
            if (wrap.querySelector('[class*="_required_"], .asterisk, .required, [aria-label="required"]')) return true;
            const lbl = wrap.querySelector('label, legend');
            return !!(lbl && /\\*\\s*$/.test((lbl.textContent || '').trim()));
        }"""))
    except Exception:
        return False


def set_input_three_ways(page, loc, value, is_textarea=False, itype="text"):
    """Up to 3 React/ATS-safe input methods with _valueTracker reset, blur, and normalized readback."""
    val = str(value)
    if itype == "number":
        num = re.sub(r"[^0-9.\-]", "", val)
        if not num:
            return False, "non_numeric_value"
        val = num
    try:
        if loc.evaluate("el => !!(el.readOnly || el.disabled)"):
            return False, "readonly_or_disabled"
    except Exception:
        pass

    want = _norm_compare(val, itype)

    # Method 1: Wipe prefilled text first, then React native setter + _valueTracker reset + standard Event('input') + blur
    try:
        loc.scroll_into_view_if_needed(timeout=2000)
        loc.evaluate(
            """(el, v) => {
                const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
                const apply = (txt) => {
                    el.focus();
                    if (el._valueTracker && typeof el._valueTracker.setValue === 'function') {
                        el._valueTracker.setValue('__njc__' + Math.random());
                    }
                    if (setter) setter.call(el, txt); else el.value = txt;
                    el.dispatchEvent(new Event('input', {bubbles: true, cancelable: true}));
                    el.dispatchEvent(new Event('change', {bubbles: true}));
                    el.dispatchEvent(new Event('blur', {bubbles: true}));
                };
                if (el.value) apply('');
                apply(v);
            }""",
            val,
        )
        time.sleep(0.08)
        if _norm_compare(loc.input_value(timeout=1500), itype) == want:
            return True, "native_setter"
    except Exception:
        pass

    # Method 2: Playwright fill + change + blur
    try:
        loc.fill(val, timeout=3000)
        loc.evaluate("el => { el.dispatchEvent(new Event('change', {bubbles: true})); el.dispatchEvent(new Event('blur', {bubbles: true})); }")
        time.sleep(0.08)
        if _norm_compare(loc.input_value(timeout=1500), itype) == want:
            return True, "fill"
    except Exception:
        pass

    # Method 3: Platform-aware select-all + natural human-cadence typing
    try:
        loc.click(timeout=2000)
        sel_all = "Meta+A" if platform.system() == "Darwin" else "Control+A"
        page.keyboard.press(sel_all)
        page.keyboard.press("Backspace")
        delay = 6 if (is_textarea or len(val) > 80) else random.randint(14, 30)
        loc.type(val, delay=delay, timeout=max(5000, len(val) * 60))
        loc.evaluate("el => el.dispatchEvent(new Event('blur', {bubbles: true}))")
        time.sleep(0.1)
        if _norm_compare(loc.input_value(timeout=1500), itype) == want:
            return True, "typed"
    except Exception:
        pass

    return False, "failed_after_3_methods"


def fill_combobox(frame, loc, value):
    """Fill React-Select / ARIA combobox: check open options BEFORE typing, store index as `idx` (never `value`)."""
    try:
        loc.scroll_into_view_if_needed(timeout=2000)
        loc.click(timeout=2000)
        loc.press("ArrowDown")
        time.sleep(0.22)

        def _scan_opts():
            opt_locs = frame.locator('[role="option"], [class*="-option"], ul[role="listbox"] li')
            found = []
            for i in range(min(opt_locs.count(), 40)):
                ol = opt_locs.nth(i)
                try:
                    if ol.is_visible():
                        found.append({"label": (ol.inner_text() or "").strip(), "value": "", "idx": i})
                except Exception:
                    continue
            return opt_locs, found

        opt_locs, opts = _scan_opts()
        hit = AF._match_option(value, opts)
        if hit and "idx" in hit:
            opt_locs.nth(int(hit["idx"])).click(timeout=2000)
            time.sleep(0.12)
            return True, "combobox"

        loc.fill(str(value), timeout=2000)
        loc.press("ArrowDown")
        time.sleep(0.35)
        opt_locs, opts = _scan_opts()
        hit = AF._match_option(value, opts)
        if hit and "idx" in hit:
            opt_locs.nth(int(hit["idx"])).click(timeout=2000)
            time.sleep(0.12)
            return True, "combobox"
        loc.press("Escape")
        return False, "no_combobox_option_match"
    except Exception as e:
        return False, str(e)


def fill_aria_listbox(frame, loc, value):
    """Fill Workday / ARIA button[aria-haspopup='listbox'] dropdown."""
    try:
        loc.scroll_into_view_if_needed(timeout=2000)
        loc.click(timeout=2000)
        time.sleep(0.3)
        opt_locs = frame.locator('ul[role="listbox"] [role="option"], [data-automation-id="promptOption"], [role="listbox"] li')
        opts = []
        for i in range(min(opt_locs.count(), 60)):
            ol = opt_locs.nth(i)
            try:
                if ol.is_visible():
                    opts.append({"label": (ol.inner_text() or "").strip(), "value": "", "idx": i})
            except Exception:
                continue
        hit = AF._match_option(value, opts)
        if hit and "idx" in hit:
            opt_locs.nth(int(hit["idx"])).click(timeout=2000)
            time.sleep(0.12)
            return True, "aria_listbox"
        frame.locator("body").press("Escape")
        return False, "no_listbox_option_match"
    except Exception as e:
        return False, str(e)


def check_page_blockers(page):
    """Detect REAL visible blocking CAPTCHA challenges, login walls (including email-first), or expired postings."""
    blockers = []
    for fr in page.frames:
        u = (fr.url or "").lower()
        if any(k in u for k in ("recaptcha/api2/bframe", "recaptcha/enterprise/bframe", "hcaptcha.com/captcha", "challenges.cloudflare.com/cdn-cgi")):
            try:
                fe = fr.frame_element()
                if not fe.is_visible():
                    continue
                op = fe.evaluate("el => getComputedStyle(el).opacity")
                if str(op) == "0":
                    continue
                box = fe.bounding_box()
                if box and box["width"] >= 150 and box["height"] >= 60:
                    blockers.append({"kind": "captcha", "detail": "Visible anti-bot challenge (%s)" % u[:80]})
            except Exception:
                pass
    try:
        txt = (page.inner_text("body") or "")[:8000]
    except Exception:
        txt = ""
    m = CLOSED_RE.search(txt)
    if m:
        blockers.append({"kind": "closed", "detail": "Posting appears closed (%s)" % m.group(0)})
    # Login wall: visible password input OR email-first sign-in gate (no file upload / app name fields)
    has_pw = False
    has_form = False
    visible_text_inputs = 0
    for fr in _allowed_frames(page):
        try:
            pws = fr.locator('input[type="password"]')
            for i in range(min(pws.count(), 10)):
                if pws.nth(i).is_visible():
                    has_pw = True
            if fr.locator('input[type="file"]').count() > 0:
                has_form = True
            if fr.locator('input[name*="first"], input[id*="first_name"], input[name="_systemfield_name"]').count() > 0:
                has_form = True
            tins = fr.locator('input:not([type="hidden"]):not([type="checkbox"]):not([type="radio"]):not([type="submit"]):not([type="button"]):not([type="file"])')
            for i in range(min(tins.count(), 10)):
                if tins.nth(i).is_visible():
                    visible_text_inputs += 1
        except Exception:
            continue
    looks_email_login = (
        not has_form
        and 0 < visible_text_inputs <= 2
        and bool(re.search(r"\b(sign\s+in|log\s+in|create\s+(?:an?\s+)?account|returning\s+candidate|enter\s+your\s+email\s+to\s+(?:sign\s+in|continue)|workday\s+account)\b", txt, re.I))
    )
    if (has_pw and not has_form) or looks_email_login:
        blockers.append({"kind": "login", "detail": "Portal sign-in required — use 1Password on your client to sign in first."})
    return blockers


def fill_one_job(context, base, ref, cache_dir, dry_run=False, force=False, prepare_first=True, max_steps=MAX_WIZARD_STEPS):
    packet = api_call(base, "/api/jobs/%s/packet" % ref)
    if not (force and dry_run):
        if packet.get("status") != "To apply":
            return {"ref": ref, "ok": False, "error": "Job status is %s" % packet.get("status")}
        if packet.get("company_paused"):
            return {"ref": ref, "ok": False, "error": "Company is paused by apply cap or skip list"}

    if prepare_first and not dry_run and packet.get("can_prepare", True):
        prep = api_call(base, "/api/jobs/%s/prepare" % ref, method="POST", body={
            "crawl": True, "tailor": True, "cover_letter": True, "render_pdf": True, "force_answers": False, "reveal": False,
        })
        if not prep.get("ok") or prep.get("live") is False:
            return {"ref": ref, "ok": False, "error": "; ".join(prep.get("errors") or ["Posting closed or preparation failed"])}
        packet = prep.get("packet") or api_call(base, "/api/jobs/%s/packet" % ref)
    if not dry_run and not (packet.get("readiness") or {}).get("ready_for_autofill"):
        return {"ref": ref, "ok": False, "error": " ".join(packet.get("stop_reasons") or ["Application needs review"])}
    url = str(packet.get("apply_url") or packet.get("posting_url") or "").strip()
    if not url or urlparse(url).scheme not in ("http", "https"):
        return {"ref": ref, "ok": False, "error": "Job has no valid http(s) apply_url"}

    resume_pdf, res_err = materialize_pdf(base, packet.get("resume"), cache_dir, "%s_Resume.pdf" % ref)
    cover_info = packet.get("cover_letter") or {}
    cover_pdf, cl_err = materialize_pdf(base, cover_info, cache_dir, "%s_CoverLetter.pdf" % ref)
    if not dry_run and (res_err or not resume_pdf or (cl_err and cover_info.get("download_url"))):
        return {"ref": ref, "ok": False, "error": res_err or cl_err or "Tailored resume PDF unavailable"}
    rules = packet.get("rules") or []

    page = context.new_page()
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        time.sleep(2.2)
    except Exception as e:
        err_report = {"ok": False, "url": url, "error": "Navigation failed: %s" % e, "filled": [], "uploaded": [], "failed": [], "unmatched_required": [], "blockers": []}
        if not dry_run:
            api_call(base, "/api/jobs/%s/fill-report" % ref, method="POST", body=err_report)
        return {"ref": ref, "ok": False, "error": str(e)}

    # Ashby job pages often land on Overview with an Application tab
    if "jobs.ashbyhq.com" in page.url and not page.url.rstrip("/").endswith("/application"):
        try:
            apply_tab = page.locator("a[href$='/application'], button:has-text('Apply for this job')").first
            if apply_tab.is_visible(timeout=2000):
                apply_tab.click()
                time.sleep(1.8)
        except Exception:
            pass

    filled, skipped, failed, uploaded, unmatched_req, human_gates = [], [], [], [], [], []
    unapproved_ai = []
    if res_err:
        failed.append({"label": "Resume PDF fetch", "error": res_err})
    if cl_err and cover_info.get("download_url"):
        failed.append({"label": "Cover letter PDF fetch", "error": cl_err})

    resume_done = False
    cover_done = False
    wizard_steps_walked = 0
    step_limit = max(1, min(int(max_steps or 1), MAX_WIZARD_STEPS))
    visited_sigs = set()

    for step in range(1, step_limit + 1):
        wizard_steps_walked = step
        visited_sigs.add(dom_step_signature(page))
        blockers = check_page_blockers(page)
        if blockers:
            rep = {
                "ok": False, "ats": packet.get("ats"), "wizard_steps": wizard_steps_walked, "url": page.url,
                "blockers": blockers, "filled": filled, "uploaded": uploaded, "failed": failed,
                "unmatched_required": unmatched_req, "human_gates": human_gates,
            }
            if not dry_run:
                api_call(base, "/api/jobs/%s/fill-report" % ref, method="POST", body=rep)
            return {"ref": ref, "ok": False, "hand_fill_needed": True, "wizard_steps": wizard_steps_walked, "blockers": blockers, "url": page.url}

        step_failed_start = len(failed)
        step_unmatched_start = len(unmatched_req)
        step_gates_start = len(human_gates)
        step_ai_start = len(unapproved_ai)
        filled_audit = []

        # Inspect main frame + allowed ATS embed / same-site iframes ONLY (never third-party chat/analytics!)
        frames = [page.main_frame] + [
            fr for fr in page.frames
            if fr != page.main_frame and is_allowed_frame_url(fr.url, page.url)
        ]

        # STEP 1: Upload Resume PDF + Cover Letter PDF FIRST!
        resume_this_step = False
        for fr in frames:
            try:
                file_inputs = fr.locator("input[type='file']")
                cnt = file_inputs.count()
            except Exception:
                continue
            for i in range(cnt):
                loc = file_inputs.nth(i)
                label = read_field_label(loc)
                name = loc.get_attribute("name") or loc.get_attribute("id") or ""
                combo = (label + " " + name).replace("_", " ").strip()
                if AF.COVER_UPLOAD_RE.search(combo):
                    if not cover_pdf and is_field_required(loc):
                        unmatched_req.append({"label": label or "Cover Letter", "name": name, "type": "file"})
                    if cover_pdf and not cover_done and not dry_run:
                        try:
                            loc.set_input_files(cover_pdf)
                            if loc.evaluate("el => el.files[0]?.name") != os.path.basename(cover_pdf):
                                raise ValueError("Cover letter upload was not retained")
                            cover_done = True
                            uploaded.append({"label": label or "Cover Letter", "file": os.path.basename(cover_pdf)})
                        except Exception as e:
                            failed.append({"label": label or "Cover Letter", "error": str(e)})
                    continue
                if not AF.RESUME_UPLOAD_RE.search(combo):
                    skipped.append({"label": label or name, "reason": "other_document_upload"})
                    if is_field_required(loc):
                        unmatched_req.append({"label": label or name or "Document", "name": name, "type": "file"})
                    continue
                if resume_pdf and not resume_done and not dry_run:
                    try:
                        loc.set_input_files(resume_pdf)
                        if loc.evaluate("el => el.files[0]?.name") != os.path.basename(resume_pdf):
                            raise ValueError("Resume upload was not retained")
                        resume_done = True
                        resume_this_step = True
                        uploaded.append({"label": label or "Resume", "file": os.path.basename(resume_pdf)})
                    except Exception as e:
                        failed.append({"label": label or "Resume", "error": str(e)})

        if resume_this_step:
            # Let async ATS resume parser finish before filling verified fields
            time.sleep(2.5)

        # STEP 2: Fill controls across allowed frames
        for fr in frames:
            try:
                controls = fr.locator("input:not([type='hidden']):not([type='file']):not([type='submit']):not([type='button']):not([type='checkbox']):not([type='radio']):not([type='password']):not([type='search']), textarea")
                cnt = controls.count()
            except Exception:
                continue
            for i in range(cnt):
                loc = controls.nth(i)
                try:
                    if not loc.is_visible():
                        continue
                except Exception:
                    continue
                label = read_field_label(loc)
                name = loc.get_attribute("name") or ""
                el_id = loc.get_attribute("id") or ""
                tag = (loc.evaluate("el => el.tagName") or "INPUT").lower()
                ftype = "textarea" if tag == "textarea" else (loc.get_attribute("type") or "text").lower()
                is_combo = (loc.get_attribute("role") == "combobox") or (loc.get_attribute("aria-autocomplete") == "list") or el_id.startswith("react-select-")
                req = is_field_required(loc)
                plan = lookup_field_value(label, name, ftype, packet)
                act = plan.get("action")

                if act in ("upload", "skip_voluntary", "skip_optional"):
                    skipped.append({"label": label or name, "reason": act})
                    continue
                if act == "human_consent":
                    human_gates.append({"kind": "consent", "label": label or name})
                    continue
                if act == "review_ai_draft":
                    unapproved_ai.append(label or name)
                    skipped.append({"label": label or name, "reason": "unapproved_ai_draft"})
                    continue
                if act == "ask_human" or act not in ("fill", "select") or not (plan.get("value") or "").strip():
                    try:
                        cur_v = (loc.input_value(timeout=500) or "").strip()
                    except Exception:
                        cur_v = ""
                    if req and not cur_v:
                        unmatched_req.append({"label": label or name, "name": name, "type": ftype})
                    else:
                        skipped.append({"label": label or name, "reason": "unmatched_optional"})
                    continue

                hits = PR.check(plan["value"], rules)
                if hits:
                    failed.append({"label": label or name, "error": "Blocked by profile rule: %s" % hits[0]["phrase"]})
                    continue
                if dry_run:
                    filled.append({"label": label or name, "source": plan.get("source"), "method": "dry_run"})
                    continue

                mk = plan.get("match_kind") or "exact"
                is_flagged = bool(plan.get("needs_review") or mk in ("substring", "fuzzy", "composer"))
                meta = {"ai_drafted": plan.get("source") == "ai_draft", "flagged": is_flagged, "match_kind": mk}
                if is_combo:
                    ok, method = fill_combobox(fr, loc, plan["value"])
                    if ok:
                        filled.append({"label": label or name, "source": plan.get("source"), "method": method, "verified": True, **meta})
                    else:
                        failed.append({"label": label or name, "source": plan.get("source"), "error": method})
                else:
                    ok, method = set_input_three_ways(page, loc, plan["value"], is_textarea=(tag == "textarea"), itype=ftype)
                    if ok:
                        entry = {"label": label or name, "source": plan.get("source"), "method": method, "verified": True, **meta}
                        filled.append(entry)
                        filled_audit.append((loc, plan["value"], ftype, label or name, entry))
                    else:
                        failed.append({"label": label or name, "source": plan.get("source"), "error": method})

            # Native <select>
            try:
                selects = fr.locator("select")
                scnt = selects.count()
            except Exception:
                scnt = 0
            for i in range(scnt):
                loc = selects.nth(i)
                try:
                    if not loc.is_visible():
                        continue
                    opts = loc.evaluate("el => [...el.options].map(o => ({label: o.text.trim(), value: o.value}))")
                except Exception:
                    continue
                label = read_field_label(loc)
                name = loc.get_attribute("name") or ""
                req = is_field_required(loc)
                plan = lookup_field_value(label, name, "select", packet, option_texts=[o["label"] for o in opts])
                act = plan.get("action")
                if act in ("upload", "skip_voluntary", "skip_optional"):
                    skipped.append({"label": label or name, "reason": act})
                    continue
                if act == "human_consent":
                    human_gates.append({"kind": "consent", "label": label or name})
                    continue
                if act == "review_ai_draft":
                    unapproved_ai.append(label or name)
                    continue
                if act == "ask_human" or not plan.get("value"):
                    if req:
                        unmatched_req.append({"label": label or name, "name": name, "type": "select"})
                    continue
                hits = PR.check(plan["value"], rules)
                if hits:
                    failed.append({"label": label or name, "error": "Blocked by profile rule: %s" % hits[0]["phrase"]})
                    continue
                if dry_run:
                    filled.append({"label": label or name, "source": plan.get("source"), "method": "dry_run_select"})
                    continue
                try:
                    match = AF._match_option(plan["value"], opts)
                    if match:
                        loc.select_option(value=match["value"])
                        mk = plan.get("match_kind") or "exact"
                        filled.append({"label": label or name, "source": plan.get("source"), "method": "select", "verified": True, "match_kind": mk, "flagged": bool(plan.get("needs_review") or mk in ("substring", "fuzzy"))})
                    elif req:
                        failed.append({"label": label or name, "error": "No select option matched '%s'" % plan["value"]})
                except Exception as e:
                    failed.append({"label": label or name, "error": str(e)})

            # Workday / ARIA button[aria-haspopup='listbox']
            try:
                lbtns = fr.locator("button[aria-haspopup='listbox']")
                lcnt = min(lbtns.count(), 40)
            except Exception:
                lcnt = 0
            for i in range(lcnt):
                loc = lbtns.nth(i)
                try:
                    if not loc.is_visible():
                        continue
                except Exception:
                    continue
                label = read_field_label(loc)
                name = loc.get_attribute("data-automation-id") or loc.get_attribute("id") or ""
                req = is_field_required(loc)
                plan = lookup_field_value(label, name, "select", packet)
                act = plan.get("action")
                if act in ("upload", "skip_voluntary", "skip_optional"):
                    skipped.append({"label": label or name, "reason": act})
                    continue
                if act == "human_consent":
                    human_gates.append({"kind": "consent", "label": label or name})
                    continue
                if act == "review_ai_draft":
                    unapproved_ai.append(label or name)
                    continue
                if act == "ask_human" or not plan.get("value"):
                    if req and re.match(r"^(select|choose|--\s*select|\s*)$", (loc.inner_text() or "").strip(), re.I):
                        unmatched_req.append({"label": label or name, "name": name, "type": "listbox"})
                    continue
                hits = PR.check(plan["value"], rules)
                if hits:
                    failed.append({"label": label or name, "error": "Blocked by profile rule: %s" % hits[0]["phrase"]})
                    continue
                if dry_run:
                    filled.append({"label": label or name, "source": plan.get("source"), "method": "dry_run_listbox"})
                    continue
                ok, method = fill_aria_listbox(fr, loc, plan["value"])
                if ok:
                    mk = plan.get("match_kind") or "exact"
                    filled.append({"label": label or name, "source": plan.get("source"), "method": method, "verified": True, "match_kind": mk, "flagged": bool(plan.get("needs_review") or mk in ("substring", "fuzzy"))})
                elif req:
                    failed.append({"label": label or name, "error": method})

            # Native radio groups
            try:
                radios_loc = fr.locator("input[type='radio']")
                rcnt = min(radios_loc.count(), 120)
                rgroups = {}
                for i in range(rcnt):
                    rl = radios_loc.nth(i)
                    try:
                        gn = rl.get_attribute("name") or read_field_label(rl)
                        if not gn:
                            continue
                        rgroups.setdefault(gn, []).append(rl)
                    except Exception:
                        continue
                for gn, rlist in rgroups.items():
                    q_lab = rlist[0].evaluate("""el => {
                        const w = el.closest('fieldset, .field, .application-question, .ashby-application-form-field-entry, [role="radiogroup"]');
                        const l = w && w.querySelector('legend, .ashby-application-form-question-title, label');
                        return l ? (l.textContent || '').replace(/\\s+/g, ' ').trim() : '';
                    }""") or gn
                    opts = []
                    for idx_r, rl in enumerate(rlist):
                        opts.append({"label": read_field_label(rl) or (rl.get_attribute("value") or ""), "value": rl.get_attribute("value") or "", "idx": idx_r})
                    req = any(is_field_required(rl) for rl in rlist)
                    plan = lookup_field_value(q_lab, gn, "radio", packet, option_texts=[o["label"] for o in opts])
                    act = plan.get("action")
                    if act in ("upload", "skip_voluntary", "skip_optional"):
                        skipped.append({"label": q_lab, "reason": act})
                        continue
                    if act == "human_consent":
                        human_gates.append({"kind": "consent", "label": q_lab})
                        continue
                    if act == "review_ai_draft":
                        unapproved_ai.append(q_lab)
                        continue
                    if act == "ask_human" or not plan.get("value"):
                        if req and not any(rl.is_checked() for rl in rlist):
                            unmatched_req.append({"label": q_lab, "name": gn, "type": "radio"})
                        continue
                    hits = PR.check(plan["value"], rules)
                    if hits:
                        failed.append({"label": q_lab, "error": "Blocked by profile rule: %s" % hits[0]["phrase"]})
                        continue
                    if dry_run:
                        filled.append({"label": q_lab, "source": plan.get("source"), "method": "dry_run_radio"})
                        continue
                    hit = AF._match_option(plan["value"], opts)
                    if hit and "idx" in hit:
                        rlist[int(hit["idx"])].click(force=True, timeout=2000)
                        mk = plan.get("match_kind") or "exact"
                        filled.append({"label": q_lab, "source": plan.get("source"), "method": "radio", "verified": True, "match_kind": mk, "flagged": bool(plan.get("needs_review") or mk in ("substring", "fuzzy"))})
                    elif req:
                        failed.append({"label": q_lab, "error": "No radio option matched '%s'" % plan["value"]})
            except Exception:
                pass

            # Ashby Yes/No toggle buttons
            try:
                entries = fr.locator(".ashby-application-form-field-entry")
                for i in range(min(entries.count(), 40)):
                    ent = entries.nth(i)
                    btns = ent.locator("button[type='button']")
                    if btns.count() != 2:
                        continue
                    t0 = AF._norm(btns.nth(0).inner_text() or "")
                    t1 = AF._norm(btns.nth(1).inner_text() or "")
                    if {t0, t1} != {"yes", "no"}:
                        continue
                    q_lab = ent.evaluate("el => (el.querySelector('.ashby-application-form-question-title, label')?.textContent || '').replace(/\\s+/g, ' ').trim()")
                    req = bool(ent.locator('[class*="_required_"]').count() > 0)
                    plan = lookup_field_value(q_lab, "", "boolean", packet)
                    act = plan.get("action")
                    if act in ("upload", "skip_voluntary", "skip_optional"):
                        skipped.append({"label": q_lab, "reason": act})
                        continue
                    if act == "human_consent":
                        human_gates.append({"kind": "consent", "label": q_lab})
                        continue
                    if act == "ask_human" or not plan.get("value"):
                        if req:
                            unmatched_req.append({"label": q_lab, "name": "", "type": "boolean"})
                        continue
                    hits = PR.check(plan["value"], rules)
                    if hits:
                        failed.append({"label": q_lab, "error": "Blocked by profile rule: %s" % hits[0]["phrase"]})
                        continue
                    val_s = str(plan["value"])
                    want_yes = bool(re.match(r"^(yes|true|i am|authorized)\b", val_s, re.I))
                    want_no = bool(re.match(r"^(no|false|never|none|not)\b", val_s, re.I))
                    target_idx = (0 if t0 == "yes" else 1) if want_yes else ((0 if t0 == "no" else 1) if want_no else None)
                    if target_idx is not None:
                        if not dry_run:
                            btns.nth(target_idx).click(timeout=2000)
                        mk = plan.get("match_kind") or "exact"
                        filled.append({"label": q_lab, "source": plan.get("source"), "method": "ashby_toggle", "verified": True, "match_kind": mk, "flagged": bool(plan.get("needs_review") or mk in ("substring", "fuzzy"))})
                    elif req:
                        failed.append({"label": q_lab, "error": "Yes/No toggle did not match '%s'" % val_s})
            except Exception:
                pass

            # Consent checkboxes (native + sr-only with visible label + ARIA [role='checkbox'] + packet field_plan) — NEVER check!
            try:
                cbs = fr.locator("input[type='checkbox'], [role='checkbox']")
                seen_cb = set()
                for i in range(min(cbs.count(), 50)):
                    cb = cbs.nth(i)
                    vis_or_lbl = cb.is_visible() or bool(cb.evaluate("el => { const l = el.closest('label'); if (!l) return false; const r = l.getBoundingClientRect(); return r.width > 1 && r.height > 1; }"))
                    if not vis_or_lbl:
                        continue
                    clab = read_field_label(cb)
                    cnm = cb.get_attribute("name") or ""
                    fp_consent = any(
                        fp.get("action") == "human_consent" and (
                            (cnm and fp.get("name") and fp["name"].lower() == cnm.lower())
                            or (clab and fp.get("label") and _norm(fp["label"]) == _norm(clab))
                        )
                        for fp in (packet.get("field_plan") or [])
                    )
                    if AF.CONSENT_RE.search(clab) or AF.CONSENT_RE.search(cnm) or fp_consent:
                        ck = _norm(clab or cnm)
                        if ck and ck in seen_cb:
                            continue
                        if ck:
                            seen_cb.add(ck)
                        human_gates.append({"kind": "consent", "label": clab or cnm})
            except Exception:
                pass

        # STEP 3: Final full-form readback audit for this step
        if not dry_run and filled_audit:
            time.sleep(0.25)
            for loc, expected, itype, lab, entry in filled_audit:
                try:
                    cur = loc.input_value(timeout=1000)
                    if _norm_compare(cur, itype) != _norm_compare(expected, itype):
                        entry["verified"] = False
                        failed.append({"label": lab, "error": "Reverted after blur on final readback audit"})
                except Exception:
                    pass

        # STEP 3B: Bounded multi-step wizard advance (ONLY if clean step, 0 gates, NOT review/submit!)
        can_advance = (
            not dry_run
            and step < step_limit
            and len(failed) == step_failed_start
            and len(unmatched_req) == step_unmatched_start
            and len(human_gates) == step_gates_start
            and len(unapproved_ai) == step_ai_start
            and not is_review_or_submit_step(page)
        )
        if not can_advance:
            break
        next_loc, next_label = find_safe_next_button(page)
        if next_loc is None:
            break
        before_sig = dom_step_signature(page)
        try:
            next_loc.click(timeout=3000)
            time.sleep(1.8)
        except Exception:
            break
        after_sig = dom_step_signature(page)
        if after_sig == before_sig or after_sig in visited_sigs:
            break

    # STEP 4: Screenshot + LOUD fail-closed report back to JCC (NEVER clicks Submit!)
    shot_name = None
    shot_err = None
    if not dry_run:
        try:
            png = page.screenshot(full_page=True)
            durl = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
            sres = api_call(base, "/api/jobs/%s/screenshots" % ref, method="POST", body={
                "data_url": durl,
                "caption": "Form pre-filled to review (NOT submitted)",
            })
            shot_name = sres.get("filename")
        except Exception as e:
            shot_err = str(e)
            sys.stderr.write("  [%s] screenshot upload warning: %s\n" % (ref, shot_err))

    for q_ai in unapproved_ai:
        failed.append({"label": q_ai, "error": "Flagged AI draft requires cockpit approval before autofill"})

    strict_ok = (not failed) and (not unmatched_req) and (bool(filled) or bool(uploaded))
    report_body = {
        "ok": strict_ok,
        "ats": packet.get("ats"),
        "wizard_steps": wizard_steps_walked,
        "url": page.url,
        "filled": filled,
        "uploaded": uploaded,
        "failed": failed,
        "skipped": skipped,
        "unmatched_required": unmatched_req,
        "pending_ai_skipped": unapproved_ai,
        "blockers": [],
        "human_gates": human_gates,
        "screenshot": shot_name,
        "submitted": False,
    }
    if not dry_run:
        res_rep = api_call(base, "/api/jobs/%s/fill-report" % ref, method="POST", body=report_body)
        return {
            "ref": ref,
            "ok": res_rep.get("ok", strict_ok),
            "hand_fill_needed": res_rep.get("hand_fill_needed", not strict_ok),
            "wizard_steps": wizard_steps_walked,
            "learned_count": res_rep.get("learned_count", 0),
            "reasons": res_rep.get("reasons") or [],
            "url": page.url,
            "uploaded": uploaded,
            "filled_count": len(filled),
            "failed_count": len(failed),
            "unmatched_required_count": len(unmatched_req),
            "human_gates": human_gates,
            "screenshot": shot_name,
            "submitted": False,
        }
    return dict(report_body, ref=ref, hand_fill_needed=not strict_ok)


def main():
    p = argparse.ArgumentParser(description="Fill ATS forms to the review page in Chrome/Brave over Tailscale (never submits; fails loudly).")
    p.add_argument("refs", nargs="*", help="job ref(s) to prepare (e.g. J-506 J-336)")
    p.add_argument("--batch", type=int, default=0, help="prepare top N ready roles from the apply queue instead of naming refs")
    p.add_argument("--url", default=default_server_url(), help="JCC server URL (default: NJC_URL / config public_url / localhost)")
    p.add_argument("--cdp", default=os.environ.get("NJC_CHROME_CDP") or "", help="connect to running Chrome/Brave CDP URL, e.g. http://127.0.0.1:9222")
    p.add_argument("--profile-dir", default=os.path.expanduser("~/.cache/njc-browser"), help="persistent browser profile dir when --cdp is not used")
    p.add_argument("--pdf-cache", default=os.path.expanduser("~/.cache/njc-pdfs"), help="persistent local cache for downloaded PDFs (never deleted mid-review)")
    p.add_argument("--no-prepare", action="store_true", help="skip auto-preparing CV + cover letter PDFs before opening form")
    p.add_argument("--force", action="store_true", help="allow inactive or paused roles for --dry-run inspection only")
    p.add_argument("--dry-run", action="store_true", help="inspect fields and print fill plan without modifying form inputs")
    p.add_argument("--max-steps", type=int, default=MAX_WIZARD_STEPS, help="max wizard Next/Continue pages to walk (default %d; stops at Review)" % MAX_WIZARD_STEPS)
    p.add_argument("--no-wizard", action="store_true", help="disable multi-step Next/Continue advancing (fill single page only)")
    p.add_argument("--keep-open", action="store_true", help="when launching a browser profile, wait until Enter before closing")
    args = p.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit(
            "Playwright is not installed in this Python environment.\n"
            "Run with uv (zero global install):  uv run --with playwright python3 builder/form_filler.py ...\n"
            "Or install the NixNet Job Command Chrome/Brave Extension from %s/identity" % args.url
        )

    refs = list(args.refs)
    if not refs and args.batch > 0:
        jobs = api_call(args.url, "/api/jobs?status=To%20apply")
        refs = [j["ref"] for j in jobs if j.get("stretch") not in (True, 1, "true", "1")
                and not j.get("company_paused") and "ready" in (j.get("blocker_tags") or [])][:args.batch]
    if not refs:
        raise SystemExit("Pass one or more job refs (e.g. J-506) or --batch N.")

    results = []
    with sync_playwright() as pw:
        if args.cdp:
            browser = pw.chromium.connect_over_cdp(args.cdp)
            context = browser.contexts[0] if browser.contexts else browser.new_context()
        else:
            if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") or platform.system() in ("Darwin", "Windows")):
                raise SystemExit("No desktop display available on this headless host. Run form_filler.py on a desktop Tailscale client (or use the Chrome Extension).")
            os.makedirs(args.profile_dir, exist_ok=True)
            context = pw.chromium.launch_persistent_context(
                args.profile_dir,
                headless=False,
                viewport={"width": 1400, "height": 960},
            )

        for ref in refs:
            print("\n=== Autofilling %s via %s ===" % (ref, args.url))
            try:
                res = fill_one_job(
                    context, args.url, ref, args.pdf_cache,
                    dry_run=args.dry_run, force=args.force, prepare_first=not args.no_prepare,
                    max_steps=1 if args.no_wizard else args.max_steps,
                )
            except Exception as e:
                res = {"ref": ref, "ok": False, "hand_fill_needed": True, "error": str(e)}
            results.append(res)
            print(json.dumps(res, indent=2))
            if res.get("ok"):
                print("  [READY FOR REVIEW] %s — STOPPED BEFORE SUBMIT. Review & click Submit yourself." % ref)
            else:
                print("  [HAND FILL NEEDED] %s — %s" % (ref, "; ".join(res.get("reasons") or [res.get("error") or "failed"])))

        if not args.cdp and (args.keep_open or not args.dry_run):
            try:
                input("\nBrowser tabs are waiting on the review page(s). Read & click Submit yourself, then press Enter to close...")
            except (EOFError, KeyboardInterrupt):
                pass
            context.close()

    hand_fill = [r for r in results if not r.get("ok")]
    if hand_fill:
        print("\nLOUD SUMMARY — %d of %d roles NEED HAND FILL:" % (len(hand_fill), len(results)))
        for r in hand_fill:
            print("  - %s: %s" % (r["ref"], "; ".join(r.get("reasons") or [r.get("error") or "failed"])))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
