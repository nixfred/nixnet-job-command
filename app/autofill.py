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
from urllib.parse import quote, urlsplit

import custom_answers as CA
import onepassword as OP
import profile_rules as PR

LEARNED_MAP_KEY = "learned_label_map"
import user_md as UMD


# ATS platforms where legal name is preferred over preferred/nickname.
LEGAL_NAME_ATS = ("workday", "google", "microsoft", "github", "oracle", "taleo", "icims", "successfactors")

# Human-only gates: never auto-check or auto-accept (includes anti-bot "I am a human" attestations).
CONSENT_RE = re.compile(
    r"privacy|consent|certify|acknowledg|\bdeclar(e|ation|ing)\b|arbitration|background\s+check|"
    r"terms\s+(of|and)|data\s+processing|gdpr|ccpa|agree\s+to|at-will|ai\s+in\s+evaluating|"
    r"automated\s+decision|non-?compete|post-?employment|sanctions|export\s+control|"
    r"human\s+being|automated\s+program|criminal|felony|conviction|"
    r"i\s+(certify|agree|confirm|attest|understand|declare)|are\s+you\s+an?\s+ai|using\s+ai\s+to\s+complete",
    re.I,
)

# Voluntary demographic / EEO fields: always left blank by automation per AGENTS.md.
VOLUNTARY_EEO_RE = re.compile(
    r"\b(gender|sex|race|ethnic|hispanic|latino|latina|latinx|veteran|protected\s+veteran|"
    r"disability|disabled|pronouns?|sexual\s+orientation|lgbtq|transgender|eeo|eeoc|ofccp|"
    r"demographic|self-?identif|voluntary\s+self-?disclosure)\b",
    re.I,
)

# File upload inputs.
RESUME_UPLOAD_RE = re.compile(r"\b(r[eé]sum[eé]|cv|curriculum\s+vitae)\b", re.I)
COVER_UPLOAD_RE = re.compile(r"\bcover\s*letter\b", re.I)
SAFE_LEARNABLE_IDENTITY_KEYS = frozenset((
    "first_name", "middle_name", "last_name", "suffix", "full_name", "legal_name",
    "preferred_name", "email", "phone", "address", "city", "state", "zip", "country",
    "location", "job_title", "website", "portfolio", "linkedin", "github",
))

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


SOURCE_RE = re.compile(r"how\s+did\s+you\s+hear|where\s+did\s+you\s+(hear|find)", re.I)
YEARS_RE = re.compile(r"\byears?\b.*\bexperience\b|\bexperience\b.*\byears?\b", re.I)
GENERAL_YEARS_RE = re.compile(
    r"(?:(?:how many|number of) )?(?:total )?years of "
    r"(?:(?:total|overall|relevant|professional|work|industry) )?experience(?: do you have)?"
)


def _exact_only(label):
    """A total career duration or residence is not evidence for a specific skill or citizenship."""
    q = _norm(label)
    return bool((YEARS_RE.search(q) and not GENERAL_YEARS_RE.fullmatch(q))
                or re.search(r"\b(passport|citizenship|nationality)\b", q))


def job_source(job):
    """Only report a source identified in this role's tracking history."""
    source = str(job.get("source") or "").strip()
    boards = ("LinkedIn", "Indeed", "Wellfound", "Haystack", "Hacker News", "Welcome to the Jungle",
              "Company Website", "Company Careers", "Referral")
    matches = [b for b in boards if re.search(r"\b" + re.escape(b) + r"\b", source, re.I)]
    return matches[0] if len(matches) == 1 else ""


def application_url(job):
    for key in ("apply_url", "posting_url"):
        value = str(job.get(key) or "").strip()
        try:
            url = urlsplit(value)
            if url.scheme in ("https", "http") and url.hostname and not re.search(r"\s", url.netloc):
                return value
        except ValueError:
            continue
    return ""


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
    if cfg and cfg.display_name == "there" and not id_map.get("name"):
        display = legal = "" if legal == "there" else legal
        if pref_first == "there":
            pref_first = _split_name(display)[0]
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
    if _exact_only(lab) or SOURCE_RE.search(lab) or re.search(r"authori[sz]|eligib|sponsor|visa|citizen|sanction|worked\s+for|previous|hear\s+about|why\s+|passport", lab, re.I):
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


