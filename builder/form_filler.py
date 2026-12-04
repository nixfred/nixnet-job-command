#!/usr/bin/env python3
"""Live Chrome/Brave ATS form filler for NixNet Job Command.

Connects to your signed-in Chrome or Brave browser via CDP (--cdp http://127.0.0.1:9222)
OR launches a persistent user profile (--profile-dir ~/.cache/njc-browser), reads the
job's pre-flight Application Packet (GET /api/jobs/<ref>/packet), fills the form up to
the final review page, uploads the tailored PDF resume, takes a verification screenshot,
logs activity to NixNet Job Command, and STOPS for you to read and click Submit.

Hard-coded safety gates (cannot be overridden):
  - NEVER clicks Submit / Apply / Send Application.
  - NEVER checks consent, privacy, declaration, arbitration, or background-check boxes.
  - NEVER fills voluntary demographic / EEO fields.
  - NEVER solves or works around CAPTCHAs, Cloudflare Turnstile, or login walls.

Requires Playwright (`pip install playwright` or `uv run --with playwright python3 builder/form_filler.py ...`).
Not imported by app/server.py (`make run` stays stdlib-only).
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import random
import re
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import quote

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "app"))

import autofill as AF  # noqa: E402


BLOCKER_PATTERNS = [
    ("captcha", re.compile(r"verify you are human|complete the captcha|i'm not a robot|recaptcha|hcaptcha|turnstile|additional verification required", re.I)),
    ("login", re.compile(r"sign in to continue|log in to apply|create an account to apply|please sign in", re.I)),
    ("closed", re.compile(r"no longer accepting applications|this job (is|has) (expired|closed)|position has been filled|job not found", re.I)),
]


def api_call(base, path, method="GET", body=None, actor="form-filler", timeout=60):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"X-Actor": actor, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base.rstrip("/") + path, data=data, method=method, headers=headers)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        raw = r.read()
        ct = r.headers.get("Content-Type") or ""
        if "json" in ct:
            return json.loads(raw.decode("utf-8", "replace"))
        return raw


def materialize_resume_pdf(base, packet, temp_dir):
    """Return a local path to the job's tailored PDF (downloading from JCC if running on another host)."""
    res = packet.get("resume") or {}
    local = res.get("pdf_path")
    if local and os.path.isfile(local):
        return local
    fn = res.get("filename")
    if fn and fn.lower().endswith(".pdf") and res.get("tailored"):
        try:
            blob = api_call(base, "/api/resumes/file/" + quote(fn), method="GET")
            if isinstance(blob, (bytes, bytearray)) and blob[:5] == b"%PDF-":
                dest = os.path.join(temp_dir, fn)
                with open(dest, "wb") as f:
                    f.write(blob)
                return dest
        except Exception:
            pass
    return None


def materialize_cover_pdf(base, packet, temp_dir):
    cl = packet.get("cover_letter") or {}
    local = cl.get("pdf_path")
    if local and os.path.isfile(local):
        return local
    fn = cl.get("filename")
    if fn and fn.lower().endswith(".pdf") and cl.get("generated"):
        try:
            blob = api_call(base, "/api/resumes/file/" + quote(fn), method="GET")
            if isinstance(blob, (bytes, bytearray)) and blob[:5] == b"%PDF-":
                dest = os.path.join(temp_dir, fn)
                with open(dest, "wb") as f:
                    f.write(blob)
                return dest
        except Exception:
            pass
    return None


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def lookup_field_value(label, name, ftype, packet):
    """Resolve a live DOM field using packet.field_plan -> packet.identity -> packet.custom_answers."""
    if AF.VOLUNTARY_EEO_RE.search(label) or AF.VOLUNTARY_EEO_RE.search(name):
        return {"action": "skip_voluntary", "value": "", "source": "policy:voluntary_eeo"}
    if AF.CONSENT_RE.search(label) or AF.CONSENT_RE.search(name):
        return {"action": "human_consent", "value": "", "source": "policy:human_consent"}

    n_label = _norm(label)
    n_name = _norm(name)
    for fp in packet.get("field_plan") or []:
        if fp.get("action") in ("skip_voluntary", "human_consent"):
            if (name and fp.get("name") == name) or (n_label and _norm(fp.get("label")) == n_label):
                return fp
        if name and fp.get("name") and fp["name"].lower() == name.lower():
            return fp
        if n_label and fp.get("label") and _norm(fp["label"]) == n_label:
            return fp

    # Fallback: match against identity & custom answers when form wasn't pre-crawled (e.g. Ashby/Lever/custom ATS)
    val, src = AF._identity_match(label, name, packet.get("identity") or {})
    if val:
        return {"action": "fill", "value": val, "source": src}
    val, src, rev = AF._fact_or_library_match(label, [], [], [], packet.get("custom_answers"))
    if val:
        return {"action": "fill", "value": val, "source": src, "needs_review": rev}
    return {"action": "unmatched", "value": "", "source": "none"}


