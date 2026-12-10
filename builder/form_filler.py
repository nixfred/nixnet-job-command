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
from urllib.parse import quote

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "app"))

import autofill as AF  # noqa: E402
import config as CFG_MOD  # noqa: E402
import profile_rules as PR  # noqa: E402


OTHER_UPLOAD_RE = re.compile(r"\b(transcript|portfolio|work\s+sample|writing\s+sample|photo|headshot|certificate|reference|additional\s+doc)\b", re.I)
CLOSED_RE = re.compile(r"no longer accepting applications|this job (is|has) (expired|closed)|position has been filled|job not found", re.I)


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
    fn = os.path.basename(info.get("filename") or fallback_name)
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


def lookup_field_value(label, name, ftype, packet):
    """Resolve a live DOM field using the self-contained server packet (never client-local profile.json!)."""
    clean_lab = AF._clean_label(label)
    if AF.VOLUNTARY_EEO_RE.search(clean_lab) or AF.VOLUNTARY_EEO_RE.search(name):
        return {"action": "skip_voluntary", "value": "", "source": "policy:voluntary_eeo"}
    if AF.CONSENT_RE.search(clean_lab) or AF.CONSENT_RE.search(name):
        return {"action": "human_consent", "value": "", "source": "policy:human_consent"}

    n_label = _norm(clean_lab)
    for fp in packet.get("field_plan") or []:
        if name and fp.get("name") and fp["name"].lower() == name.lower():
            return fp
        if n_label and fp.get("label") and _norm(fp["label"]) == n_label:
            return fp

    # Cover letter textarea directly from packet
    if ftype == "textarea" and AF.COVER_UPLOAD_RE.search(clean_lab):
        cl_text = ((packet.get("cover_letter") or {}).get("text") or "").strip()
        if cl_text:
            return {"action": "fill", "value": cl_text, "source": "cover_letter_text"}

    # Full packet matching: identity -> job_answers -> facts -> answers_lib -> custom_answers
    val, src = AF._identity_match(clean_lab, name, packet.get("identity") or {})
    if val:
        return {"action": "fill", "value": val, "source": src}
    val, src, rev = AF._fact_or_library_match(
        clean_lab,
        packet.get("facts") or [],
        packet.get("job_answers") or [],
        packet.get("answers_lib") or [],
        packet.get("custom_answers"),
    )
    if val:
        return {"action": "fill", "value": val, "source": src, "needs_review": rev}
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
                if (l && l !== el && clean(l.innerText)) return clean(l.innerText);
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

    # Method 1: React native setter + _valueTracker reset + InputEvent + blur
    try:
        loc.scroll_into_view_if_needed(timeout=2000)
        loc.evaluate(
            """(el, v) => {
                el.focus();
                const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
                if (el._valueTracker && typeof el._valueTracker.setValue === 'function') {
                    el._valueTracker.setValue('__njc__' + Math.random());
                }
                if (setter) setter.call(el, v); else el.value = v;
                try { el.dispatchEvent(new InputEvent('input', {bubbles: true, cancelable: true, data: v, inputType: 'insertText'})); }
                catch { el.dispatchEvent(new Event('input', {bubbles: true})); }
                el.dispatchEvent(new Event('change', {bubbles: true}));
                el.dispatchEvent(new Event('blur', {bubbles: true}));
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
    """Fill React-Select / ARIA combobox by opening menu, typing query, and clicking matching option."""
    try:
        loc.scroll_into_view_if_needed(timeout=2000)
        loc.click(timeout=2000)
        loc.fill(str(value), timeout=2000)
        loc.press("ArrowDown")
        time.sleep(0.35)
        opt_locs = frame.locator('[role="option"], [class*="-option"], ul[role="listbox"] li')
        opts = []
        for i in range(min(opt_locs.count(), 40)):
            ol = opt_locs.nth(i)
            try:
                if ol.is_visible():
                    opts.append({"label": (ol.inner_text() or "").strip(), "value": str(i)})
            except Exception:
                continue
        hit = AF._match_option(value, opts)
        if hit:
            opt_locs.nth(int(hit["value"])).click(timeout=2000)
            time.sleep(0.12)
            return True, "combobox"
        loc.press("Escape")
        return False, "no_combobox_option_match"
    except Exception as e:
        return False, str(e)


def check_page_blockers(page):
    """Detect REAL visible blocking CAPTCHA challenges, login walls, or expired postings (ignoring passive v3 footers)."""
    blockers = []
    # Check visible interactive challenge iframes (bframe / hCaptcha challenge / Turnstile challenge)
    for fr in page.frames:
        u = (fr.url or "").lower()
        if any(k in u for k in ("recaptcha/api2/bframe", "recaptcha/enterprise/bframe", "hcaptcha.com/captcha", "challenges.cloudflare.com/cdn-cgi")):
            try:
                fe = fr.frame_element()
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
    # Login wall: visible password input with no visible file upload or application name fields
    has_pw = False
    has_form = False
    for fr in page.frames:
        try:
            if fr.locator('input[type="password"]').count() > 0:
                for i in range(fr.locator('input[type="password"]').count()):
                    if fr.locator('input[type="password"]').nth(i).is_visible():
                        has_pw = True
            if fr.locator('input[type="file"]').count() > 0:
                has_form = True
        except Exception:
            continue
    if has_pw and not has_form:
        blockers.append({"kind": "login", "detail": "Portal sign-in required — use 1Password on your client to sign in first."})
    return blockers


def fill_one_job(context, base, ref, cache_dir, dry_run=False, force=False, prepare_first=True):
    if prepare_first and not dry_run:
        api_call(base, "/api/jobs/%s/prepare" % ref, method="POST", body={
            "crawl": True, "tailor": True, "cover_letter": True, "render_pdf": True, "force_answers": False, "reveal": False,
        })
    packet = api_call(base, "/api/jobs/%s/packet" % ref)
    if not force:
        if packet.get("status") in ("Applied", "Closed", "Withdrawn", "Rejected"):
            return {"ref": ref, "ok": False, "error": "Job status is %s (pass --force to override)" % packet.get("status")}
        if packet.get("company_paused"):
            return {"ref": ref, "ok": False, "error": "Company is paused by apply cap or skip list (pass --force to override)"}

    url = packet.get("apply_url") or packet.get("posting_url")
    if not url:
        return {"ref": ref, "ok": False, "error": "Job has no apply_url"}

    resume_pdf, res_err = materialize_pdf(base, packet.get("resume"), cache_dir, "%s_Resume.pdf" % ref)
    cover_pdf, cl_err = materialize_pdf(base, packet.get("cover_letter"), cache_dir, "%s_CoverLetter.pdf" % ref)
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

    blockers = check_page_blockers(page)
    if blockers:
        rep = {"ok": False, "ats": packet.get("ats"), "url": page.url, "blockers": blockers, "filled": [], "uploaded": [], "failed": [], "unmatched_required": []}
        if not dry_run:
            api_call(base, "/api/jobs/%s/fill-report" % ref, method="POST", body=rep)
        return {"ref": ref, "ok": False, "hand_fill_needed": True, "blockers": blockers, "url": page.url}

    filled, skipped, failed, uploaded, unmatched_req, human_gates = [], [], [], [], [], []
    filled_audit = []
    if res_err:
        failed.append({"label": "Resume PDF fetch", "error": res_err})

    # Inspect ALL frames (top page + embedded Greenhouse/iCIMS/Ashby/Lever iframes!)
    frames = [page.main_frame] + [fr for fr in page.frames if fr != page.main_frame]

    # STEP 1: Upload Resume PDF + Cover Letter PDF FIRST!
    resume_done = False
    cover_done = False
    for fr in frames:
        try:
            file_inputs = fr.locator("input[type='file']")
            cnt = file_inputs.count()
        except Exception:
            continue
        for i in range(cnt):
            loc = file_inputs.nth(i)
            label = read_field_label(loc)
            name = loc.get_attribute("name") or ""
            combo = (label + " " + name).strip()
            if AF.COVER_UPLOAD_RE.search(combo):
                if cover_pdf and not cover_done and not dry_run:
                    try:
                        loc.set_input_files(cover_pdf)
                        cover_done = True
                        uploaded.append({"label": label or "Cover Letter", "file": os.path.basename(cover_pdf)})
                    except Exception as e:
                        failed.append({"label": label or "Cover Letter", "error": str(e)})
                continue
            if OTHER_UPLOAD_RE.search(combo) and not AF.RESUME_UPLOAD_RE.search(combo):
                skipped.append({"label": label or name, "reason": "other_document_upload"})
                continue
            if resume_pdf and not resume_done and not dry_run:
                try:
                    loc.set_input_files(resume_pdf)
                    resume_done = True
                    uploaded.append({"label": label or "Resume", "file": os.path.basename(resume_pdf)})
                except Exception as e:
                    failed.append({"label": label or "Resume", "error": str(e)})

    if resume_done:
        # Let async ATS resume parser finish before filling verified fields
        time.sleep(2.5)

    # STEP 2: Fill controls across all frames
    for fr in frames:
        try:
            controls = fr.locator("input:not([type='hidden']):not([type='file']):not([type='submit']):not([type='button']):not([type='checkbox']):not([type='radio']):not([type='password']), textarea")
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

            if act == "skip_voluntary":
                skipped.append({"label": label or name, "reason": act})
                continue
            if act == "human_consent":
                human_gates.append({"kind": "consent", "label": label or name})
                continue
            if act not in ("fill", "select") or not (plan.get("value") or "").strip():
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

            if is_combo:
                ok, method = fill_combobox(fr, loc, plan["value"])
            else:
                ok, method = set_input_three_ways(page, loc, plan["value"], is_textarea=(tag == "textarea"), itype=ftype)
                if ok:
                    filled_audit.append((loc, plan["value"], ftype, label or name))
            if ok:
                filled.append({"label": label or name, "source": plan.get("source"), "method": method})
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
            except Exception:
                continue
            label = read_field_label(loc)
            name = loc.get_attribute("name") or ""
            req = is_field_required(loc)
            plan = lookup_field_value(label, name, "select", packet)
            if plan.get("action") == "skip_voluntary":
                skipped.append({"label": label or name, "reason": "skip_voluntary"})
                continue
            if plan.get("action") == "human_consent":
                human_gates.append({"kind": "consent", "label": label or name})
                continue
            if not plan.get("value"):
                if req:
                    unmatched_req.append({"label": label or name, "name": name, "type": "select"})
                continue
            if dry_run:
                filled.append({"label": label or name, "source": plan.get("source"), "method": "dry_run_select"})
                continue
            try:
                opts = loc.evaluate("el => [...el.options].map(o => ({label: o.text.trim(), value: o.value}))")
                match = AF._match_option(plan["value"], opts)
                if match:
                    loc.select_option(value=match["value"])
                    filled.append({"label": label or name, "source": plan.get("source"), "method": "select"})
                elif req:
                    failed.append({"label": label or name, "error": "No select option matched '%s'" % plan["value"]})
            except Exception as e:
                failed.append({"label": label or name, "error": str(e)})

    # STEP 3: Final full-form readback audit (catch SPA fields that cleared on blur!)
    if not dry_run and filled_audit:
        time.sleep(0.25)
        for loc, expected, itype, lab in filled_audit:
            try:
                cur = loc.input_value(timeout=1000)
                if _norm_compare(cur, itype) != _norm_compare(expected, itype):
                    failed.append({"label": lab, "error": "Reverted after blur on final readback audit"})
            except Exception:
                pass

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

    strict_ok = (not failed) and (not unmatched_req) and (bool(filled) or bool(uploaded))
    report_body = {
        "ok": strict_ok,
        "ats": packet.get("ats"),
        "url": page.url,
        "filled": filled,
        "uploaded": uploaded,
        "failed": failed,
        "skipped": skipped,
        "unmatched_required": unmatched_req,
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
    p.add_argument("--force", action="store_true", help="fill even if status is Applied/Closed or company is paused")
    p.add_argument("--dry-run", action="store_true", help="inspect fields and print fill plan without modifying form inputs")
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
        refs = [j["ref"] for j in jobs if not j.get("stretch") and not j.get("company_paused")][:args.batch]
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
            input("\nBrowser tabs are waiting on the review page(s). Read & click Submit yourself, then press Enter to close...")
            context.close()

    hand_fill = [r for r in results if not r.get("ok")]
    if hand_fill:
        print("\nLOUD SUMMARY — %d of %d roles NEED HAND FILL:" % (len(hand_fill), len(results)))
        for r in hand_fill:
            print("  - %s: %s" % (r["ref"], "; ".join(r.get("reasons") or [r.get("error") or "failed"])))
        raise SystemExit(1)


if __name__ == "__main__":
    main()
