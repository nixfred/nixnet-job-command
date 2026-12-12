#!/usr/bin/env python3
"""Pre-flight Application Packet & deterministic form field mapper.

Combines:
  - candidate identity (choosing legal vs preferred name by ATS or job.onepassword_identity)
  - profile rules (never_say enforcement)
  - confirmed facts (from profile.json, settings, user.md)
  - answer library (non-review entries only)
  - job-specific custom answers
  - tailored per-job CV & cover letter paths + portable HTTP download URLs
  - pre-connect form probe status & hand-fill diagnostics

Produces a self-contained, rule-checked fill manifest (`build_packet`) that the Chrome/Chromium
extension, any coding agent, OR the Playwright form filler can execute straight to the Review page
from ANY Tailscale client without guessing a single answer or crossing consent/EEO/submit gates.

Stdlib only (Python 3.9+).
"""
from __future__ import annotations

import os
import re
from urllib.parse import quote

import custom_answers as CA
import profile_rules as PR
import user_md as UMD


# ATS platforms where legal name is preferred over preferred/nickname.
LEGAL_NAME_ATS = ("workday", "google", "microsoft", "github", "oracle", "taleo", "icims", "successfactors")

# Human-only gates: never auto-check or auto-accept (includes anti-bot "I am a human" attestations).
CONSENT_RE = re.compile(
    r"privacy|consent|certify|acknowledg|declar|arbitration|background\s+check|"
    r"terms\s+(of|and)|data\s+processing|gdpr|ccpa|agree\s+to|at-will|ai\s+in\s+evaluating|"
    r"automated\s+decision|non-?compete|post-?employment|sanctions|export\s+control|"
    r"human\s+being|automated\s+program",
    re.I,
)

# Voluntary demographic / EEO fields: always left blank by automation per AGENTS.md.
VOLUNTARY_EEO_RE = re.compile(
    r"\b(gender|sex|race|ethnic|hispanic|latino|latina|latinx|veteran|protected\s+veteran|"
    r"disability|disabled|pronouns?|sexual\s+orientation|lgbtq|transgender|eeo|eeoc|ofccp|"
    r"demographic|self-?identif)\b",
    re.I,
)

# File upload inputs.
RESUME_UPLOAD_RE = re.compile(r"\b(resume|cv|curriculum\s+vitae)\b", re.I)
COVER_UPLOAD_RE = re.compile(r"\bcover\s+letter\b", re.I)

# Clean trailing required markers (`*`, `(required)`, `[required]`) before matching labels.
LABEL_CLEAN_RE = re.compile(r"(?:\s*\*+\s*|\s*\((?:required|optional)\)\s*|\s*\[(?:required|optional)\]\s*)+$", re.I)

# Common timezone display labels from IANA zones (avoid hardcoding Eastern Time for all users).
TZ_LABELS = {
    "America/New_York": "Eastern Time",
    "America/Chicago": "Central Time",
    "America/Denver": "Mountain Time",
    "America/Los_Angeles": "Pacific Time",
    "Europe/London": "UK Time",
    "Europe/Berlin": "Central European Time",
    "UTC": "UTC",
}


def _clean_label(s):
    return LABEL_CLEAN_RE.sub("", re.sub(r"\s+", " ", str(s or "")).strip()).strip()


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", _clean_label(s).lower()).strip()


def _split_name(full_name):
    parts = [p for p in str(full_name or "").strip().split() if p]
    if not parts:
        return "", ""
    if len(parts) == 1:
        return parts[0], ""
    if len(parts) >= 3 and parts[-1].rstrip(".").lower() in ("jr", "sr", "ii", "iii", "iv"):
        return parts[0], " ".join(parts[-2:])
    return parts[0], parts[-1]


def _clean_linkedin_url(url):
    s = str(url or "").strip()
    if not s:
        return ""
    # Fix accidentally doubled slug (e.g. linkedin.com/in/handlehandle -> linkedin.com/in/handle)
    m = re.match(r"^(https?://(?:www\.)?linkedin\.com/in/)([A-Za-z0-9_-]{4,})\2/?$", s, re.I)
    if m:
        s = m.group(1) + m.group(2)
    return s


def _clean_website_url(url):
    s = str(url or "").strip()
    if not s:
        return ""
    return re.sub(r"^(https?://[^/]+)/ai/?$", r"\1", s, flags=re.I)


