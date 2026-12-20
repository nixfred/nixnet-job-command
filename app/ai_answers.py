"""Grounded AI pre-scanner & open-ended application answer drafter (pure stdlib).

Calls any OpenAI-compatible local or cloud LLM configured under `[llm]` in config.toml
(e.g. a local Ollama / vLLM server on the tailnet) to pre-draft concise, experience-grounded
answers for open-ended application questions ("Why do you want to work at <Company>?",
client discovery questions, technical project walkthroughs, etc.) strictly from the
candidate's verified `master.md`, `profile.json`, and confirmed facts.

Safety boundaries:
- NEVER drafts legal consents, privacy notices, voluntary EEO/demographics, identity fields,
  file uploads, or hard legal/numeric facts (work authorization, sponsorship, salary, clearance).
- NEVER invents employers, dates, titles, degrees, metrics, or URLs.
- Runs every generated answer through `profile_rules.check_text()` and flags `needs_review`
  loudly if any standing `never_say` rule is triggered.
"""
import datetime
import json
import re
import urllib.error
import urllib.request
from urllib.parse import urlparse

import custom_answers as CA
from autofill import YEARS_RE
import profile_rules as PR


VOLUNTARY_EEO_RE = re.compile(
    r"gender|pronoun|race|ethnic|hispanic|latino|veteran|military\s+status|disability|disabled|"
    r"sexual\s+orientation|lgbtq|transgender|demographic|equal\s+employment|eeo|self-?identif",
    re.I,
)
CONSENT_RE = re.compile(
    r"privacy\s*(policy|notice)|terms\s+of|data\s+processing|gdpr|ccpa|consent|acknowledge|"
    r"i\s+(certify|agree|confirm|attest|understand|declare)|background\s+check|arbitration|"
    r"criminal|felony|conviction|sanction|export\s+control|restricted\s+countr|"
    r"human\s+being|automated\s+program|using\s+ai\s+to\s+complete|are\s+you\s+an?\s+ai",
    re.I,
)
IDENTITY_OR_FACT_RE = re.compile(
    r"^(first|last|middle|full|legal|preferred)\s*(first\s*)?name\b|"
    r"\blegal\s+name\b|\bpreferred\s*(first\s*)?name\b|\bsurname\b|\bfamily\s+name\b|"
    r"\bemail\b|\bphone\b|\bmobile\b|\btelephone\b|"
    r"\bstreet\s*address\b|^address\b|\bcity\b|\bstate\b|\bprovince\b|\bzip\b|\bpostal\b|"
    r"^\s*country(\s+of\s+residence)?\s*$|\bpassport\s+country\b|\blocation\b|\blatitude\b|\blongitude\b|"
    r"\blinkedin(\s+(profile|url))?\b|\bgithub(\s+(profile|url))?\b|\bportfolio(\s+url)?\b|"
    r"\bpersonal\s+website\b|\bwebsite(\s+url)?\b|\bhomepage\b|\bx\s*/\s*twitter\b|\btwitter\b|"
    r"authori[sz]ed\s+to\s+work|eligib\w*\s+to\s+work|work\s+authorization|right\s+to\s+work|"
    r"(visa|immigration|work)\s+sponsor|need\s+sponsorship|require\s+sponsorship|\bsponsorship\b|"
    r"over\s+(the\s+age\s+of\s+)?18|at\s+least\s+18|"
    r"salary|compensation|pay\s+expect|desired\s+(pay|salary|comp)|"
    r"notice\s+period|when\s+can\s+you\s+start|start\s+date|earliest\s+start|available\s+to\s+start|"
    r"willing\s+to\s+relocat|relocat|\btravel\b|security\s+clearance|active\s+clearance|"
    r"how\s+did\s+you\s+hear|where\s+did\s+you\s+(hear|find)|referr(er|al)\s+name|who\s+referred|"
    r"currently\s+(in\s+full-?time\s+education|enrolled)|\bstudent\b|"
    r"(previously|ever)\s+(worked|employed)|former\s+employee|non-?compete|accommodat|"
    r"what\s+type\s+of\s+visa|visa\s+status|current\s+company|current\s+employer",
    re.I,
)
OPEN_ENDED_HINT_RE = re.compile(
    r"\bwhy\b|explain|describe|tell\s+us|walk\s+through|share\s+a|what\s+was|how\s+did\s+you|"
    r"what\s+(excites|interests|draws|motivates)|project|challenge|tech\s+stack|interacted|"
    r"clients?|customers?|propose\s+solutions?|experience\s+with|built|shipped|proud|"
    r"additional\s+info|anything\s+else|cover\s+letter|motivation|technical\s+talk|recording|"
    r"demo|prototype|example\s+of|approach\s+to|background|good\s+fit|what\s+makes\s+you",
    re.I,
)