def set_input_three_ways(page, loc, value, is_textarea=False):
    """Up to 3 React/ATS-safe input methods with readback verification (per AGENTS.md + docs/ats-notes.md)."""
    val = str(value)
    # Method 1: Playwright native fill
    try:
        loc.scroll_into_view_if_needed(timeout=2000)
        loc.fill(val, timeout=3000)
        loc.evaluate("el => el.dispatchEvent(new Event('change', {bubbles: true}))")
        if (loc.input_value(timeout=1500) or "").strip() == val.strip():
            return True, "fill"
    except Exception:
        pass

    # Method 2: React native value setter + input/change/blur events
    try:
        loc.evaluate(
            """(el, v) => {
                const proto = el.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
                const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
                if (setter) setter.call(el, v); else el.value = v;
                el.dispatchEvent(new Event('input', {bubbles: true}));
                el.dispatchEvent(new Event('change', {bubbles: true}));
                el.dispatchEvent(new Event('blur', {bubbles: true}));
            }""",
            val,
        )
        if (loc.input_value(timeout=1500) or "").strip() == val.strip():
            return True, "native_setter"
    except Exception:
        pass

    # Method 3: Click + select-all + natural human-cadence typing
    try:
        loc.click(timeout=2000)
        page.keyboard.press("Control+A")
        page.keyboard.press("Meta+A")
        page.keyboard.press("Backspace")
        delay = 8 if (is_textarea or len(val) > 80) else random.randint(16, 36)
        loc.type(val, delay=delay, timeout=max(5000, len(val) * 60))
        loc.evaluate("el => el.dispatchEvent(new Event('blur', {bubbles: true}))")
        if (loc.input_value(timeout=1500) or "").strip() == val.strip():
            return True, "typed"
    except Exception:
        pass

    return False, "failed_after_3_methods"


def read_field_label(loc):
    """Extract the human-readable label for a form control across Greenhouse, Ashby, Lever, and standard HTML."""
    try:
        return loc.evaluate("""el => {
            const clean = s => (s || '').replace(/\\s+/g, ' ').trim();
            if (el.id) {
                const lbl = document.querySelector('label[for="' + CSS.escape(el.id) + '"]');
                if (lbl) return clean(lbl.innerText);
            }
            const aria = el.getAttribute('aria-label');
            if (aria) return clean(aria);
            const ariaBy = el.getAttribute('aria-labelledby');
            if (ariaBy) {
                const txt = ariaBy.split(/\\s+/).map(id => document.getElementById(id)?.innerText || '').join(' ');
                if (clean(txt)) return clean(txt);
            }
            const wrap = el.closest('label, .ashby-application-form-field-entry, .field, .application-question, [data-field], .form-group');
            if (wrap) {
                const l = wrap.querySelector('label, .ashby-application-form-question-title, legend, h4, .label');
                if (l) return clean(l.innerText);
            }
            return clean(el.getAttribute('placeholder') || el.getAttribute('name') || '');
        }""")
    except Exception:
        return ""


def check_page_blockers(page):
    """Detect CAPTCHA, Turnstile, login wall, or expired posting. Never bypasses."""
    try:
        txt = (page.inner_text("body") or "")[:8000]
    except Exception:
        txt = ""
    for kind, rx in BLOCKER_PATTERNS:
        m = rx.search(txt)
        if m:
            return kind, m.group(0)
    # Check visible iframes for reCAPTCHA / hCaptcha / Turnstile
    for frame in page.frames:
        u = (frame.url or "").lower()
        if any(k in u for k in ("recaptcha", "hcaptcha", "challenges.cloudflare.com")):
            return "captcha", "Detected anti-bot challenge frame (%s)" % u[:80]
    return None, None