def build_identity_map(job, profile, identity_setting, cfg=None):
    """Structured contact & link fields, choosing legal vs preferred name for the job's ATS."""
    id_map, extra = UMD._extract_identity_map(profile, identity_setting)
    ats = str(job.get("ats") or "").lower()
    url = str(job.get("apply_url") or job.get("posting_url") or "").lower()
    op_hint = str(job.get("onepassword_identity") or "").lower()
    if "preferred" in op_hint:
        use_legal = False
    elif op_hint and (id_map.get("legal_name") or "").lower() in op_hint:
        use_legal = True
    else:
        use_legal = any(k in ats or k in url for k in LEGAL_NAME_ATS)

    legal = id_map.get("legal_name") or (cfg.legal_name if cfg else "") or id_map.get("name") or ""
    display = id_map.get("name") or (cfg.display_name if cfg else "") or legal
    pref_first = id_map.get("preferred_name") or (cfg.first_name if cfg else "") or _split_name(display)[0]
    first = id_map.get("first_name") or _split_name(legal)[0]
    last = id_map.get("last_name") or _split_name(legal)[1]
    suffix = id_map.get("suffix") or ""

    chosen_full = legal if use_legal else (display or legal)
    chosen_first = first if use_legal else (pref_first or first)
    chosen_last = (("%s %s" % (last, suffix)).strip() if (use_legal and suffix and suffix not in last) else last)

    full_address = ", ".join(p for p in (id_map.get("address"), id_map.get("city"), id_map.get("state"), id_map.get("zip")) if p)
    city_state = ", ".join(p for p in (id_map.get("city"), id_map.get("state")) if p) or id_map.get("location") or ""
    tz_name = (cfg.timezone if cfg else "") or (profile or {}).get("timezone") or ""
    tz_label = TZ_LABELS.get(tz_name) or ((cfg.timezone_label if cfg else "") or tz_name)

    return {
        "name_mode": "legal" if use_legal else "preferred",
        "onepassword_identity": job.get("onepassword_identity") or (legal if use_legal else ("%s (preferred name)" % display if display and display != legal else legal)),
        "full_name": chosen_full,
        "legal_name": legal,
        "preferred_name": pref_first,
        "first_name": chosen_first,
        "last_name": chosen_last,
        "email": id_map.get("email") or "",
        "phone": id_map.get("phone") or "",
        "address": id_map.get("address") or "",
        "full_address": full_address,
        "city": id_map.get("city") or "",
        "state": id_map.get("state") or "",
        "zip": id_map.get("zip") or "",
        "country": id_map.get("country") or "",
        "location": city_state,
        "timezone_label": tz_label,
        "job_title": id_map.get("job_title") or "",
        "linkedin": _clean_linkedin_url(id_map.get("linkedin") or ""),
        "github": id_map.get("github") or "",
        "portfolio": _clean_website_url(id_map.get("portfolio") or id_map.get("website") or ""),
        "website": _clean_website_url(id_map.get("website") or id_map.get("portfolio") or ""),
        "extra": {k: v for k, v, _ in extra},
    }