def _clean_label(s):
    return re.sub(r"[\s*:\u200b]+$", "", str(s or "").strip())


def _norm(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def is_draftable_question(label, ftype="", options=None):
    """Return True if a form question is a safe, open-ended experience/motivation question suited for AI drafting."""
    lab = _clean_label(label)
    if not lab or len(lab) < 6 or YEARS_RE.search(lab):
        return False
    ft = str(ftype or "").strip().lower()
    if ft in ("input_file", "file", "input_hidden", "hidden", "checkbox", "radio", "boolean", "multi_value_single_select", "multi_value_multi_select", "select"):
        return False
    if options and ft not in ("textarea", "longtext"):
        return False
    if VOLUNTARY_EEO_RE.search(lab) or CONSENT_RE.search(lab):
        return False
    if IDENTITY_OR_FACT_RE.search(lab):
        # Allow textarea override ONLY when a technical prompt mentions a portfolio/website/github link,
        # NEVER bypass for sponsorship, work-auth, salary, clearance, non-compete, or accommodations!
        has_hard_fact = re.search(
            r"authori[sz]ed\s+to\s+work|eligib\w*\s+to\s+work|work\s+authorization|right\s+to\s+work|"
            r"sponsor|visa|salary|compensation|pay\s+expect|notice\s+period|start\s+date|relocat|"
            r"clearance|non-?compete|accommodat|over\s+(the\s+age\s+of\s+)?18|criminal|felony",
            lab,
            re.I,
        )
        has_link_prompt = re.search(r"link|website|portfolio|github|talk|recording|demo", lab, re.I)
        if has_hard_fact or not (
            ft in ("textarea", "longtext")
            and has_link_prompt
            and re.search(r"walk\s+through|use\s+case|challenge|tech\s+stack|explain|describe", lab, re.I)
        ):
            return False
    if ft in ("textarea", "longtext"):
        return True
    return bool(OPEN_ENDED_HINT_RE.search(lab))


def _strip_think(text):
    t = re.sub(r"<think>[\s\S]*?</think>", "", str(text or ""), flags=re.I)
    return t.strip()


def _extract_json_object(raw):
    """Parse a JSON object from raw LLM output, tolerating markdown code fences."""
    t = _strip_think(raw)
    if not t:
        return None
    # Strip ```json ... ``` wrapper if present
    m = re.search(r"```(?:json)?\s*(\{[\s\S]*\})\s*```", t, re.I)
    if m:
        t = m.group(1).strip()
    else:
        i = t.find("{")
        j = t.rfind("}")
        if i >= 0 and j > i:
            t = t[i : j + 1]
    try:
        obj = json.loads(t)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _polish_answer(text, website_url=""):
    s = _strip_think(text)
    # Remove accidental surrounding quotes
    if len(s) >= 2 and s[0] == s[-1] and s[0] in ('"', "'"):
        s = s[1:-1].strip()
    # Replace en-dashes with "-" (preserving numeric ranges like 2021-2024) and em-dashes with ", "
    s = s.replace("\u2013", "-")
    s = re.sub(r"\s*\u2014\s*", ", ", s)
    s = re.sub(r",\s*,+", ",", s)
    # Normalize any stale standalone /ai/ suffix on main personal website without mangling /ai-infra or /ai/projects
    if website_url:
        base = website_url.rstrip("/")
        s = re.sub(re.escape(base) + r"/ai/?(?=$|[\s.,;:!?)\"'])", base, s, flags=re.I)
    # Collapse excessive whitespace while preserving deliberate paragraph breaks
    paras = [re.sub(r"[ \t]+", " ", p).strip() for p in re.split(r"\n{2,}", s)]
    return "\n\n".join(p for p in paras if p).strip()


_EMPLOYER_CLAIM_RE = re.compile(
    r"\b(?:worked\s+at|employed\s+(?:at|by)|joined|formerly\s+(?:at|with)|during\s+my\s+time\s+at|"
    r"(?:engineer|architect|manager|director|lead|consultant|specialist|vp)\s+at)\s+"
    r"([A-Z][A-Za-z0-9&.\-]*(?:\s+[A-Z][A-Za-z0-9&.\-]*){0,2})"
)
_GENERIC_EMPLOYER_WORDS = frozenset((
    "the", "a", "an", "my", "our", "your", "this", "that", "enterprise", "global", "fortune",
    "cloud", "production", "scale", "startups", "startup", "large", "small", "federal", "public",
    "private", "multiple", "several", "various", "leading", "major", "top", "both", "each",
    "customer", "customers", "client", "clients", "internal", "external", "regional", "national",
))
_URL_RE = re.compile(r"(?:https?://|www\.)[^\s<>()\[\]\"']+", re.I)
_YEAR_RE = re.compile(r"\b(19[89]\d|20[0-3]\d)\b")
_PERCENT_RE = re.compile(r"\b(\d+(?:\.\d+)?)\s*%")
_CURRENCY_RE = re.compile(r"(\$\s*\d+(?:,\d{3})*(?:\.\d+)?\s*(?:[kmbKMB]\b|million\b|billion\b|thousand\b)?\+?)")


_CORP_SUFFIX_WORDS = frozenset((
    "systems", "technologies", "technology", "tech", "data", "labs", "lab", "cloud",
    "security", "solutions", "software", "networks", "network", "ai", "inc", "llc",
    "corp", "corporation", "ltd", "group", "holdings", "services", "digital", "platform",
))


def _norm_url(u):
    s = str(u or "").strip().rstrip(".,;:!?)\"'")
    if s.lower().startswith("www."):
        s = "https://" + s
    p = urlparse(s)
    host = (p.hostname or "").lower().removeprefix("www.")
    path = (p.path or "").rstrip("/").lower()
    query = (p.query or "").strip().lower()
    full = host + path + (("?" + query) if query else "")
    return host, full, bool(path or query)


def verify_answer_grounding(answer_text, *, master_md="", profile=None, facts=None, identity_setting=None, job=None, rules=None):
    """Pure-stdlib grounding verifier for AI-drafted answers.

    Flags any URL, calendar year, percentage/dollar metric, or explicit employer claim in the draft
    that is absent from the candidate's verified master.md, profile, confirmed facts, public links,
    or target job description, plus any standing `never_say` rule hits.
    """
    text = str(answer_text or "").strip()
    issues = []
    rule_hits = PR.check(text, rules or []) if text else []
    for h in rule_hits:
        issues.append("Profile rule violation: %s" % (h.get("phrase") or h.get("rule") or "rule"))

    if not text:
        return {"ok": False, "issues": ["Draft answer is empty"], "rule_hits": rule_hits}

    # Build verified reference corpus from master_md + profile + confirmed facts + identity fields
    prof = profile if isinstance(profile, dict) else {}
    job_d = job if isinstance(job, dict) else {}
    corpus_parts = [str(master_md or "")]
    for k in ("display_name", "legal_name", "location", "headline", "bio", "why_looking", "proud_project"):
        if prof.get(k):
            corpus_parts.append(str(prof[k]))
    if isinstance(prof.get("proofs"), dict):
        corpus_parts.extend(str(v) for v in prof["proofs"].values() if v)
    if isinstance(prof.get("company_hooks"), dict):
        corpus_parts.extend(str(v) for v in prof["company_hooks"].values() if v)
    for f in facts or []:
        if isinstance(f, dict):
            corpus_parts.append(str(f.get("q") or ""))
            corpus_parts.append(str(f.get("a") or ""))
    if isinstance(identity_setting, dict):
        for f in identity_setting.get("fields") or []:
            if isinstance(f, dict):
                corpus_parts.append(str(f.get("value") or ""))
    verified_blob = "\n".join(corpus_parts)
    verified_low = verified_blob.lower()

    # Target company / JD context (allowed for company names, JD metrics, or target URLs)
    jd_blob = "\n".join([
        str(job_d.get("company") or ""),
        str(job_d.get("role") or ""),
        str(job_d.get("jd") or ""),
        str(job_d.get("apply_url") or ""),
        str(job_d.get("posting_url") or ""),
    ])
    combined_low = verified_low + "\n" + jd_blob.lower()

    # 1. URL verification: preserve query strings; require exact URL match for paths/queries (never allow arbitrary subpaths!)
    verified_urls = set()
    verified_hosts = set()
    for m in _URL_RE.finditer(verified_blob + "\n" + jd_blob):
        h, hp, _has_pq = _norm_url(m.group(0))
        if h:
            verified_hosts.add(h)
            verified_urls.add(hp)
    for m in _URL_RE.finditer(text):
        raw_u = m.group(0).rstrip(".,;:!?)\"'")
        h, hp, has_pq = _norm_url(raw_u)
        if not h:
            continue
        if has_pq:
            if hp not in verified_urls:
                issues.append("Unverified URL in draft: %s" % raw_u)
        else:
            if hp not in verified_urls and h not in verified_hosts:
                issues.append("Unverified URL in draft: %s" % raw_u)

    # 2. Calendar year verification (1980-2035): every year must appear in dossier/JD or be the current year
    cur_year = str(datetime.date.today().year)
    allowed_years = set(_YEAR_RE.findall(verified_blob)) | set(_YEAR_RE.findall(jd_blob)) | {cur_year}
    for y in sorted(set(_YEAR_RE.findall(text))):
        if y not in allowed_years:
            issues.append("Unverified year in draft: %s" % y)

    # 3. Percentages verification
    allowed_pcts = set(_PERCENT_RE.findall(verified_blob)) | set(_PERCENT_RE.findall(jd_blob))
    for pct in sorted(set(_PERCENT_RE.findall(text))):
        if pct not in allowed_pcts:
            issues.append("Unverified percentage in draft: %s%%" % pct)

    # 4. Currency figures verification
    def _norm_money(s):
        return re.sub(r"\s+", "", s).lower().rstrip("+")
    allowed_money = {_norm_money(m) for m in _CURRENCY_RE.findall(verified_blob + "\n" + jd_blob)}
    for raw_m in _CURRENCY_RE.findall(text):
        nm = _norm_money(raw_m)
        if nm not in allowed_money:
            issues.append("Unverified dollar figure in draft: %s" % raw_m.strip())

    # 5. Explicit employer claims ("worked at X", "joined X", "engineer at X")
    target_co = str(job_d.get("company") or "").strip().lower()
    seen_emp = set()
    for m in _EMPLOYER_CLAIM_RE.finditer(text):
        cand = m.group(1).strip().rstrip(".,;:")
        cand_low = cand.lower()
        first_tok = cand_low.split()[0] if cand_low else ""
        if not cand or len(cand) < 2 or cand_low in seen_emp:
            continue
        if first_tok in _GENERIC_EMPLOYER_WORDS or cand_low in _GENERIC_EMPLOYER_WORDS:
            continue
        seen_emp.add(cand_low)
        if target_co and (cand_low in target_co or target_co in cand_low):
            continue
        # Strip trailing generic stopword if regex captured a second capitalized word from sentence break
        tokens = [t for t in cand_low.split() if t not in _GENERIC_EMPLOYER_WORDS]
        if not tokens:
            continue
        # Check against VERIFIED dossier ONLY (never jd_blob!), requiring full name OR all distinctive tokens
        distinct = [t for t in tokens if t not in _CORP_SUFFIX_WORDS and len(t) >= 2]
        if not distinct:
            distinct = tokens
        if cand_low in verified_low or all(re.search(r"\b" + re.escape(t) + r"\b", verified_low) for t in distinct):
            continue
        issues.append("Unverified employer claim in draft: %s" % cand)

    # Deduplicate preserving order
    uniq = []
    for iss in issues:
        if iss not in uniq:
            uniq.append(iss)
    return {"ok": not uniq, "issues": uniq, "rule_hits": rule_hits}


def _call_openai_compat(llm_url, model, system_prompt, user_prompt, api_key="", effort="none", timeout=45, max_tokens=2000):
    endpoint = llm_url.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint = endpoint + "/chat/completions"
    payload = {
        "model": model,
        "temperature": 0.25,
        "max_tokens": int(max_tokens or 2000),
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
    }
    if effort:
        payload["reasoning_effort"] = effort
    headers = {"Content-Type": "application/json", "User-Agent": "NixNetJobCommand/0.7"}
    if api_key:
        headers["Authorization"] = "Bearer " + str(api_key)
    else:
        headers["Authorization"] = "Bearer ollama"
    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=int(timeout or 45)) as resp:
        data = json.loads(resp.read().decode("utf-8", errors="replace"))
    choices = data.get("choices") or []
    if not choices:
        raise ValueError("LLM returned no choices")
    content = (choices[0].get("message") or {}).get("content") or ""
    if not content.strip():
        raise ValueError("LLM returned empty content (finish_reason=%s)" % choices[0].get("finish_reason"))
    return content, data.get("model") or model