def _norm_options(options):
    """Normalize raw options (dict or plain string) into [{'label': ..., 'value': ...}]."""
    out = []
    for o in options or []:
        if isinstance(o, dict):
            lab = str(o.get("label") or o.get("text") or "").strip()
            val = o.get("value")
            if lab or val is not None:
                out.append({"label": lab or str(val), "value": val if val is not None else lab})
        elif isinstance(o, str) and o.strip():
            s = o.strip()
            out.append({"label": s, "value": s})
    return out


def can_learn_label(label, source):
    """Return True if a verified fill's label -> source mapping is safe to learn for reuse.

    Strictly forbids learning voluntary EEO, legal consent, secret-looking labels, AI drafts,
    non-allowlisted identity keys, or job-specific essays.
    """
    lab = _clean_label(label)
    src = str(source or "").strip()
    n = _norm(lab)
    if not lab or len(n) < 3 or len(n) > 140:
        return False
    if VOLUNTARY_EEO_RE.search(lab) or CONSENT_RE.search(lab) or OP.is_secret_label(lab):
        return False
    if src.startswith("identity:"):
        t_key = src.split(":", 1)[1].strip()
        return t_key in SAFE_LEARNABLE_IDENTITY_KEYS
    if src.startswith("fact:"):
        t_key = src.split(":", 1)[1].strip()
        if not t_key or VOLUNTARY_EEO_RE.search(t_key) or CONSENT_RE.search(t_key) or OP.is_secret_label(t_key):
            return False
        return True
    return False


def resolve_learned_mapping(label, learned_map, ident, facts):
    """Look up a previously learned verified label mapping (strictly re-checking safety guards)."""
    if not isinstance(learned_map, dict) or not learned_map:
        return None, None
    lab = _clean_label(label)
    if not lab or VOLUNTARY_EEO_RE.search(lab) or CONSENT_RE.search(lab) or OP.is_secret_label(lab):
        return None, None
    rec = learned_map.get(_norm(lab))
    if not isinstance(rec, dict):
        return None, None
    t_type = rec.get("target_type")
    t_key = str(rec.get("target_key") or "").strip()
    if not t_key or VOLUNTARY_EEO_RE.search(t_key) or CONSENT_RE.search(t_key) or OP.is_secret_label(t_key):
        return None, None
    if t_type == "identity":
        if t_key not in SAFE_LEARNABLE_IDENTITY_KEYS:
            return None, None
        val = (ident or {}).get(t_key)
        if isinstance(val, str) and val.strip():
            return val.strip(), "learned:identity:" + t_key
    elif t_type == "fact":
        want = _norm(t_key)
        for f in facts or []:
            if not isinstance(f, dict):
                continue
            fq = str(f.get("q") or "").strip()
            fa = str(f.get("a") or "").strip()
            if fa and (fq == t_key or (want and _norm(fq) == want)):
                return fa, "learned:fact:" + fq
    return None, None


def _match_job_answer_entry(label, job_answers):
    """Return the raw matching job_answer dict for `label` (exact match pass FIRST, then >=12-char substring)."""
    q_norm = _norm(label)
    if not q_norm:
        return None
    for a in job_answers or []:
        if not isinstance(a, dict) or not (a.get("a") or "").strip():
            continue
        if _norm(a.get("q")) == q_norm:
            return a
    if _exact_only(label) or SOURCE_RE.search(label):
        return None
    if len(q_norm) >= 12:
        for a in job_answers or []:
            if not isinstance(a, dict) or not (a.get("a") or "").strip():
                continue
            aq = _norm(a.get("q"))
            if len(aq) >= 12 and (q_norm in aq or aq in q_norm):
                return a
    if re.search(r"why\s+.*(work\s+(here|at|with|for)|interested\s+in|join|this\s+(company|role)|us\b)", label, re.I):
        for a in job_answers or []:
            if isinstance(a, dict) and (a.get("a") or "").strip() and re.search(r"why\s+.*(work|join|interested|company|us\b)", str(a.get("q") or ""), re.I):
                return a
    return None