def fill_one_job(context, base, ref, temp_dir, dry_run=False):
    packet = api_call(base, "/api/jobs/%s/packet" % ref)
    url = packet.get("apply_url") or packet.get("posting_url")
    if not url:
        return {"ref": ref, "ok": False, "error": "Job has no apply_url"}

    resume_pdf = materialize_resume_pdf(base, packet, temp_dir)
    cover_pdf = materialize_cover_pdf(base, packet, temp_dir)
    page = context.new_page()
    page.goto(url, wait_until="domcontentloaded", timeout=30000)
    time.sleep(2.5)

    # Ashby job pages sometimes land on Overview with an "Apply" tab to reveal the form.
    if "jobs.ashbyhq.com" in page.url and not page.url.rstrip("/").endswith("/application"):
        try:
            apply_tab = page.locator("a[href$='/application'], button:has-text('Apply for this job')").first
            if apply_tab.is_visible(timeout=2000):
                apply_tab.click()
                time.sleep(2.0)
        except Exception:
            pass

    blocker, detail = check_page_blockers(page)
    if blocker:
        msg = "Stopped on %s (%s). Left open for candidate." % (blocker, detail)
        print("  [%s] %s" % (ref, msg))
        if not dry_run:
            api_call(base, "/api/jobs/%s/activity" % ref, method="POST", body={"text": "Form filler paused: " + msg})
        return {"ref": ref, "ok": False, "blocker": blocker, "detail": detail, "url": page.url}

    filled, skipped, failed, uploaded = [], [], [], []

    # 1. File uploads (tailored resume PDF + optional cover letter PDF)
    file_inputs = page.locator("input[type='file']")
    for i in range(file_inputs.count()):
        loc = file_inputs.nth(i)
        label = read_field_label(loc)
        name = loc.get_attribute("name") or ""
        if AF.COVER_UPLOAD_RE.search(label + " " + name):
            if cover_pdf and not dry_run:
                try:
                    loc.set_input_files(cover_pdf)
                    uploaded.append({"label": label or "Cover letter", "file": os.path.basename(cover_pdf)})
                except Exception as e:
                    failed.append({"label": label or "Cover letter", "error": str(e)})
            continue
        if resume_pdf and not dry_run:
            try:
                loc.set_input_files(resume_pdf)
                uploaded.append({"label": label or "Resume", "file": os.path.basename(resume_pdf)})
            except Exception as e:
                failed.append({"label": label or "Resume", "error": str(e)})

    # 2. Visible text / email / tel / url / number inputs and textareas
    controls = page.locator("input:not([type='hidden']):not([type='file']):not([type='submit']):not([type='button']):not([type='checkbox']):not([type='radio']), textarea")
    for i in range(controls.count()):
        loc = controls.nth(i)
        try:
            if not loc.is_visible():
                continue
        except Exception:
            continue
        label = read_field_label(loc)
        name = loc.get_attribute("name") or ""
        tag = (loc.evaluate("el => el.tagName") or "INPUT").lower()
        ftype = "textarea" if tag == "textarea" else (loc.get_attribute("type") or "text").lower()
        plan = lookup_field_value(label, name, ftype, packet)
        act = plan.get("action")

        if act in ("skip_voluntary", "human_consent"):
            skipped.append({"label": label or name, "reason": act})
            continue
        if act not in ("fill", "select") or not (plan.get("value") or "").strip():
            skipped.append({"label": label or name, "reason": "unmatched_or_missing"})
            continue
        if dry_run:
            filled.append({"label": label or name, "source": plan.get("source"), "method": "dry_run"})
            continue

        ok, method = set_input_three_ways(page, loc, plan["value"], is_textarea=(tag == "textarea"))
        if ok:
            filled.append({"label": label or name, "source": plan.get("source"), "method": method})
        else:
            failed.append({"label": label or name, "source": plan.get("source"), "error": method})

    # 3. Native <select> dropdowns (non-EEO, non-consent only)
    selects = page.locator("select")
    for i in range(selects.count()):
        loc = selects.nth(i)
        try:
            if not loc.is_visible():
                continue
        except Exception:
            continue
        label = read_field_label(loc)
        name = loc.get_attribute("name") or ""
        plan = lookup_field_value(label, name, "select", packet)
        if plan.get("action") in ("skip_voluntary", "human_consent") or not plan.get("value"):
            skipped.append({"label": label or name, "reason": plan.get("action") or "unmatched"})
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
            else:
                skipped.append({"label": label or name, "reason": "no_option_match"})
        except Exception as e:
            failed.append({"label": label or name, "error": str(e)})

    # 4. Verification screenshot + activity log (NEVER clicks Submit!)
    shot_name = None
    if not dry_run:
        try:
            png = page.screenshot(full_page=True)
            durl = "data:image/png;base64," + base64.b64encode(png).decode("ascii")
            sres = api_call(base, "/api/jobs/%s/screenshots" % ref, method="POST", body={
                "data_url": durl,
                "caption": "Form pre-filled to review (NOT submitted)",
            })
            shot_name = sres.get("filename")
        except Exception:
            pass
        summary_line = (
            "Prepared form in browser (%s). Uploaded: %s. Filled %d fields, left %d untouched (consent/voluntary/unmatched), %d failed. "
            "Stopped on review page for candidate to read and click Submit."
            % (
                page.url,
                ", ".join(u["file"] for u in uploaded) or "none",
                len(filled),
                len(skipped),
                len(failed),
            )
        )
        api_call(base, "/api/jobs/%s/activity" % ref, method="POST", body={"text": summary_line})
        api_call(base, "/api/jobs/%s" % ref, method="PATCH", body={"next_action": "Read the filled review page and click Submit"})

    return {
        "ref": ref,
        "ok": True,
        "url": page.url,
        "uploaded": uploaded,
        "filled_count": len(filled),
        "skipped_count": len(skipped),
        "failed_count": len(failed),
        "filled": filled,
        "skipped": skipped,
        "failed": failed,
        "screenshot": shot_name,
        "submitted": False,
    }