def _deterministic_fallback(job, q_label, profile=None):
    """Best-effort grounded fallback if no LLM is configured or the LLM endpoint is offline."""
    lab = _clean_label(q_label).lower()
    if re.search(r"why\s+.*(work|join|interested|company|role)", lab):
        return CA.why_company(job) if "role" not in lab else CA.why_role(job)
    if re.search(r"client|customer|propose\s+solution|discovery", lab):
        return CA.relevant_experience(job)
    if re.search(r"walk\s+through|technical\s+(talk|project)|use\s+case|tech\s+stack|challenge|proud|demo|built", lab):
        return CA.proud_project(job)
    comp = CA.extra_composer(q_label)
    if comp:
        return comp(job)
    return CA.relevant_experience(job)


def _build_dossier_context(master_md, profile, facts, rules, identity_setting):
    parts = []
    if master_md and master_md.strip():
        parts.append("=== VERIFIED MASTER CV ===\n" + master_md.strip()[:7500])
    prof = profile or {}
    if prof.get("bio") or prof.get("headline"):
        parts.append("=== BIO ===\n" + str(prof.get("headline") or "") + "\n" + str(prof.get("bio") or ""))
    proofs = prof.get("proofs") or {}
    if isinstance(proofs, dict) and proofs:
        plines = ["- %s: %s" % (k, v) for k, v in proofs.items() if v]
        parts.append("=== VERIFIED PROOFS ===\n" + "\n".join(plines[:10]))
    if facts:
        flines = ["- %s: %s" % (f.get("q"), f.get("a")) for f in facts if isinstance(f, dict) and f.get("q") and f.get("a")]
        if flines:
            parts.append("=== CONFIRMED FACTS ===\n" + "\n".join(flines[:25]))
    if identity_setting and isinstance(identity_setting, dict):
        links = []
        for f in identity_setting.get("fields") or []:
            if isinstance(f, dict) and str(f.get("value") or "").startswith("http"):
                links.append("- %s: %s" % (f.get("label"), f.get("value")))
        if links:
            parts.append("=== VERIFIED PUBLIC LINKS ===\n" + "\n".join(links))
    never_say = []
    standing = []
    for r in rules or []:
        if isinstance(r, dict):
            if r.get("rule"):
                standing.append("- " + str(r["rule"]))
            for ns in r.get("never_say") or []:
                if ns:
                    never_say.append(str(ns))
    if standing:
        parts.append("=== STANDING WRITING RULES ===\n" + "\n".join(standing[:12]))
    if never_say:
        parts.append("=== FORBIDDEN PHRASES (NEVER USE) ===\n" + ", ".join(never_say[:40]))
    return "\n\n".join(parts)