def _fact_or_library_match_ex(label, facts, job_answers, answers_lib, custom_answers, learned_map=None, ident=None, source=""):
    """Look up a non-identity question across job.answers -> learned mappings -> confirmed facts -> topic rules -> library -> custom_answers.
    Returns (value, source, needs_review, match_kind).
    """
    q_norm = _norm(label)
    if not q_norm:
        return None, None, False, None

    # 1. Job-specific answers already reviewed or AI-drafted on this role
    hit_ja = _match_job_answer_entry(label, job_answers)
    if hit_ja:
        src_tag = "ai_draft" if hit_ja.get("ai_drafted") else "job_answer"
        mk = "ai_draft" if hit_ja.get("ai_drafted") else (
            "exact" if _norm(hit_ja.get("q")) == q_norm else "substring"
        )
        return str(hit_ja["a"]).strip(), src_tag, bool(hit_ja.get("needs_review")), mk

    if _exact_only(label) or SOURCE_RE.search(label):
        if SOURCE_RE.search(label) and source:
            return source, "job:source", False, "exact"
        for f in facts or []:
            if _norm(f.get("q")) == q_norm and str(f.get("a") or "").strip():
                return str(f["a"]).strip(), "fact:" + str(f["q"]), False, "exact"
        return None, None, False, None

    # 1B. Learned verified label mappings from past clean fills (never consent/EEO)
    if learned_map:
        lval, lsrc = resolve_learned_mapping(label, learned_map, ident, facts)
        if lval:
            return lval, lsrc, False, "learned"

    # 2. Exact confirmed-fact match first (before fuzzy overlap so specific questions win)
    for f in facts or []:
        fq = _norm(f.get("q"))
        fa = str(f.get("a") or "").strip()
        if fq and fa and fq == q_norm:
            return fa, "fact:" + str(f.get("q")), False, "exact"

    # 3. Topic shortcuts against confirmed facts + clean answer library (run BEFORE broad substring matching).
    # CRITICAL ORDER: handle "without sponsorship" -> work-auth, then check sponsorship BEFORE work-auth
    # so "Do you require work authorization sponsorship?" maps to sponsorship ("No"), NEVER authorized ("Yes")!
    topic_patterns = [
        (r"currently\s+in\s+full-?time\s+education|currently\s+enrolled|\bstudent\b", "full-time education"),
        (r"without\s+(?:the\s+need\s+for\s+)?(?:visa\s+|work\s+|immigration\s+)?sponsorship", "authorized to work"),
        (r"(visa|immigration|work)\s+(?:authorization\s+)?sponsor|need\s+.*sponsorship|require\s+.*sponsorship|\bsponsorship\b", "sponsorship"),
        (r"authori[sz]ed\s+to\s+work|eligib\w*\s+to\s+work|legally\s+eligib|work\s+authorization|right\s+to\s+work", "authorized to work"),
        (r"over\s+(the\s+age\s+of\s+)?18|at\s+least\s+18", "over the age of 18"),
        (r"notice\s+period", "notice period"),
        (r"when\s+can\s+you\s+start|start\s+date|earliest\s+start|available\s+to\s+start", "when can you start"),
        (r"relocat", "willing to relocate"),
        (r"\btravel\b", "willing to travel"),
        (r"salary|compensation|pay\s+expect|desired\s+pay|desired\s+salary", "salary expectations"),
        (r"accommodat", "accommodations"),
        (r"\byears?\s+of\s+(?:total\s+|overall\s+|relevant\s+|professional\s+|work\s+|industry\s+)?experience\b", "years of relevant experience"),
        (r"\beducation\b|\bdegree\b|\buniversity\b|\bschool\b", "education"),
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
                    return str(f["a"]).strip(), "fact:" + str(f.get("q")), False, "topic"
            for a in clean_lib:
                if target in _norm(a.get("question")):
                    return str(a["answer"]).strip(), "answer_library:" + str(a.get("id") or a.get("question")), False, "topic"
            # Specific topic matched (like "full-time education") with no fact — do NOT let a broader fact hijack it.
            if target == "full-time education":
                return None, None, False, None

    # 4. Calibrated Jaccard similarity over confirmed facts
    best_fact, best_score = None, 0.0
    q_words = {w for w in q_norm.split() if len(w) > 2}
    for f in facts or []:
        fq = _norm(f.get("q"))
        fa = str(f.get("a") or "").strip()
        if not fq or not fa:
            continue
        if len(fq) >= 12 and len(q_norm) >= 12 and (fq in q_norm or q_norm in fq):
            return fa, "fact:" + str(f.get("q")), False, "substring"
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
        return best_fact[0], best_fact[1], False, "fuzzy"

    # 5. Direct match against clean answer library (exact pass first, then >=12-char substring)
    for a in clean_lib:
        if _norm(a.get("question")) == q_norm:
            return str(a["answer"]).strip(), "answer_library:" + str(a.get("id") or a.get("question")), False, "exact"
    if len(q_norm) >= 12:
        for a in clean_lib:
            aq = _norm(a.get("question"))
            if len(aq) >= 12 and (aq in q_norm or q_norm in aq):
                return str(a["answer"]).strip(), "answer_library:" + str(a.get("id") or a.get("question")), False, "substring"

    # 6. Job custom answers (open-ended questions; exact pass first, then >=12-char substring)
    ca_list = custom_answers if isinstance(custom_answers, list) else (
        (custom_answers.get("items") or custom_answers.get("answers") or []) if isinstance(custom_answers, dict) else []
    )
    ca_by_id = {str(x.get("id") or ""): x for x in ca_list if isinstance(x, dict)}
    for item in ca_list:
        if isinstance(item, dict) and (item.get("a") or "").strip() and _norm(item.get("q")) == q_norm:
            return str(item["a"]).strip(), "custom_answer:" + str(item.get("id") or "matched"), bool(item.get("needs_review")), "exact"
    if len(q_norm) >= 14:
        for item in ca_list:
            if not isinstance(item, dict) or not (item.get("a") or "").strip():
                continue
            iq = _norm(item.get("q"))
            if len(iq) >= 12 and (iq in q_norm or q_norm in iq):
                return str(item["a"]).strip(), "custom_answer:" + str(item.get("id") or "matched"), bool(item.get("needs_review")), "substring"

    if re.search(r"why\s+.*(work\s+(here|at|with|for)|interested\s+in|join|this\s+(company|role)|role\b)", label, re.I):
        pick = ca_by_id.get("why_role") if re.search(r"\brole\b", label, re.I) and ca_by_id.get("why_role") else (
            ca_by_id.get("why_here") or ca_by_id.get("why_company") or ca_by_id.get("why_role")
        )
        if pick and (pick.get("a") or "").strip():
            return str(pick["a"]).strip(), "custom_answer:" + str(pick.get("id")), bool(pick.get("needs_review")), "topic"
    if re.search(r"proud|project|built|shipped", label, re.I) and ca_by_id.get("proud_project"):
        pick = ca_by_id["proud_project"]
        return str(pick["a"]).strip(), "custom_answer:proud_project", bool(pick.get("needs_review")), "topic"
    if re.search(r"cover\s+letter|anything\s+else|additional\s+info", label, re.I):
        comp_fn = CA.extra_composer(label)
        if comp_fn:
            return None, None, False, None
    if re.search(r"experience|background|why\s+are\s+you\s+a\s+good\s+fit|tell\s+us\s+about", label, re.I) and ca_by_id.get("experience"):
        pick = ca_by_id["experience"]
        return str(pick["a"]).strip(), "custom_answer:experience", bool(pick.get("needs_review")), "topic"

    return None, None, False, None


def _fact_or_library_match(label, facts, job_answers, answers_lib, custom_answers, learned_map=None, ident=None):
    val, src, rev, _mk = _fact_or_library_match_ex(
        label, facts, job_answers, answers_lib, custom_answers,
        learned_map=learned_map, ident=ident,
    )
    return val, src, rev


def _client_path(cfg, filename, tailored=True):
    root = (cfg.client_resume_root if cfg else "") or ""
    if not root or not filename:
        return None
    if tailored:
        return "%s/tailored/%s" % (root.rstrip("/"), os.path.basename(filename))
    return "%s/%s" % (root.rstrip("/"), os.path.basename(filename))


def build_packet(job, profile=None, rules=None, facts=None, identity_setting=None, answers_lib=None, resume_bundle=None, cfg=None, learned_map=None, summary=False):
    """Assemble the complete, self-contained pre-flight Application Packet for one job."""
    questions = job.get("questions") or []
    ident = build_identity_map(job, profile, identity_setting, cfg=cfg) if questions or not summary else {}
    source = job_source(job)
    target_url = application_url(job)
    rules = list(rules or [])
    facts = list(facts or [])
    learned_map = learned_map if isinstance(learned_map, dict) else {}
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
    # The list endpoint already checked filenames against its single directory snapshot.
    has_tailored_pdf = bool(tailored_file and (summary or (tailored_pdf and os.path.isfile(tailored_pdf))))
    default_fn = cfg.default_resume if cfg else "resume.pdf"
    resume_filename = tailored_file if has_tailored_pdf else default_fn
    resume_download_url = (
        ("/api/resumes/file/" + quote(tailored_file) + "?download=1")
        if has_tailored_pdf and tailored_file
        else "/api/resumes/default?download=1"
    )
    resume_info = {
        "tailored": has_tailored_pdf,
        "filename": resume_filename,
        "pdf_path": (tailored_pdf or tailored_file) if has_tailored_pdf else None,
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
    has_cl_pdf = bool(cl_bundle.get("pdf_file") and (summary or (cl_bundle.get("pdf_path") and os.path.isfile(cl_bundle["pdf_path"]))))
    cl_fn = cl_bundle.get("pdf_file") if has_cl_pdf else None
    cover_info = {
        "generated": has_cl_pdf,
        "filename": cl_fn,
        "pdf_path": (cl_bundle.get("pdf_path") or cl_fn) if has_cl_pdf else None,
        "client_path": _client_path(cfg, cl_fn, tailored=True) if has_cl_pdf and cl_fn else None,
        "download_url": ("/api/resumes/file/" + quote(cl_bundle["pdf_file"]) + "?download=1") if (has_cl_pdf and cl_bundle.get("pdf_file")) else None,
        "text": cl_bundle.get("text") or ("" if summary else CA.cover_letter(job)),
        "rule_hits": cl_bundle.get("rule_hits") or [],
        "pdf_error": (cl_bundle.get("pdf_result") or {}).get("error") if not has_cl_pdf else None,
    }

    field_plan = []
    missing_facts = []
    missing_artifacts = []
    pending_ai_reviews = []
    human_gates = [
        {"kind": "submit", "label": "Final Submit / Apply button", "reason": "Candidate reviews the filled form and clicks Submit."}
    ]
    rule_warnings = []

    if not has_tailored_pdf:
        missing_artifacts.append({"kind": "tailored_resume_pdf", "label": "Tailored CV PDF", "reason": resume_info["pdf_error"] or "Tailored CV PDF not generated yet"})
    if not has_cl_pdf:
        missing_artifacts.append({"kind": "cover_letter_pdf", "label": "Tailored Cover Letter PDF", "reason": cover_info["pdf_error"] or "Cover letter PDF not generated yet"})

    required_cover_missing = False
    total_req = 0
    resolved_req = 0

    for q in questions:
        if not isinstance(q, dict):
            continue
        label = str(q.get("label") or q.get("q") or "").strip()
        name = str(q.get("name") or "").strip()
        ftype = str(q.get("type") or "text").strip().lower()
        required = bool(q.get("required"))
        options = _norm_options(q.get("options") if isinstance(q.get("options"), list) else [])

        # Ignore hidden helper inputs (such as Greenhouse geolocation latitude/longitude coords).
        if ftype in ("input_hidden", "hidden") or name.lower() in ("latitude", "longitude"):
            continue

        opt_blob = " ".join(str(o.get("label") or "") for o in options)
        if VOLUNTARY_EEO_RE.search(label) or VOLUNTARY_EEO_RE.search(name) or VOLUNTARY_EEO_RE.search(opt_blob):
            field_plan.append({
                "label": label, "name": name, "type": ftype, "required": required,
                "action": "skip_voluntary", "value": "", "source": "policy:voluntary_demographic",
            })
            human_gates.append({"kind": "voluntary_eeo", "label": label, "reason": "Voluntary demographic question left blank."})
            continue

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
            upload_key = (label + " " + name).replace("_", " ")
            if COVER_UPLOAD_RE.search(upload_key):
                if required and not has_cl_pdf:
                    required_cover_missing = True
                field_plan.append({
                    "label": label, "name": name, "type": ftype, "required": required,
                    "action": "upload" if has_cl_pdf else ("ask_human" if required else "skip_optional"),
                    "value": cover_info["pdf_path"] or "",
                    "download_url": cover_info["download_url"],
                    "filename": cover_info["filename"],
                    "source": "cover_letter",
                })
                if required and cover_info["pdf_path"]:
                    resolved_req += 1
                continue
            if not RESUME_UPLOAD_RE.search(upload_key):
                field_plan.append({
                    "label": label, "name": name, "type": ftype, "required": required,
                    "action": "ask_human" if required else "skip_optional",
                    "value": "",
                    "source": "other_document_upload",
                })
                if required:
                    missing_facts.append({"label": label or name or "Document", "type": ftype, "reason": "Additional document upload required", "document": True})
                continue
            field_plan.append({
                "label": label, "name": name, "type": ftype, "required": required,
                "action": "upload",
                "value": resume_info["pdf_path"] or resume_info["filename"],
                "download_url": resume_info["download_url"],
                "filename": resume_info["filename"],
                "source": "tailored_resume" if resume_info["tailored"] else "default_resume",
            })
            if required and has_tailored_pdf:
                resolved_req += 1
            continue

        # Cover letter textarea
        if ftype == "textarea" and COVER_UPLOAD_RE.search(label):
            txt = cover_info["text"] or CA.cover_letter(job)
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

        # Standard identity fields -> job answers (with accept-then-fill gate on flagged AI drafts!) -> learned -> facts -> library
        val, src = _identity_match(label, name, ident)
        match_kind = "identity" if val is not None else None
        needs_rev = False
        unapproved_ai = None
        if val is None:
            ja_hit = _match_job_answer_entry(label, job.get("answers"))
            if ja_hit and ja_hit.get("ai_drafted") and ja_hit.get("needs_review") and not ja_hit.get("approved"):
                unapproved_ai = ja_hit
            else:
                val, src, needs_rev, match_kind = _fact_or_library_match_ex(
                    label, facts, job.get("answers"), clean_lib, job.get("custom_answers"),
                    learned_map=learned_map, ident=ident, source=source,
                )

        if unapproved_ai is not None:
            g_issues = list(unapproved_ai.get("grounding_issues") or [])
            if unapproved_ai.get("review_note") and not g_issues:
                g_issues = [str(unapproved_ai["review_note"])]
            field_plan.append({
                "label": label, "name": name, "type": ftype, "required": required,
                "action": "review_ai_draft",
                "value": "",
                "draft_value": str(unapproved_ai.get("a") or "").strip(),
                "source": "ai_draft",
                "match_kind": "ai_draft",
                "needs_review": True,
                "grounding_issues": g_issues,
                "note": "Flagged AI draft requires cockpit approval before autofill.",
            })
            pending_ai_reviews.append({
                "label": label,
                "q": unapproved_ai.get("q") or label,
                "issues": g_issues,
            })
            continue

        # Open-ended essay fallback via custom_answers.extra_composer
        if val is None and ftype == "textarea" and not _exact_only(label) and not SOURCE_RE.search(label):
            fn = CA.extra_composer(label)
            if fn:
                val = fn(job)
                src = "custom_composer:" + fn.__name__
                match_kind = "composer"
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
            "match_kind": match_kind or "exact",
            "needs_review": needs_rev,
        }
        if selected_opt:
            entry["option_value"] = selected_opt.get("value")
        field_plan.append(entry)
        if required:
            resolved_req += 1

    # Hand-fill status from job's latest form_probe & fill_report (passing fill or explicit clear overrides older probe/report!)
    probe = job.get("form_probe") if isinstance(job.get("form_probe"), dict) else None
    last_fill = job.get("last_fill_report") if isinstance(job.get("last_fill_report"), dict) else None
    cleared_at = str(job.get("hand_fill_cleared_at") or "")
    probe_at = str((probe or {}).get("probed_at") or "")
    fill_at = str((last_fill or {}).get("at") or "")
    probe_hf_active = bool(
        probe
        and probe.get("fill_mode") == "hand_fill"
        and not (cleared_at and cleared_at >= probe_at)
        and not (last_fill and last_fill.get("ok") and fill_at >= probe_at)
    )
    fill_hf_active = bool(
        last_fill
        and not last_fill.get("ok")
        and not (cleared_at and cleared_at >= fill_at)
    )

    hand_fill_reasons = []
    if job.get("hand_fill_needed"):
        if job.get("hand_fill_reason"):
            hand_fill_reasons.append(str(job["hand_fill_reason"]))
    if probe_hf_active and probe.get("hand_fill_reasons"):
        for r in probe["hand_fill_reasons"]:
            if r not in hand_fill_reasons:
                hand_fill_reasons.append(r)
    if fill_hf_active:
        for f in (last_fill.get("failed") or [])[:5]:
            msg = "Failed field: %s (%s)" % (f.get("label") or "unknown", f.get("error") or "could not verify") if isinstance(f, dict) else str(f)
            if msg not in hand_fill_reasons:
                hand_fill_reasons.append(msg)
        for b in (last_fill.get("blockers") or [])[:3]:
            msg = "Blocker: %s" % (b.get("detail") or b.get("kind") or "manual gate") if isinstance(b, dict) else str(b)
            if msg not in hand_fill_reasons:
                hand_fill_reasons.append(msg)

    hand_fill_needed = bool(job.get("hand_fill_needed") or probe_hf_active or fill_hf_active)

    # Also surface any unapproved flagged AI drafts stored on the job BEFORE computing fill_mode!
    seen_pending = {_norm(p.get("q") or p.get("label")) for p in pending_ai_reviews}
    for a in job.get("answers") or []:
        if isinstance(a, dict) and a.get("ai_drafted") and a.get("needs_review") and not a.get("approved"):
            qn = _norm(a.get("q"))
            if qn and qn not in seen_pending:
                seen_pending.add(qn)
                g_issues = list(a.get("grounding_issues") or [])
                if a.get("review_note") and not g_issues:
                    g_issues = [str(a["review_note"])]
                pending_ai_reviews.append({"label": a.get("q"), "q": a.get("q"), "issues": g_issues})

    # Readiness score (0-100)
    has_jd = bool((job.get("jd") or "").strip())
    has_q = bool(questions)
    ca_items = job.get("custom_answers")
    has_ca = bool(ca_items and (len(ca_items) if isinstance(ca_items, list) else len(ca_items.get("items") or [])))
    score = 0
    if target_url:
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

    is_closed = bool(
        job.get("status") == "Closed"
        or (probe and probe.get("live") is False)
        or any(isinstance(b, dict) and b.get("kind") == "closed" for b in ((last_fill or {}).get("blockers") or []))
    )
    # A manual clear resolves a previous sign-in or challenge, never a closed listing.
    # Keep the timestamps so the next probe or fill can report a new blocker.
    probe_current = bool(probe and not (cleared_at and cleared_at >= probe_at)
                         and not (last_fill and last_fill.get("ok") and fill_at >= probe_at))
    fill_blockers = {b.get("kind") for b in ((last_fill or {}).get("blockers") or [])
                     if isinstance(b, dict) and not (cleared_at and cleared_at >= fill_at)}
    has_captcha = bool((probe_current and probe.get("has_bot_gate")) or "captcha" in fill_blockers)
    needs_login = bool((probe_current and probe.get("needs_login")) or "login" in fill_blockers)
    inactive = job.get("status") not in (None, "", "To apply") or job.get("company_paused")
    document_issues = []
    example_profile = os.path.basename(getattr(cfg, "profile_path", "") or "") == "profile.example.json"
    if example_profile:
        document_issues.append("Set up your own profile before autofilling.")
    if not resume_info["guard_ok"]:
        document_issues.append("Review the flagged claims in the tailored resume.")
    if cover_info["rule_hits"]:
        document_issues.append("Review the cover letter against your profile rules.")
    if (resume_bundle or {}).get("is_example"):
        document_issues.append("Add your own master resume before autofilling.")
    if (resume_bundle or {}).get("stale"):
        if resume_bundle.get("edited"):
            document_issues.append("The role changed. Review and save your edited resume before filling.")
        else:
            document_issues.append("The role has changed since the resume was built. Prepare it again.")

    # A score measures coverage. Only this decision authorizes an automatic handoff.
    stop_reasons = []
    if is_closed:
        stop_reasons.append("This posting is closed.")
    elif inactive:
        stop_reasons.append("Company paused." if job.get("company_paused") else "This role is no longer in the apply queue.")
    if has_captcha:
        stop_reasons.append("Complete the bot check in your browser.")
    if needs_login:
        stop_reasons.append("Sign in to the job portal.")
    if hand_fill_needed:
        stop_reasons.extend(hand_fill_reasons or ["The last form check needs manual attention."])
    if not target_url:
        stop_reasons.append("Add a valid application link.")
    if not has_jd:
        stop_reasons.append("Add the job description to tailor this application.")
    if not has_tailored_pdf:
        stop_reasons.append("Build the tailored resume PDF.")
    if required_cover_missing:
        stop_reasons.append("Build the required cover letter PDF.")
    stop_reasons.extend(document_issues)
    if missing_facts:
        stop_reasons.append("Complete the missing required fields.")
    if pending_ai_reviews:
        stop_reasons.append("Review the flagged draft answers.")
    if rule_warnings:
        stop_reasons.append("Resolve the profile rule warnings.")
    if is_closed:
        fill_mode = "closed"
    elif inactive:
        fill_mode = "inactive"
    elif hand_fill_needed or has_captcha or needs_login:
        fill_mode = "hand_fill"
    elif missing_facts or pending_ai_reviews or rule_warnings:
        fill_mode = "needs_answers"
    elif stop_reasons:
        fill_mode = "needs_prep"
    else:
        fill_mode = "auto_ready"

    # Blocker triage tags (non-exclusive so Ready roles with a privacy checkbox also appear in Consent)
    blocker_tags = []
    if is_closed:
        blocker_tags.append("closed")
    if has_captcha:
        blocker_tags.append("captcha")
    if needs_login:
        blocker_tags.append("login_1password")
    if missing_facts or pending_ai_reviews or rule_warnings:
        blocker_tags.append("missing_fact")
    has_consent_gate = any(g.get("kind") == "consent" for g in human_gates) or any(
        isinstance(g, dict) and g.get("kind") == "consent" for g in ((last_fill or {}).get("human_gates") or [])
    )
    if has_consent_gate:
        blocker_tags.append("consent_waiting")
    if hand_fill_needed:
        blocker_tags.append("hand_fill")
    if not stop_reasons:
        blocker_tags.append("ready")
    # A batch can build missing documents while other fields await review.
    # Do not keep rebuilding a completed packet, an edited CV or a known manual stop.
    can_prepare = bool(
        target_url and not (example_profile or inactive or is_closed or hand_fill_needed or needs_login or has_captcha)
        and not (resume_bundle or {}).get("edited")
        and not (resume_bundle or {}).get("is_example")
        and (not has_tailored_pdf or required_cover_missing or (resume_bundle or {}).get("stale"))
    )

    return {
        "ref": job.get("ref"),
        "status": job.get("status"),
        "company_paused": bool(job.get("company_paused")),
        "company": job.get("company"),
        "role": job.get("role"),
        "ats": job.get("ats"),
        "apply_url": target_url,
        "posting_url": job.get("posting_url") or job.get("apply_url") or "",
        "job_source": source,
        "onepassword_identity": ident.get("onepassword_identity"),
        "identity": ident,
        "resume": resume_info,
        "cover_letter": cover_info,
        "facts": facts,
        "rules": rules,
        "learned_map": learned_map,
        "answers_lib": clean_lib,
        "job_answers": job.get("answers") or [],
        "custom_answers": ca_items if isinstance(ca_items, list) else ((ca_items or {}).get("items") or []),
        "field_plan": field_plan,
        "missing_facts": missing_facts,
        "missing_artifacts": missing_artifacts,
        "pending_ai_reviews": pending_ai_reviews,
        "human_gates": human_gates,
        "rule_warnings": rule_warnings,
        "form_probe": probe,
        "last_fill_report": last_fill,
        "hand_fill_needed": hand_fill_needed,
        "hand_fill_reasons": hand_fill_reasons,
        "blocker_tags": blocker_tags,
        "stop_reasons": stop_reasons,
        "can_prepare": can_prepare,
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
            "pending_ai_reviews": len(pending_ai_reviews),
            "rule_warnings": len(rule_warnings),
            "ready_for_autofill": not stop_reasons,
        },
        "safety_policy": {
            "never_submit": True,
            "never_accept_consent": True,
            "never_fill_voluntary_eeo": True,
            "never_bypass_captcha": True,
        },
    }