def _match_option(value, options):
    """Map a text answer to the closest option from a select/radio list, avoiding dangerous substring traps."""
    if not options or not value:
        return None
    val_low = str(value).strip().lower()
    val_norm = _norm(value)
    if not val_norm:
        return None

    # Ignore placeholder options like "-", "-- Select --", "Choose one"
    clean_opts = []
    for o in options:
        lab = str(o.get("label") or "").strip()
        ln = _norm(lab)
        if not ln or ln in ("select", "select one", "choose", "choose one", "please select", "none selected"):
            continue
        clean_opts.append((o, lab.lower(), ln))
    if not clean_opts:
        return None

    # 1. Exact label/value/normalized match
    for o, lab_low, ln in clean_opts:
        oval = str(o.get("value") or "").strip().lower()
        if lab_low == val_low or oval == val_low or ln == val_norm:
            return o

    # 2. Yes/No normalization (only auto-pick qualified "Yes - ..." if there is exactly ONE matching Yes/No option,
    #    or an exact "Yes"/"No" option — never guess between "Yes - US Citizen" vs "Yes - Visa").
    yn = None
    if re.match(r"^(yes|true|i am|authorized)\b", val_low):
        yn = "yes"
    elif re.match(r"^(no|false|never|none|not|i do not|i will not)\b", val_low):
        yn = "no"
    if yn:
        exact_yn = [o for o, _, ln in clean_opts if ln == yn]
        if exact_yn:
            return exact_yn[0]
        pref_yn = [(o, ln) for o, _, ln in clean_opts if ln.startswith(yn + " ")]
        if len(pref_yn) == 1:
            return pref_yn[0][0]
        if len(pref_yn) > 1:
            val_words = {w for w in val_norm.split() if len(w) > 2}
            scored = []
            for o, ln in pref_yn:
                ow = {w for w in ln.split() if len(w) > 2}
                scored.append((len(val_words & ow), o))
            scored.sort(key=lambda x: x[0], reverse=True)
            if scored and scored[0][0] > (scored[1][0] if len(scored) > 1 else 0):
                return scored[0][1]
            return None

    # 3. Safe whole-phrase/word-boundary containment (require len >= 4 so 2-letter codes like "in"/"or"/"al" never hijack prose,
    #    and guard against "Georgia" country matching "Atlanta, Georgia" when "United States" is also an option).
    has_us_country = any(ln in ("united states", "united states of america", "usa", "us") for _, _, ln in clean_opts)
    for o, _, ln in clean_opts:
        if len(ln) < 4:
            continue
        if ln == "georgia" and has_us_country and ("atlanta" in val_norm or "united states" in val_norm):
            continue
        if re.search(r"(?<![a-z0-9])" + re.escape(ln) + r"(?![a-z0-9])", val_norm):
            return o
    if len(val_norm) >= 4:
        for o, _, ln in clean_opts:
            if re.search(r"(?<![a-z0-9])" + re.escape(val_norm) + r"(?![a-z0-9])", ln):
                return o
    return None


def _identity_match(label, name, ident):
    """Match standard contact / link fields directly to identity."""
    lab = _clean_label(label).lower()
    nm = str(name or "").strip().lower()
    both = lab + " " + nm

    # Never hijack work-auth, visa sponsorship, sanctions, or prior-employment questions just because they contain "country".
    if re.search(r"authori[sz]|eligib|sponsor|visa|citizen|sanction|worked\s+for|previous|hear\s+about|why\s+|passport", lab, re.I):
        if re.search(r"passport\s+country", lab, re.I) and ident.get("country"):
            return ident["country"], "identity:country"
        return None, None

    if re.search(r"country\s+and\s+time\s*zone|time\s*zone", lab, re.I):
        loc = ident.get("location") or ident.get("country") or ""
        tz = ident.get("timezone_label") or ""
        if loc:
            country = ident.get("country") or ""
            base = ("%s, %s" % (loc, country)) if (country and country.lower() not in loc.lower()) else loc
            return ("%s (%s)" % (base, tz)) if tz else base, "identity:location_tz"

    # Combined "LinkedIn profile, personal website or blog" -> prefer main personal website
    if re.search(r"linkedin.*(website|blog|portfolio)|(website|blog|portfolio).*linkedin", lab, re.I):
        val = ident.get("website") or ident.get("portfolio") or ident.get("linkedin")
        if val:
            return val, "identity:website"

    checks = [
        (r"\blegal\s*(full\s*)?name\b|^legal_name$", "legal_name"),
        (r"\bpreferred\s*(first\s*)?name\b|^preferred_name$", "preferred_name"),
        (r"\bfirst\s*name\b|^first_name$|^firstname$", "first_name"),
        (r"\blast\s*name\b|\bsurname\b|\bfamily\s*name\b|^last_name$|^lastname$", "last_name"),
        (r"^(full\s*)?name$|^name$|^_systemfield_name$", "full_name"),
        (r"\bemail\b|^_systemfield_email$", "email"),
        (r"\bphone\b|\bmobile\b|\btelephone\b|^_systemfield_phone$", "phone"),
        (r"\blinkedin\b", "linkedin"),
        (r"\bgithub\b", "github"),
        (r"\bportfolio\b", "portfolio"),
        (r"\bwebsite\b|\bpersonal\s+url\b|\bblog\b|\bhomepage\b", "website"),
        (r"\bstreet\s*address\b|^address$", "address"),
        (r"\bcity\b", "city"),
        (r"\bstate\b|\bprovince\b", "state"),
        (r"\bzip\b|\bpostal\b", "zip"),
        (r"^\s*country(\s+of\s+residence)?\s*$|^country$", "country"),
        (r"\blocation\b|\bwhere\s+(are\s+you|do\s+you\s+intend\s+to)\s+(located|based|work)\b", "location"),
    ]
    for rx, key in checks:
        if re.search(rx, lab, re.I) or re.search(rx, nm, re.I):
            val = ident.get(key)
            if val:
                return val, "identity:" + key
    if "full name" in both and ident.get("full_name"):
        return ident["full_name"], "identity:full_name"
    return None, None