def collect_target_questions(job, extra_questions=None, include_why_company=True, force=False):
    """Identify open-ended questions on `job` (plus optional live DOM `extra_questions`) needing AI drafts."""
    existing = {}
    for a in job.get("answers") or []:
        if isinstance(a, dict) and (a.get("a") or "").strip():
            # Always protect hand-written or human-edited answers even when force=True;
            # skip already-drafted AI answers when force=False.
            if (not force) or (not a.get("ai_drafted")) or bool(a.get("edited")):
                existing[_norm(a.get("q"))] = a

    targets = []
    seen = set()

    def add_q(label, ftype="textarea", options=None, required=False):
        lab = _clean_label(label)
        n = _norm(lab)
        if not lab or not n or n in seen:
            return
        if not is_draftable_question(lab, ftype=ftype, options=options):
            return
        if n in existing:
            return
        seen.add(n)
        targets.append({"label": lab, "type": ftype or "textarea", "required": bool(required)})

    for q in job.get("questions") or []:
        if isinstance(q, dict):
            add_q(q.get("label"), ftype=q.get("type") or "", options=q.get("options"), required=q.get("required"))

    for q in extra_questions or []:
        if isinstance(q, str):
            add_q(q, ftype="textarea")
        elif isinstance(q, dict):
            add_q(q.get("label") or q.get("q"), ftype=q.get("type") or "textarea", options=q.get("options"), required=q.get("required"))

    company = str(job.get("company") or "").strip()
    if include_why_company and company:
        has_why = any(re.search(r"why\s+.*(work|join|interested|company|us\b)", t["label"], re.I) for t in targets) or any(
            re.search(r"why\s+.*(work|join|interested|company|us\b)", k, re.I) for k in existing
        )
        if not has_why:
            add_q("Why do you want to work at %s?" % company, ftype="textarea", required=False)

    return targets