def main():
    p = argparse.ArgumentParser(description="Fill ATS forms to the review page in your signed-in Chrome/Brave browser (never submits).")
    p.add_argument("refs", nargs="*", help="job ref(s) to prepare (e.g. J-506 J-336)")
    p.add_argument("--batch", type=int, default=0, help="prepare top N ready roles from the apply queue instead of naming refs")
    p.add_argument("--url", default=os.environ.get("NJC_URL") or "http://127.0.0.1:%s" % (os.environ.get("NJC_PORT") or 8742))
    p.add_argument("--cdp", default=os.environ.get("NJC_CHROME_CDP") or "", help="connect to running Chrome/Brave CDP URL, e.g. http://127.0.0.1:9222")
    p.add_argument("--profile-dir", default=os.path.expanduser("~/.cache/njc-browser"), help="persistent browser profile dir when --cdp is not used")
    p.add_argument("--dry-run", action="store_true", help="inspect fields and print fill plan without modifying form inputs")
    p.add_argument("--keep-open", action="store_true", help="when launching a browser profile, wait until Enter before closing")
    args = p.parse_args()

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        raise SystemExit(
            "Playwright is not installed in this Python environment.\n"
            "Run with uv (zero global install):  uv run --with playwright python3 builder/form_filler.py ...\n"
            "Or connect via your coding agent's built-in browser tool (/job-pick-and-prepare)."
        )

    refs = list(args.refs)
    if not refs and args.batch > 0:
        jobs = api_call(args.url, "/api/jobs?status=To%20apply")
        refs = [j["ref"] for j in jobs if not j.get("stretch") and not j.get("company_paused")][:args.batch]
    if not refs:
        raise SystemExit("Pass one or more job refs (e.g. J-506) or --batch N.")

    with tempfile.TemporaryDirectory(prefix="njc-fill-") as temp_dir:
        with sync_playwright() as pw:
            browser = None
            if args.cdp:
                browser = pw.chromium.connect_over_cdp(args.cdp)
                context = browser.contexts[0] if browser.contexts else browser.new_context()
            else:
                os.makedirs(args.profile_dir, exist_ok=True)
                context = pw.chromium.launch_persistent_context(
                    args.profile_dir,
                    headless=False,
                    viewport={"width": 1400, "height": 960},
                )

            for ref in refs:
                print("\n=== Preparing %s ===" % ref)
                res = fill_one_job(context, args.url, ref, temp_dir, dry_run=args.dry_run)
                print(json.dumps(res, indent=2))
                print("STOPPED AT REVIEW: nothing was submitted, no consent accepted, no EEO filled.")

            if not args.cdp and (args.keep_open or not args.dry_run):
                input("\nBrowser tabs are waiting on the review page(s). Read & click Submit yourself, then press Enter to close...")
                context.close()


if __name__ == "__main__":
    main()