def _fact_or_library_match(label, facts, job_answers, answers_lib, custom_answers):
    """Look up a non-identity question across job.answers -> confirmed facts -> topic rules -> library -> custom_answers."""
    q_norm = _norm(label)
    if not q_norm:
        return None, None, False

    # 1. Job-specific answers already reviewed or AI-drafted on this role
    for a in job_answers or []:
        if not isinstance(a, dict) or not (a.get("a") or "").strip():
            continue
        aq = _norm(a.get("q"))
        if aq == q_norm or (len(q_norm) >= 12 and len(aq) >= 12 and (q_norm in aq or aq in q_norm)):
            src_tag = "ai_draft" if a.get("ai_drafted") else "job_answer"
            return str(a["a"]).strip(), src_tag, bool(a.get("needs_review"))
    # Flexible "Why <Company> / Why this role?" match against AI-drafted job answers
    if re.search(r"why\s+.*(work\s+(here|at|with|for)|interested\s+in|join|this\s+(company|role)|us\b)", label, re.I):
        for a in job_answers or []:
            if isinstance(a, dict) and (a.get("a") or "").strip() and re.search(r"why\s+.*(work|join|interested|company|us\b)", str(a.get("q") or ""), re.I):
                src_tag = "ai_draft" if a.get("ai_drafted") else "job_answer"
                return str(a["a"]).strip(), src_tag, bool(a.get("needs_review"))

    # 2. Exact confirmed-fact match first (before fuzzy overlap so specific questions win)
    for f in facts or []:
        fq = _norm(f.get("q"))
        fa = str(f.get("a") or "").strip()
        if fq and fa and fq == q_norm:
            return fa, "fact:" + str(f.get("q")), False

    # 3. Topic shortcuts against confirmed facts + clean answer library (run BEFORE broad substring matching
    #    so e.g. "full-time education" isn't hijacked by a generic "Education" fact!).
    topic_patterns = [
        (r"currently\s+in\s+full-?time\s+education|currently\s+enrolled|\bstudent\b", "full-time education"),
        (r"authori[sz]ed\s+to\s+work|eligib\w*\s+to\s+work|legally\s+eligib|work\s+authorization|right\s+to\s+work", "authorized to work"),
        (r"(visa|immigration|work)\s+sponsor|need\s+.*sponsorship|require\s+.*sponsorship|\bsponsorship\b", "sponsorship"),
        (r"over\s+(the\s+age\s+of\s+)?18|at\s+least\s+18", "over the age of 18"),
        (r"notice\s+period", "notice period"),
        (r"when\s+can\s+you\s+start|start\s+date|earliest\s+start|available\s+to\s+start", "when can you start"),
        (r"relocat", "willing to relocate"),
        (r"\btravel\b", "willing to travel"),
        (r"salary|compensation|pay\s+expect|desired\s+pay|desired\s+salary", "salary expectations"),
        (r"accommodat", "accommodations"),
        (r"years?\s+of\s+.*experience", "years of relevant experience"),
        (r"\beducation\b|\bdegree\b|\buniversity\b|\bschool\b", "education"),
        (r"how\s+did\s+you\s+hear|where\s+did\s+you\s+(hear|find)", "how did you hear"),
    ]
    clean_lib = [
        a for a in (answers_lib or [])
        if isinstance(a, dict)
        and (a.get("answer") or "").strip()
        and not a.get("needs_review")
        and "eeo" not in str(a.get("category") or "").lower()
    ]
    for rx, target in topic_patterns:
        if re.search(rx, label, re.I):
            for f in facts or []:
                if target in _norm(f.get("q")) and str(f.get("a") or "").strip():
                    return str(f["a"]).strip(), "fact:" + str(f.get("q")), False
            for a in clean_lib:
                if target in _norm(a.get("question")):
                    return str(a["answer"]).strip(), "answer_library:" + str(a.get("id") or a.get("question")), False
            if target == "how did you hear":
                return "LinkedIn", "default:source", False
            # Specific topic matched (like "full-time education") with no fact — do NOT let a broader fact hijack it.
            if target == "full-time education":
                return None, None, False

    # 4. Calibrated Jaccard similarity over confirmed facts
    best_fact, best_score = None, 0.0
    q_words = {w for w in q_norm.split() if len(w) > 2}
    for f in facts or []:
        fq = _norm(f.get("q"))
        fa = str(f.get("a") or "").strip()
        if not fq or not fa:
            continue
        if len(fq) >= 12 and (fq in q_norm or q_norm in fq):
            return fa, "fact:" + str(f.get("q")), False
        fw = {w for w in fq.split() if len(w) > 2}
        if fw and q_words:
            inter = len(q_words & fw)
            union = len(q_words | fw)
            jaccard = inter / float(max(union, 1))
            recall = inter / float(max(len(fw), 1))
            if inter >= 2 and jaccard >= 0.45 and recall >= 0.65 and jaccard > best_score:
                best_score = jaccard
                best_fact = (fa, "fact:" + str(f.get("q")))
    if best_fact:
        return best_fact[0], best_fact[1], False

    # 5. Direct match against clean answer library
    for a in clean_lib:
        aq = _norm(a.get("question"))
        if aq == q_norm or (len(aq) > 12 and (aq in q_norm or q_norm in aq)):
            return str(a["answer"]).strip(), "answer_library:" + str(a.get("id") or a.get("question")), False

    # 6. Job custom answers (open-ended questions)
    ca_list = custom_answers if isinstance(custom_answers, list) else (
        (custom_answers.get("items") or custom_answers.get("answers") or []) if isinstance(custom_answers, dict) else []
    )
    ca_by_id = {str(x.get("id") or ""): x for x in ca_list if isinstance(x, dict)}
    for item in ca_list:
        if not isinstance(item, dict) or not (item.get("a") or "").strip():
            continue
        iq = _norm(item.get("q"))
        if iq == q_norm or (len(q_norm) > 14 and iq and (iq in q_norm or q_norm in iq)):
            return str(item["a"]).strip(), "custom_answer:" + str(item.get("id") or "matched"), bool(item.get("needs_review"))

    if re.search(r"why\s+.*(work\s+(here|at|with|for)|interested\s+in|join|this\s+(company|role)|role\b)", label, re.I):
        pick = ca_by_id.get("why_role") if re.search(r"\brole\b", label, re.I) and ca_by_id.get("why_role") else (
            ca_by_id.get("why_here") or ca_by_id.get("why_company") or ca_by_id.get("why_role")
        )
        if pick and (pick.get("a") or "").strip():
            return str(pick["a"]).strip(), "custom_answer:" + str(pick.get("id")), bool(pick.get("needs_review"))
    if re.search(r"proud|project|built|shipped", label, re.I) and ca_by_id.get("proud_project"):
        pick = ca_by_id["proud_project"]
        return str(pick["a"]).strip(), "custom_answer:proud_project", bool(pick.get("needs_review"))
    if re.search(r"cover\s+letter|anything\s+else|additional\s+info", label, re.I):
        comp_fn = CA.extra_composer(label)
        if comp_fn:
            return None, None, False
    if re.search(r"experience|background|why\s+are\s+you\s+a\s+good\s+fit|tell\s+us\s+about", label, re.I) and ca_by_id.get("experience"):
        pick = ca_by_id["experience"]
        return str(pick["a"]).strip(), "custom_answer:experience", bool(pick.get("needs_review"))

    return None, None, False