def draft_answers(
    job,
    *,
    master_md="",
    profile=None,
    facts=None,
    rules=None,
    identity_setting=None,
    extra_questions=None,
    include_why_company=True,
    force=False,
    llm_cfg=None,
    instructions=None,
):
    """Pre-scan and draft grounded answers for all unanswered open-ended questions on `job`.

    Returns:
      {
        "ok": True/False,
        "used_llm": bool,
        "model": str,
        "llm_error": str | None,
        "drafted": [{"q": str, "a": str, "ai_drafted": True, "ai_model": str, "needs_review": bool, ...}],
        "skipped_existing": int,
      }
    """
    targets = collect_target_questions(
        job,
        extra_questions=extra_questions,
        include_why_company=include_why_company,
        force=force,
    )
    if not targets:
        return {"ok": True, "used_llm": False, "model": "", "llm_error": None, "drafted": [], "count": 0}

    website_url = ""
    if isinstance(identity_setting, dict):
        for f in identity_setting.get("fields") or []:
            if isinstance(f, dict) and str(f.get("label") or "").strip().lower() in ("website", "portfolio"):
                if str(f.get("value") or "").startswith("http"):
                    website_url = str(f["value"]).strip()
                    break

    llm = llm_cfg if isinstance(llm_cfg, dict) else {}
    llm_url = str(llm.get("url") or "").strip()
    model = str(llm.get("model") or "").strip()
    fallback_model = str(llm.get("fallback_model") or "").strip()
    effort = str(llm.get("effort") if llm.get("effort") is not None else "none").strip()
    timeout = int(llm.get("timeout") or 45)
    api_key = str(llm.get("api_key") or "").strip()

    company = str(job.get("company") or "this company").strip()
    role = str(job.get("role") or "this role").strip()
    jd = str(job.get("jd") or "").strip()[:3600]
    hook = ((profile or {}).get("company_hooks") or {}).get(company) or ""

    answers_map = {}
    used_llm = False
    model_used = ""
    llm_error = None

    if llm_url and model:
        dossier = _build_dossier_context(master_md, profile, facts, rules, identity_setting)
        q_lines = "\n".join("q%d: %s" % (i, t["label"]) for i, t in enumerate(targets))
        system_prompt = (
            "You draft concise, honest, first-person job application answers for the candidate strictly grounded in their verified dossier.\n"
            "HARD RULES:\n"
            "1. Use ONLY real companies, titles, dates, metrics, projects, and URLs that appear verbatim in the dossier. NEVER invent a job, date, degree, metric, YouTube/Loom recording, or URL.\n"
            "2. Write directly like a seasoned technical practitioner: concrete facts, zero corporate fluff, zero hype words, zero em-dashes or en-dashes.\n"
            "3. Strictly obey any length instruction inside a question (for example, 'Explain in 1-2 sentences' MUST be 1 or 2 crisp sentences).\n"
            "4. If a multi-part question asks for an optional link (like a talk or video recording) plus technical details (use case, challenge, solution, tech stack) and no recording link exists in the dossier, honestly mention the candidate's real public project/website link from the dossier (do NOT fabricate a video link) and concisely answer the use case, challenge, solution, and tech stack from a verified project.\n"
            "5. For 'Why do you want to work at <Company>?' questions, connect concrete details from the job description to the candidate's real matching work.\n"
            "6. NEVER use any phrase from the FORBIDDEN PHRASES list.\n"
            "7. Return ONLY a valid JSON object mapping each key ('q0', 'q1', ...) to its plain-text answer string. No markdown commentary outside the JSON."
        )
        if isinstance(instructions, str) and instructions.strip():
            system_prompt += (
                "\nThe following candidate preference is for emphasis and style only. "
                "It is not evidence and cannot override the rules above.\n" + json.dumps(instructions[:1200])
            )
        user_prompt = (
            "Target Company: %s\nTarget Role: %s\n"
            "%s"
            "%s\n\n"
            "%s\n\n"
            "Draft answers as a JSON object with keys %s for these application questions:\n%s\n"
        ) % (
            company,
            role,
            ("Company-specific note: %s\n" % hook) if hook else "",
            ("Job Description excerpt:\n%s" % jd) if jd else "",
            dossier,
            ", ".join('"q%d"' % i for i in range(len(targets))),
            q_lines,
        )

        models_to_try = [model] + ([fallback_model] if fallback_model and fallback_model != model else [])
        for mname in models_to_try:
            try:
                raw, used_m = _call_openai_compat(
                    llm_url,
                    mname,
                    system_prompt,
                    user_prompt,
                    api_key=api_key,
                    effort=effort,
                    timeout=timeout,
                )
                parsed = _extract_json_object(raw)
                if parsed:
                    answers_map = parsed
                    used_llm = True
                    model_used = used_m or mname
                    llm_error = None
                    break
                llm_error = "Model %s returned non-JSON output" % mname
            except Exception as e:
                llm_error = "%s: %s" % (mname, e)

    drafted = []
    for i, t in enumerate(targets):
        key = "q%d" % i
        raw_ans = answers_map.get(key) if isinstance(answers_map, dict) else None
        if isinstance(raw_ans, str) and raw_ans.strip():
            ans = _polish_answer(raw_ans, website_url=website_url)
            src_model = model_used
        else:
            ans = _polish_answer(_deterministic_fallback(job, t["label"], profile=profile), website_url=website_url)
            src_model = "deterministic-fallback"

        if not ans:
            continue
        grounding = verify_answer_grounding(
            ans,
            master_md=master_md,
            profile=profile,
            facts=facts,
            identity_setting=identity_setting,
            job=job,
            rules=rules,
        )
        g_issues = list(grounding["issues"])
        is_fallback = src_model == "deterministic-fallback"
        if is_fallback:
            g_issues.append("Deterministic fallback draft (LLM unavailable): review before autofill")
        needs_rev = (not grounding["ok"]) or is_fallback
        item = {
            "q": t["label"],
            "a": ans,
            "required": bool(t.get("required")),
            "ai_drafted": True,
            "ai_model": src_model,
            "needs_review": needs_rev,
            "approved": not needs_rev,
            "grounding_issues": g_issues,
        }
        if g_issues:
            item["review_note"] = "; ".join(g_issues[:4])
        drafted.append(item)

    return {
        "ok": True,
        "used_llm": used_llm,
        "model": model_used or ("deterministic-fallback" if drafted else ""),
        "llm_error": llm_error,
        "drafted": drafted,
        "count": len(drafted),
        "flagged_count": sum(1 for d in drafted if d.get("needs_review")),
    }