def _client_path(cfg, filename, tailored=True):
    root = (cfg.client_resume_root if cfg else "") or ""
    if not root or not filename:
        return None
    if tailored:
        return "%s/tailored/%s" % (root.rstrip("/"), os.path.basename(filename))
    return "%s/%s" % (root.rstrip("/"), os.path.basename(filename))


def build_packet(job, profile=None, rules=None, facts=None, identity_setting=None, answers_lib=None, resume_bundle=None, cfg=None):
    """Assemble the complete, self-contained pre-flight Application Packet for one job."""
    ident = build_identity_map(job, profile, identity_setting, cfg=cfg)
    rules = list(rules or [])
    facts = list(facts or [])
    clean_lib = [
        a for a in (answers_lib or [])
        if isinstance(a, dict)
        and (a.get("answer") or "").strip()
        and not a.get("needs_review")
        and "eeo" not in str(a.get("category") or "").lower()
    ]

    # Resume selection: tailored PDF first, else configured default resume.
    tailored_pdf = (resume_bundle or {}).get("pdf_path")
    tailored_file = (resume_bundle or {}).get("pdf_file")
    tailored_md = (resume_bundle or {}).get("md_path")
    tailored_txt = (resume_bundle or {}).get("txt_path")
    has_tailored_pdf = bool(tailored_pdf and os.path.isfile(tailored_pdf))
    default_fn = job.get("resume_version") or (cfg.default_resume if cfg else "resume.pdf")
    resume_filename = tailored_file if has_tailored_pdf else default_fn
    resume_download_url = (
        ("/api/resumes/file/" + quote(tailored_file) + "?download=1")
        if has_tailored_pdf and tailored_file
        else "/api/resumes/default?download=1"
    )
    resume_info = {
        "tailored": has_tailored_pdf,
        "filename": resume_filename,
        "pdf_path": tailored_pdf if has_tailored_pdf else None,
        "client_path": _client_path(cfg, resume_filename, tailored=has_tailored_pdf),
        "download_url": resume_download_url,
        "md_path": tailored_md if (tailored_md and os.path.isfile(tailored_md)) else None,
        "txt_path": tailored_txt if (tailored_txt and os.path.isfile(tailored_txt)) else None,
        "coverage_pct": ((resume_bundle or {}).get("analysis") or {}).get("coverage_pct"),
        "archetype": ((resume_bundle or {}).get("analysis") or {}).get("archetype"),
        "guard_ok": ((resume_bundle or {}).get("guard") or {}).get("ok", True),
        "pdf_error": ((resume_bundle or {}).get("pdf_result") or {}).get("error") if not has_tailored_pdf else None,
    }

    cl_bundle = (resume_bundle or {}).get("cover_letter") or {}
    has_cl_pdf = bool(cl_bundle.get("pdf_path") and os.path.isfile(cl_bundle["pdf_path"]))
    cl_fn = cl_bundle.get("pdf_file") if has_cl_pdf else (job.get("cover_letter") or None)
    cover_info = {
        "generated": has_cl_pdf,
        "filename": cl_fn,
        "pdf_path": cl_bundle.get("pdf_path") if has_cl_pdf else None,
        "client_path": _client_path(cfg, cl_fn, tailored=True) if has_cl_pdf and cl_fn else None,
        "download_url": ("/api/resumes/file/" + quote(cl_bundle["pdf_file"]) + "?download=1") if (has_cl_pdf and cl_bundle.get("pdf_file")) else None,
        "text": cl_bundle.get("text") or CA.cover_letter(job),
        "rule_hits": cl_bundle.get("rule_hits") or [],
        "pdf_error": (cl_bundle.get("pdf_result") or {}).get("error") if not has_cl_pdf else None,
    }

    field_plan = []
    missing_facts = []
    missing_artifacts = []
    human_gates = [
        {"kind": "submit", "label": "Final Submit / Apply button", "reason": "Candidate reviews the filled form and clicks Submit."}
    ]
    rule_warnings = []

    if not has_tailored_pdf:
        missing_artifacts.append({"kind": "tailored_resume_pdf", "label": "Tailored CV PDF", "reason": resume_info["pdf_error"] or "Tailored CV PDF not generated yet"})
    if not has_cl_pdf:
        missing_artifacts.append({"kind": "cover_letter_pdf", "label": "Tailored Cover Letter PDF", "reason": cover_info["pdf_error"] or "Cover letter PDF not generated yet"})

    questions = job.get("questions") or []
    total_req = 0
    resolved_req = 0

    for q in questions:
        if not isinstance(q, dict):
            continue
        label = str(q.get("label") or q.get("q") or "").strip()
        name = str(q.get("name") or "").strip()
        ftype = str(q.get("type") or "text").strip().lower()
        required = bool(q.get("required"))
        options = q.get("options") if isinstance(q.get("options"), list) else []

        # Ignore hidden helper inputs (such as Greenhouse geolocation latitude/longitude coords).
        if ftype in ("input_hidden", "hidden") or name.lower() in ("latitude", "longitude"):
            continue

        if VOLUNTARY_EEO_RE.search(label) or VOLUNTARY_EEO_RE.search(name):
            field_plan.append({
                "label": label, "name": name, "type": ftype, "required": required,
                "action": "skip_voluntary", "value": "", "source": "policy:voluntary_demographic",
            })
            human_gates.append({"kind": "voluntary_eeo", "label": label, "reason": "Voluntary demographic question left blank."})
            continue

        opt_blob = " ".join(str(o.get("label") or "") for o in options)
        if CONSENT_RE.search(label) or CONSENT_RE.search(name) or CONSENT_RE.search(opt_blob):
            field_plan.append({
                "label": label, "name": name, "type": ftype, "required": required,
                "action": "human_consent", "value": "", "source": "policy:human_consent",
            })
            human_gates.append({"kind": "consent", "label": label, "reason": "Consent, compliance, or human attestation must be answered by the candidate."})
            continue

        if required:
            total_req += 1

        # Only treat as file upload when input type is file (not a text field like "Resume URL").
        is_file_input = (ftype == "input_file") or (ftype == "file") or (
            ftype not in ("input_text", "text", "url", "textarea") and bool(RESUME_UPLOAD_RE.search(label))
        )
        if is_file_input:
            if COVER_UPLOAD_RE.search(label):
                field_plan.append({
                    "label": label, "name": name, "type": ftype, "required": required,
                    "action": "upload" if cover_info["pdf_path"] else "skip_optional",
                    "value": cover_info["pdf_path"] or "",
                    "download_url": cover_info["download_url"],
                    "filename": cover_info["filename"],
                    "source": "cover_letter",
                })
                if required and cover_info["pdf_path"]:
                    resolved_req += 1
                continue
            field_plan.append({
                "label": label, "name": name, "type": ftype, "required": required,
                "action": "upload",
                "value": resume_info["pdf_path"] or resume_info["filename"],
                "download_url": resume_info["download_url"],
                "filename": resume_info["filename"],
                "source": "tailored_resume" if resume_info["tailored"] else "default_resume",
            })
            if required and (resume_info["pdf_path"] or resume_info["filename"]):
                resolved_req += 1
            continue

        # Cover letter textarea
        if ftype == "textarea" and COVER_UPLOAD_RE.search(label):
            txt = cover_info["text"]
            hits = PR.check(txt, rules)
            if hits:
                rule_warnings.append({"label": label, "hits": hits})
            field_plan.append({
                "label": label, "name": name, "type": ftype, "required": required,
                "action": "fill", "value": txt, "source": "cover_letter_text", "needs_review": bool(hits),
            })
            if required:
                resolved_req += 1
            continue

        # Standard identity fields
        val, src = _identity_match(label, name, ident)
        needs_rev = False
        if val is None:
            val, src, needs_rev = _fact_or_library_match(label, facts, job.get("answers"), clean_lib, job.get("custom_answers"))

        # Open-ended essay fallback via custom_answers.extra_composer
        if val is None and ftype == "textarea":
            fn = CA.extra_composer(label)
            if fn:
                val = fn(job)
                src = "custom_composer:" + fn.__name__
                needs_rev = True

        if val is None:
            field_plan.append({
                "label": label, "name": name, "type": ftype, "required": required,
                "action": "ask_human" if required else "skip_optional",
                "value": "", "source": "missing", "options": [o.get("label") for o in options[:20]],
            })
            if required:
                missing_facts.append({"label": label, "type": ftype, "options": [o.get("label") for o in options[:20]]})
            continue

        selected_opt = _match_option(val, options) if options else None
        if options and not selected_opt and src == "default:source":
            for cand in (job.get("source") or "", "LinkedIn", "Company Website", "Company Careers", "Job Board", "Other"):
                selected_opt = _match_option(cand, options)
                if selected_opt:
                    break
        if options and not selected_opt:
            field_plan.append({
                "label": label, "name": name, "type": ftype, "required": required,
                "action": "ask_human" if required else "skip_optional",
                "value": val, "source": src, "options": [o.get("label") for o in options[:20]],
                "note": "Confirmed answer did not match one of the dropdown options cleanly.",
            })
            if required:
                missing_facts.append({"label": label, "type": ftype, "suggested": val, "options": [o.get("label") for o in options[:20]]})
            continue

        final_val = selected_opt["label"] if selected_opt else val
        hits = PR.check(final_val, rules)
        if hits:
            needs_rev = True
            rule_warnings.append({"label": label, "hits": hits})

        entry = {
            "label": label, "name": name, "type": ftype, "required": required,
            "action": "select" if selected_opt else "fill",
            "value": final_val,
            "source": src,
            "needs_review": needs_rev,
        }
        if selected_opt:
            entry["option_value"] = selected_opt.get("value")
        field_plan.append(entry)
        if required:
            resolved_req += 1

    # Hand-fill status from job's latest form_probe & fill_report
    probe = job.get("form_probe") if isinstance(job.get("form_probe"), dict) else None
    last_fill = job.get("last_fill_report") if isinstance(job.get("last_fill_report"), dict) else None
    hand_fill_reasons = []
    if job.get("hand_fill_needed"):
        if job.get("hand_fill_reason"):
            hand_fill_reasons.append(str(job["hand_fill_reason"]))
    if probe and probe.get("hand_fill_reasons"):
        for r in probe["hand_fill_reasons"]:
            if r not in hand_fill_reasons:
                hand_fill_reasons.append(r)
    if last_fill and not last_fill.get("ok"):
        for f in (last_fill.get("failed") or [])[:5]:
            msg = "Failed field: %s (%s)" % (f.get("label") or "unknown", f.get("error") or "could not verify")
            if msg not in hand_fill_reasons:
                hand_fill_reasons.append(msg)
        for b in (last_fill.get("blockers") or [])[:3]:
            msg = "Blocker: %s" % (b.get("detail") or b.get("kind") or "manual gate")
            if msg not in hand_fill_reasons:
                hand_fill_reasons.append(msg)

    hand_fill_needed = bool(
        job.get("hand_fill_needed")
        or (probe and probe.get("fill_mode") == "hand_fill")
        or (last_fill and not last_fill.get("ok"))
    )

    # Readiness score (0-100)
    has_jd = bool((job.get("jd") or "").strip())
    has_q = bool(questions)
    ca_items = job.get("custom_answers")
    has_ca = bool(ca_items and (len(ca_items) if isinstance(ca_items, list) else len(ca_items.get("items") or [])))
    score = 0
    if job.get("apply_url") or job.get("posting_url"):
        score += 15
    if has_jd:
        score += 20
    if resume_info["tailored"]:
        score += 25
    elif resume_info["filename"]:
        score += 10
    if has_ca:
        score += 15
    if has_q:
        score += int(round(25.0 * (resolved_req / float(total_req)))) if total_req else 25
    else:
        score += 10

    fill_mode = "hand_fill" if hand_fill_needed else (
        "needs_answers" if (missing_facts or rule_warnings) else (
            "auto_ready" if (resume_info["tailored"] and (job.get("apply_url") or job.get("posting_url"))) else "needs_prep"
        )
    )

    return {
        "ref": job.get("ref"),
        "status": job.get("status"),
        "company_paused": bool(job.get("company_paused")),
        "company": job.get("company"),
        "role": job.get("role"),
        "ats": job.get("ats"),
        "apply_url": job.get("apply_url") or job.get("posting_url") or "",
        "posting_url": job.get("posting_url") or job.get("apply_url") or "",
        "onepassword_identity": ident["onepassword_identity"],
        "identity": ident,
        "resume": resume_info,
        "cover_letter": cover_info,
        "facts": facts,
        "rules": rules,
        "answers_lib": clean_lib,
        "job_answers": job.get("answers") or [],
        "custom_answers": ca_items if isinstance(ca_items, list) else ((ca_items or {}).get("items") or []),
        "field_plan": field_plan,
        "missing_facts": missing_facts,
        "missing_artifacts": missing_artifacts,
        "human_gates": human_gates,
        "rule_warnings": rule_warnings,
        "form_probe": probe,
        "last_fill_report": last_fill,
        "hand_fill_needed": hand_fill_needed,
        "hand_fill_reasons": hand_fill_reasons,
        "fill_mode": fill_mode,
        "readiness": {
            "score": min(100, score),
            "has_jd": has_jd,
            "has_questions": has_q,
            "has_tailored_resume": resume_info["tailored"],
            "has_cover_letter_pdf": cover_info["generated"],
            "has_custom_answers": has_ca,
            "resolved_required": resolved_req,
            "total_required": total_req,
            "missing_count": len(missing_facts),
            "rule_warnings": len(rule_warnings),
            "ready_for_autofill": bool((job.get("apply_url") or job.get("posting_url")) and not missing_facts and not rule_warnings and not hand_fill_needed),
        },
        "safety_policy": {
            "never_submit": True,
            "never_accept_consent": True,
            "never_fill_voluntary_eeo": True,
            "never_bypass_captcha": True,
        },
    }
