#!/usr/bin/env python3
"""Plain-text master CV tailoring and PDF rendering for NixNet Job Command.

The candidate keeps ONE plain-text Markdown master CV (data/resumes/master.md)
with verified career history, tagged accomplishment bullets, projects, skills,
and headline/summary variants.

For each role, this module:
  1. Detects the role archetype (fde, sa, se, ce, devrel, ai-infra, consult).
  2. Extracts JD keywords and builds a transparent match/gap matrix.
  3. Re-orders and selects the strongest TRUE bullets, projects and skills from
     master.md into a clean per-job tailored Markdown CV (.md) and plain text (.txt).
  4. Verifies the tailored CV against profile_rules (never_say phrases) and checks
     that no unverified employer names or years were invented.
  5. Renders ATS-clean single-column HTML and compiles a selectable-text PDF via
     local headless Chromium / Google Chrome / Brave (zero pip dependencies).

Any tailored .md file can be hand-edited or refined by an agent/LLM, verified,
and recompiled to PDF in under a second.

Stdlib only (Python 3.9+).
"""
from __future__ import annotations

import datetime
import hashlib
from functools import lru_cache
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import quote as _url_quote

import custom_answers as CA
import markdown as MD
import profile_rules as PR
import user_md as UMD

try:
    from config import CFG as _CFG
except Exception:
    _CFG = None


def _today_iso():
    if _CFG is not None:
        try:
            return _CFG.today().isoformat()
        except Exception:
            pass
    return datetime.date.today().isoformat()


def _now_iso():
    if _CFG is not None:
        try:
            return _CFG.now().isoformat(timespec="seconds")
        except Exception:
            pass
    return datetime.datetime.now().isoformat(timespec="seconds")


SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,160}$")

# High-signal domain & technical vocabulary used alongside master.md skills for JD matching.
TECH_LEXICON = [
    "private llm", "sovereign ai", "generative ai", "genai", "llm", "ai agents", "agentic",
    "ai governance", "ai infrastructure", "ai platform", "applied ai", "inference", "vllm",
    "ollama", "rag", "retrieval augmented generation", "fine-tuning", "quantization",
    "tensor parallelism", "gpu", "nvidia", "cuda", "dcgm", "mcp", "model context protocol",
    "claude", "openai", "langchain", "llamaindex", "copilot studio", "vector search",
    "kubernetes", "k8s", "k3s", "docker", "containers", "linux", "proxmox", "vmware", "vcf",
    "aws", "gcp", "azure", "hybrid cloud", "private cloud", "on-premises", "on premises",
    "air-gapped", "terraform", "gitops", "ci/cd", "devops", "devsecops",
    "python", "typescript", "javascript", "go", "golang", "rust", "java", "sql", "bash",
    "postgres", "postgresql", "kafka", "clickhouse", "databricks", "snowflake", "elastic",
    "opensearch", "redis", "neo4j", "graphrag", "supabase", "cloudflare",
    "prometheus", "grafana", "observability", "opentelemetry", "datadog",
    "storage", "nvme", "all-flash", "backup", "disaster recovery", "networking", "100gbe",
    "zero trust", "tailscale", "iam", "identity", "security", "hipaa", "soc 2", "compliance",
    "solutions architect", "solutions engineer", "presales", "pre-sales", "post-sales",
    "forward deployed", "customer engineering", "developer relations", "devrel",
    "proof of concept", "poc", "pov", "discovery", "demos", "prototypes", "business case",
    "rfp", "partner enablement", "technical writing", "open source", "api", "microservices",
    "distributed systems", "data center", "colocation", "virtualization", "automation",
]

ARCHETYPE_KEYWORDS = {
    "fde": [r"\bforward\s+deployed\b", r"\bfde\b", r"\bfield\s+engineer\b", r"\bdeployment\s+strategist\b", r"\bdeployment\s+engineer\b"],
    "devrel": [r"\bdevrel\b", r"\bdeveloper\s+relations\b", r"\bdeveloper\s+advocate\b", r"\bdeveloper\s+experience\b", r"\btechnical\s+evangelist\b"],
    "ai-infra": [r"\bai\s+infra", r"\bgpu\b", r"\bprivate\s+ai\b", r"\bsovereign\s+ai\b", r"\binference\b", r"\bai\s+factory\b", r"\bdata\s+center\b"],
    "sa": [r"\bsolutions?\s+architect\b", r"\bcloud\s+architect\b", r"\bapplied\s+ai\s+architect\b", r"\bpartner\s+architect\b", r"\bai\s+architect\b"],
    "se": [r"\bsolutions?\s+engineer\b", r"\bsales\s+engineer\b", r"\bpre-?sales\b", r"\btechnical\s+sales\b"],
    "ce": [r"\bcustomer\s+engineer\b", r"\bpartner\s+engineer\b", r"\bsolutions?\s+consultant\b", r"\btechnical\s+account\b"],
    "consult": [r"\bstrategist\b", r"\badvisor\b", r"\bconsultant\b", r"\btransformation\b"],
}

STYLES = ("clean-blue", "cyber-cyan", "minimal-ats")


def _norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip()


def _clean_prose(s):
    s = str(s or "").replace("\u2014", ", ").replace("\u2013", "-").replace("\u00a0", " ")
    return re.sub(r"[ \t]+", " ", s).strip()


def _parse_tags(raw):
    if not raw:
        return []
    return [t.strip().lower() for t in re.split(r"[,\s]+", raw) if t.strip()]


def parse_master_md(text):
    """Parse master.md into structured candidate resume data."""
    fm, body = MD.parse_frontmatter(text or "")
    sec = MD.split_sections(body)

    # Headlines: `- [archetype] Headline text`
    headlines = {}
    for raw in (sec.get("headlines") or "").splitlines():
        m = re.match(r"^[-*]\s+\[([^\]]+)\]\s*(.+)$", raw.strip())
        if m:
            headlines[m.group(1).strip().lower()] = m.group(2).strip()

    # Summaries: `### [archetype]` followed by paragraphs
    summaries = {}
    cur_key, buf = None, []
    for raw in (sec.get("summaries") or "").splitlines():
        hm = re.match(r"^###\s+\[?([^\]]+?)\]?\s*$", raw.strip())
        if hm:
            if cur_key is not None:
                summaries[cur_key] = _norm(" ".join(buf))
            cur_key = hm.group(1).strip().lower()
            buf = []
        elif cur_key is not None and raw.strip():
            buf.append(raw.strip())
    if cur_key is not None:
        summaries[cur_key] = _norm(" ".join(buf))
    if not summaries and (sec.get("summary") or "").strip():
        summaries["default"] = _norm(sec.get("summary"))

    # Experience: `### Title | Company, Location | Dates`
    experience = []
    cur_job = None
    for raw in (sec.get("experience") or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("### "):
            if cur_job:
                experience.append(cur_job)
            parts = [p.strip() for p in line[4:].split("|")]
            title = parts[0] if len(parts) > 0 else ""
            company = parts[1] if len(parts) > 1 else ""
            dates = parts[2] if len(parts) > 2 else ""
            tags = []
            if len(parts) > 3:
                tm = re.search(r"\[tags:\s*([^\]]+)\]", parts[3], re.I)
                tags = _parse_tags(tm.group(1) if tm else parts[3])
            cur_job = {
                "title": title,
                "company": company,
                "dates": dates,
                "tags": tags,
                "intro": "",
                "bullets": [],
            }
            continue
        if cur_job is None:
            continue
        if line.startswith(">"):
            intro_part = line[1:].strip()
            cur_job["intro"] = (cur_job["intro"] + " " + intro_part).strip()
            continue
        bm = re.match(r"^[-*]\s+(.+)$", line)
        if bm:
            btxt = bm.group(1).strip()
            btags = []
            tm = re.match(r"^\[tags:\s*([^\]]+)\]\s*(.+)$", btxt, re.I)
            if tm:
                btags = _parse_tags(tm.group(1))
                btxt = tm.group(2).strip()
            cur_job["bullets"].append({
                "text": btxt,
                "tags": btags,
                "pinned": ("core" in btags or "pin" in btags),
            })
        elif not cur_job["bullets"]:
            cur_job["intro"] = (cur_job["intro"] + " " + line).strip()
    if cur_job:
        experience.append(cur_job)

    # Projects: `### Name | url | [tags: ...]` followed by description
    projects = []
    cur_proj = None
    for raw in (sec.get("projects") or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("### "):
            if cur_proj:
                projects.append(cur_proj)
            parts = [p.strip() for p in line[4:].split("|")]
            name = parts[0] if len(parts) > 0 else ""
            url = ""
            ptags = []
            for extra in parts[1:]:
                tm = re.search(r"\[tags:\s*([^\]]+)\]", extra, re.I)
                if tm:
                    ptags.extend(_parse_tags(tm.group(1)))
                elif extra and not url:
                    url = extra
            cur_proj = {"name": name, "url": url, "tags": ptags, "text": ""}
        elif cur_proj is not None:
            cur_proj["text"] = (cur_proj["text"] + " " + line).strip()
    if cur_proj:
        projects.append(cur_proj)

    # Skills: `- **Category** [tags: ...]: a · b · c`
    skills = []
    for raw in (sec.get("skills") or "").splitlines():
        line = raw.strip()
        m = re.match(r"^[-*]\s+\*\*([^*]+)\*\*\s*(?:\[tags:\s*([^\]]+)\])?\s*:?\s*(.+)$", line, re.I)
        if m:
            cat = m.group(1).strip().rstrip(":")
            stags = _parse_tags(m.group(2) or "")
            items_raw = m.group(3).strip().lstrip(":").strip()
            sep = "·" if "·" in items_raw else ","
            items = [x.strip() for x in items_raw.split(sep) if x.strip()]
            skills.append({"category": cat, "tags": stags, "items": items})

    # Education & Additional
    education = [re.sub(r"^[-*]\s+", "", l.strip()) for l in (sec.get("education") or "").splitlines() if l.strip()]
    additional = [re.sub(r"^[-*]\s+", "", l.strip()) for l in (sec.get("additional") or "").splitlines() if l.strip()]

    links = fm.get("links") if isinstance(fm.get("links"), list) else []
    return {
        "meta": fm,
        "name": str(fm.get("name") or fm.get("legal_name") or "").strip(),
        "legal_name": str(fm.get("legal_name") or fm.get("name") or "").strip(),
        "location": str(fm.get("location") or "").strip(),
        "email": str(fm.get("email") or "").strip(),
        "phone": str(fm.get("phone") or "").strip(),
        "links": [str(x).strip() for x in links if str(x).strip()],
        "tagline_note": str(fm.get("tagline_note") or "").strip(),
        "default_headline": str(fm.get("default_headline") or headlines.get("default") or "").strip(),
        "style": str(fm.get("style") or "clean-blue").strip().lower(),
        "headlines": headlines,
        "summaries": summaries,
        "experience": experience,
        "projects": projects,
        "skills": skills,
        "education": education,
        "additional": additional,
    }


def detect_archetype(job):
    """Classify the job into a resume archetype from kind, role title, category, and JD."""
    kind = str(job.get("kind") or "").strip().lower()
    if kind in ("fde", "sa", "se", "ce", "devrel", "ai-infra", "consult"):
        return kind
    cat = str(job.get("category") or "").strip().lower()
    title = str(job.get("role") or "").lower()
    for arch, patterns in ARCHETYPE_KEYWORDS.items():
        if any(re.search(rx, title, re.I) for rx in patterns):
            return arch
    if cat in ("ai-infra", "infra", "storage"):
        return "ai-infra"
    jd_head = str(job.get("jd") or "")[:1500].lower()
    for arch, patterns in ARCHETYPE_KEYWORDS.items():
        if any(re.search(rx, jd_head, re.I) for rx in patterns):
            return arch
    return "default"


def _term_rx(term):
    t = term.strip()
    if not t:
        return None
    body = r"[\s\-/]+".join(re.escape(w) for w in re.split(r"[\s\-/]+", t) if w)
    left = r"(?<![A-Za-z0-9])" if t[:1].isalnum() else ""
    right = r"(?![A-Za-z0-9])" if t[-1:].isalnum() else ""
    return re.compile(left + body + right, re.I)


def extract_jd_keywords(job, master, profile=None):
    """Return {archetype, matched, missing, coverage_pct} comparing JD + requirements against master.md."""
    archetype = detect_archetype(job)
    jd_text = "\n".join([
        str(job.get("role") or ""),
        str(job.get("requirements") or ""),
        " ".join(str(s) for s in (job.get("skills") or [])),
        re.sub(r"(?s)<[^>]+>", " ", str(job.get("jd") or "")),
    ])
    master_blob = "\n".join([
        master.get("default_headline") or "",
        " ".join(master.get("summaries", {}).values()),
        " ".join(
            j.get("title", "") + " " + j.get("intro", "") + " " + " ".join(b["text"] for b in j.get("bullets", []))
            for j in master.get("experience", [])
        ),
        " ".join(p.get("name", "") + " " + p.get("text", "") for p in master.get("projects", [])),
        " ".join(" ".join(g.get("items", [])) for g in master.get("skills", [])),
    ])

    vocab = []
    seen = set()

    def add_term(t):
        t = _norm(t)
        if not t or len(t) < 2 or len(t) > 48:
            return
        k = t.lower()
        if k not in seen:
            seen.add(k)
            vocab.append(t)

    for g in master.get("skills", []):
        for it in g.get("items", []):
            add_term(it)
    for sk in (profile or {}).get("skills") or []:
        add_term(sk)
    for sk in job.get("skills") or []:
        add_term(sk)
    for t in TECH_LEXICON:
        add_term(t)

    matched, missing = [], []
    for term in vocab:
        rx = _term_rx(term)
        if not rx:
            continue
        if rx.search(jd_text):
            if rx.search(master_blob):
                matched.append(term)
            else:
                missing.append(term)

    total = len(matched) + len(missing)
    coverage = int(round(100.0 * len(matched) / total)) if total else (100 if matched else 0)
    return {
        "archetype": archetype,
        "matched": matched[:30],
        "missing": missing[:20],
        "coverage_pct": coverage,
    }


def _score_text(text, tags, matched_terms, archetype):
    score = 0.0
    t_low = text.lower()
    for term in matched_terms:
        rx = _term_rx(term)
        if rx and rx.search(t_low):
            score += 3.0
    if archetype in tags:
        score += 4.0
    if archetype == "ai-infra" and ("ai" in tags or "infra" in tags or "gpu" in tags):
        score += 2.5
    if archetype in ("se", "sa", "ce") and ("presales" in tags or "se" in tags or "sa" in tags):
        score += 2.0
    if "core" in tags or "pin" in tags:
        score += 2.0
    return score


def _pick_variant(variants, archetype, default_val=""):
    if not variants:
        return default_val
    if archetype in variants:
        return variants[archetype]
    fallback_chain = {
        "ai-infra": ("sa", "se", "default"),
        "fde": ("ai-infra", "se", "default"),
        "ce": ("se", "sa", "default"),
        "sa": ("se", "ai-infra", "default"),
        "se": ("sa", "default"),
        "devrel": ("fde", "default"),
        "consult": ("sa", "se", "default"),
    }
    for fb in fallback_chain.get(archetype, ("default",)):
        if fb in variants:
            return variants[fb]
    return variants.get("default") or next(iter(variants.values()))


def tailor_resume(master_text, job, profile=None, rules=None, style=None, max_projects=5, max_bullets_recent=5, max_bullets_older=3, focus=None):
    """Build a tailored plain-text Markdown CV + match report from master.md for one job."""
    master = parse_master_md(master_text)
    analysis = extract_jd_keywords(job, master, profile=profile)
    arch = analysis["archetype"]
    # Weight existing evidence only. Preferences never become new resume text.
    matched = analysis["matched"]
    ranked_terms = list(matched)
    if isinstance(focus, list):
        for term in focus[:30]:
            if isinstance(term, str) and term.strip() and len(term) <= 80:
                ranked_terms.extend([term] * 2)
    chosen_style = (style or master.get("style") or "clean-blue").strip().lower()
    if chosen_style not in STYLES:
        chosen_style = "clean-blue"

    headline = _clean_prose(_pick_variant(master["headlines"], arch, master["default_headline"]))
    summary = _clean_prose(_pick_variant(master["summaries"], arch, ""))

    # Score & reorder experience bullets (never dropping a role, never altering dates/companies/titles)
    tailored_exp = []
    for idx, role in enumerate(master["experience"]):
        bullets = role.get("bullets") or []
        scored = []
        for bi, b in enumerate(bullets):
            sc = _score_text(b["text"], b["tags"], ranked_terms, arch)
            scored.append((0 if b["pinned"] else 1, -sc, bi, b["text"]))
        scored.sort()
        limit = max_bullets_recent if idx < 2 else max_bullets_older
        kept_bullets = [_clean_prose(x[3]) for x in scored[:limit]] if bullets else []
        tailored_exp.append({
            "title": role["title"],
            "company": role["company"],
            "dates": role["dates"],
            "intro": _clean_prose(role.get("intro") or ""),
            "bullets": kept_bullets,
        })

    # Score & pick top projects
    scored_proj = []
    for pi, p in enumerate(master["projects"]):
        sc = _score_text(p["name"] + " " + p["text"], p["tags"], ranked_terms, arch)
        scored_proj.append((-sc, pi, p))
    scored_proj.sort()
    tailored_projects = [x[2] for x in scored_proj[:max_projects]]

    # Score & reorder skill groups + promote JD-matched items within each group
    scored_skills = []
    for gi, g in enumerate(master["skills"]):
        g_blob = g["category"] + " " + " ".join(g["items"])
        sc = _score_text(g_blob, g["tags"], ranked_terms, arch)
        items_scored = []
        for ii, it in enumerate(g["items"]):
            hit = 1 if any(_term_rx(m) and _term_rx(m).search(it) for m in matched) else 0
            items_scored.append((-hit, ii, it))
        items_scored.sort()
        scored_skills.append((-sc, gi, {"category": g["category"], "items": [x[2] for x in items_scored]}))
    scored_skills.sort()
    tailored_skills = [x[2] for x in scored_skills]

    # Emit clean tailored Markdown (fully editable plain text!)
    today = _today_iso()
    lines = ["---"]
    fm_items = [
        ("ref", job.get("ref") or ""),
        ("company", job.get("company") or ""),
        ("role", job.get("role") or ""),
        ("archetype", arch),
        ("tailored_at", today),
        ("style", chosen_style),
        ("coverage_pct", analysis["coverage_pct"]),
        ("name", master["name"]),
        ("legal_name", master["legal_name"]),
        ("headline", headline),
        ("location", master["location"]),
        ("email", master["email"]),
        ("phone", master["phone"]),
        ("tagline_note", master["tagline_note"]),
    ]
    for k, v in fm_items:
        if v not in (None, ""):
            val = str(v) if isinstance(v, (int, float)) else json.dumps(str(v), ensure_ascii=False)
            lines.append("%s: %s" % (k, val))
    if master["links"]:
        lines.append("links: " + json.dumps(master["links"], ensure_ascii=False))
    if matched:
        lines.append("matched_keywords: " + json.dumps(matched[:15], ensure_ascii=False))
    if analysis["missing"]:
        lines.append("missing_keywords: " + json.dumps(analysis["missing"][:10], ensure_ascii=False))
    lines += ["---", "", "# %s" % (master["name"] or "Candidate"), ""]
    if headline:
        lines += [headline, ""]

    if summary:
        lines += ["## Summary", "", summary, ""]

    if tailored_exp:
        lines += ["## Experience", ""]
        for r in tailored_exp:
            header = " | ".join(p for p in (r["title"], r["company"], r["dates"]) if p)
            lines.append("### %s" % header)
            if r["intro"]:
                lines.append(r["intro"])
            for b in r["bullets"]:
                lines.append("- %s" % b)
            lines.append("")

    if tailored_projects:
        lines += ["## Projects", ""]
        for p in tailored_projects:
            url_part = (" | %s" % p["url"]) if p.get("url") else ""
            lines.append("- **%s.** %s%s" % (p["name"], _clean_prose(p["text"]), (" (%s)" % p["url"] if p.get("url") else "")))
        lines.append("")

    if tailored_skills:
        lines += ["## Skills", ""]
        for g in tailored_skills:
            lines.append("- **%s:** %s" % (g["category"], " · ".join(g["items"])))
        lines.append("")

    if master["education"]:
        lines += ["## Education", ""]
        for e in master["education"]:
            lines.append("- %s" % _clean_prose(e))
        lines.append("")

    if master["additional"]:
        lines += ["## Additional", ""]
        for a in master["additional"]:
            lines.append("- %s" % _clean_prose(a))
        lines.append("")

    md_text = "\n".join(lines).rstrip() + "\n"
    guard = verify_tailored_cv(md_text, master_text, rules=rules)
    return {
        "markdown": md_text,
        "analysis": analysis,
        "guard": guard,
        "style": chosen_style,
    }


def verify_tailored_cv(tailored_md, master_text=None, rules=None):
    """Truth and profile-rule check on a tailored CV before rendering to PDF."""
    issues = []
    rule_hits = PR.check(tailored_md, rules or [])
    for h in rule_hits:
        issues.append("Forbidden phrase '%s' (rule: %s)" % (h["phrase"], h["rule"]))
    if "\u2014" in (tailored_md or ""):
        issues.append("Contains em-dash character")
    if re.search(r"<placeholder>|\bTODO\b|\bTBD\b|\bFIXME\b", tailored_md or "", re.I):
        issues.append("Contains placeholder marker")

    if master_text:
        master_years = set(re.findall(r"\b(?:19|20)\d{2}\b", master_text))
        master_years.add(_today_iso()[:4])
        _, t_body = MD.parse_frontmatter(tailored_md or "")
        t_sec = MD.split_sections(t_body)
        exp_text = t_sec.get("experience") or ""
        t_years = set(re.findall(r"\b(?:19|20)\d{2}\b", t_body or ""))
        extra_years = sorted(t_years - master_years)
        if extra_years:
            issues.append("CV mentions year(s) absent from master.md: %s" % ", ".join(extra_years))

        master_parsed = parse_master_md(master_text)
        known_companies = {r["company"].split(",")[0].strip().lower() for r in master_parsed["experience"] if r.get("company")}
        for line in exp_text.splitlines():
            if line.strip().startswith("### "):
                parts = [p.strip() for p in line.strip()[4:].split("|")]
                if len(parts) >= 2:
                    co = parts[1].split(",")[0].strip().lower()
                    if co and known_companies and co not in known_companies:
                        issues.append("Employer '%s' is not in master.md" % parts[1])

    return {"ok": not issues, "issues": issues, "rule_hits": rule_hits}


def _inline_md_html(text):
    """Escape HTML and convert **bold** and inline URLs safely."""
    esc = html.escape(str(text or ""))
    esc = re.sub(r"\*\*([^*]+)\*\*", r"<b>\1</b>", esc)
    esc = re.sub(
        r"\((https?://[^)\s]+|(?:[a-z0-9\-]+\.)+[a-z]{2,}(?:/[^)\s]*)?)\)",
        lambda m: ' <span class="u">%s</span>' % m.group(1),
        esc,
    )
    return esc


def _style_css(style):
    if style == "cyber-cyan":
        accent, border, head_border = "#0e7490", "#cffafe", "#06b6d4"
        h2_font = "'JetBrains Mono', Menlo, monospace"
    elif style == "minimal-ats":
        accent, border, head_border = "#111827", "#d1d5db", "#111827"
        h2_font = "'Inter', Arial, Helvetica, sans-serif"
    else:
        accent, border, head_border = "#0b5cad", "#d1d5db", "#0b5cad"
        h2_font = "'Inter', Arial, Helvetica, sans-serif"
    return """
@page { size: Letter; margin: 0.42in 0.5in; }
* { box-sizing: border-box; margin: 0; padding: 0; }
body { font-family: 'Inter', -apple-system, BlinkMacSystemFont, Arial, Helvetica, sans-serif; font-size: 9.2pt; line-height: 1.36; color: #111827; background: #fff; }
.head { border-bottom: 1.6pt solid %(head_border)s; padding-bottom: 5pt; margin-bottom: 4pt; }
.head h1 { font-size: 20pt; letter-spacing: -0.01em; color: #111827; }
.head .t { font-size: 10.2pt; font-weight: 600; color: %(accent)s; margin-top: 1.5pt; }
.head .c { font-size: 8.5pt; color: #374151; margin-top: 3pt; }
h2 { font-family: %(h2_font)s; font-size: 8.1pt; letter-spacing: 0.12em; text-transform: uppercase; color: %(accent)s; margin: 7pt 0 2.5pt; border-bottom: 0.5pt solid %(border)s; padding-bottom: 1.5pt; break-after: avoid; }
p { margin: 2pt 0; color: #1f2937; }
ul { list-style: none; margin: 1.5pt 0; }
li { position: relative; padding-left: 8.5pt; margin: 1.6pt 0; color: #1f2937; }
li::before { content: ''; position: absolute; left: 0; top: 4.8pt; width: 3pt; height: 3pt; border-radius: 50%%; background: %(accent)s; }
b { font-weight: 600; color: #111827; }
.job { margin-top: 4pt; break-inside: avoid; }
.jh { display: flex; justify-content: space-between; gap: 8pt; align-items: baseline; }
.jt { font-weight: 700; font-size: 9.8pt; color: #111827; }
.jc { color: #374151; flex: 1; padding-left: 4pt; }
.jd { color: #6b7280; font-size: 8.6pt; white-space: nowrap; }
.u { color: %(accent)s; white-space: nowrap; font-size: 8.6pt; }
.skills p { margin: 1.8pt 0; }
.small { font-size: 8.7pt; color: #374151; }
""" % {"accent": accent, "border": border, "head_border": head_border, "h2_font": h2_font}


def render_resume_html(tailored_md, style=None):
    """Render any tailored Markdown CV directly to ATS-clean print HTML."""
    fm, body = MD.parse_frontmatter(tailored_md or "")
    sec = MD.split_sections(body)
    chosen_style = (style or fm.get("style") or "clean-blue").strip().lower()
    if chosen_style not in STYLES:
        chosen_style = "clean-blue"

    name = str(fm.get("name") or fm.get("legal_name") or "").strip()
    if not name:
        h1 = re.search(r"^#\s+(.+)$", body or "", re.M)
        name = h1.group(1).strip() if h1 else "Resume"
    headline = str(fm.get("headline") or "").strip()
    contact_parts = [p for p in (fm.get("location"), fm.get("email"), fm.get("phone")) if p]
    links = fm.get("links") if isinstance(fm.get("links"), list) else []
    contact_parts.extend(str(l).strip() for l in links if str(l).strip())
    if fm.get("tagline_note"):
        contact_parts.append(str(fm["tagline_note"]).strip())

    out = [
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8"><meta name="robots" content="noindex">',
        "<title>%s</title>" % html.escape("%s | %s" % (name, headline) if headline else name),
        "<style>%s</style></head><body>" % _style_css(chosen_style),
        '<div class="head"><h1>%s</h1>' % html.escape(name),
    ]
    if headline:
        out.append('<div class="t">%s</div>' % html.escape(headline))
    if contact_parts:
        out.append('<div class="c">%s</div>' % html.escape(" · ".join(contact_parts)))
    out.append("</div>")

    if (sec.get("summary") or "").strip():
        out.append("<h2>Summary</h2><p>%s</p>" % _inline_md_html(_norm(sec["summary"])))

    if (sec.get("experience") or "").strip():
        out.append("<h2>Experience</h2>")
        cur = None
        jobs_list = []
        for raw in sec["experience"].splitlines():
            line = raw.strip()
            if not line:
                continue
            if line.startswith("### "):
                if cur:
                    jobs_list.append(cur)
                parts = [p.strip() for p in line[4:].split("|")]
                cur = {
                    "title": parts[0] if len(parts) > 0 else "",
                    "company": parts[1] if len(parts) > 1 else "",
                    "dates": parts[2] if len(parts) > 2 else "",
                    "intro": [],
                    "bullets": [],
                }
            elif cur is not None:
                bm = re.match(r"^[-*]\s+(.+)$", line)
                if bm:
                    cur["bullets"].append(bm.group(1).strip())
                else:
                    cur["intro"].append(line)
        if cur:
            jobs_list.append(cur)
        for r in jobs_list:
            out.append('<div class="job"><div class="jh"><span class="jt">%s</span> <span class="jc">%s</span><span class="jd">%s</span></div>' % (
                html.escape(r["title"]), html.escape(r["company"]), html.escape(r["dates"])
            ))
            if r["intro"]:
                out.append("<p>%s</p>" % _inline_md_html(" ".join(r["intro"])))
            if r["bullets"]:
                out.append("<ul>" + "".join("<li>%s</li>" % _inline_md_html(b) for b in r["bullets"]) + "</ul>")
            out.append("</div>")

    if (sec.get("projects") or "").strip():
        out.append("<h2>Projects</h2><ul>")
        for raw in sec["projects"].splitlines():
            line = raw.strip()
            if not line:
                continue
            bm = re.match(r"^[-*]\s+(.+)$", line)
            out.append("<li>%s</li>" % _inline_md_html(bm.group(1) if bm else line))
        out.append("</ul>")

    if (sec.get("skills") or "").strip():
        out.append('<h2>Skills</h2><div class="skills">')
        for raw in sec["skills"].splitlines():
            line = raw.strip()
            if not line:
                continue
            bm = re.match(r"^[-*]\s+(.+)$", line)
            out.append("<p>%s</p>" % _inline_md_html(bm.group(1) if bm else line))
        out.append("</div>")

    if (sec.get("education") or "").strip():
        out.append("<h2>Education</h2>")
        for raw in sec["education"].splitlines():
            line = re.sub(r"^[-*]\s+", "", raw.strip())
            if line:
                out.append("<p>%s</p>" % _inline_md_html(line))

    if (sec.get("additional") or "").strip():
        out.append("<h2>Additional</h2>")
        for raw in sec["additional"].splitlines():
            line = re.sub(r"^[-*]\s+", "", raw.strip())
            if line:
                out.append('<p class="small">%s</p>' % _inline_md_html(line))

    out.append("</body></html>")
    return "\n".join(out)


def render_resume_txt(tailored_md):
    """Clean ATS plain-text version of a tailored Markdown CV (for paste-resume textareas)."""
    fm, body = MD.parse_frontmatter(tailored_md or "")
    lines = []
    name = str(fm.get("name") or fm.get("legal_name") or "").strip()
    if name:
        lines.append(name.upper())
    if fm.get("headline"):
        lines.append(str(fm["headline"]))
    contact = [p for p in (fm.get("location"), fm.get("email"), fm.get("phone")) if p]
    if isinstance(fm.get("links"), list):
        contact.extend(str(l) for l in fm["links"] if l)
    if contact:
        lines.append(" | ".join(contact))
    lines.append("")
    clean_body = re.sub(r"^#\s+.+\n+", "", (body or "").lstrip())
    clean_body = re.sub(r"\*\*([^*]+)\*\*", r"\1", clean_body)
    clean_body = re.sub(r"^##\s+(.+)$", lambda m: "\n" + m.group(1).upper() + "\n" + ("-" * len(m.group(1))), clean_body, flags=re.M)
    clean_body = re.sub(r"^###\s+(.+)$", r"\n\1", clean_body, flags=re.M)
    lines.append(clean_body.strip())
    return "\n".join(lines).strip() + "\n"


def tailor_cover_letter(master_text, job, profile=None, rules=None):
    """Build a tailored plain-text cover letter (.md) + ATS HTML grounded in profile + master.md."""
    master = parse_master_md(master_text)
    body = CA.cover_letter(job)
    co = CA.company_name(job)
    role = CA.role_name(job)
    today = _today_iso()
    fm = [
        "---",
        "ref: %s" % json.dumps(job.get("ref") or ""),
        "company: %s" % json.dumps(co),
        "role: %s" % json.dumps(role),
        "name: %s" % json.dumps(master["name"]),
        "email: %s" % json.dumps(master["email"]),
        "phone: %s" % json.dumps(master["phone"]),
        "location: %s" % json.dumps(master["location"]),
        "date: %s" % json.dumps(today),
        "---",
        "",
        body,
        "",
    ]
    md_text = "\n".join(fm)
    rule_hits = PR.check(body, rules or [])
    paras = [p.strip() for p in re.split(r"\n\s*\n", body) if p.strip()]
    contact = " · ".join(p for p in (master["location"], master["email"], master["phone"]) if p)
    html_text = "\n".join([
        "<!DOCTYPE html>",
        '<html lang="en"><head><meta charset="utf-8"><meta name="robots" content="noindex">',
        "<title>%s - Cover Letter - %s</title>" % (html.escape(master["name"] or "Candidate"), html.escape(co)),
        "<style>@page { size: Letter; margin: 0.75in 0.85in; } body { font-family: 'Inter', Arial, sans-serif; font-size: 10.5pt; line-height: 1.55; color: #111827; } .head { border-bottom: 1.5pt solid #0b5cad; padding-bottom: 8pt; margin-bottom: 16pt; } h1 { font-size: 18pt; margin: 0; } .c { font-size: 9pt; color: #4b5563; margin-top: 3pt; } .meta { font-size: 9.5pt; color: #4b5563; margin-bottom: 14pt; } p { margin: 0 0 10pt; }</style></head><body>",
        '<div class="head"><h1>%s</h1><div class="c">%s</div></div>' % (html.escape(master["name"] or ""), html.escape(contact)),
        '<div class="meta">%s · Re: %s at %s</div>' % (html.escape(today), html.escape(role), html.escape(co)),
    ] + ["<p>%s</p>" % html.escape(p) for p in paras] + [
        "<p>Best regards,<br><b>%s</b></p></body></html>" % html.escape(master["name"] or ""),
    ])
    return {"markdown": md_text, "text": body, "html": html_text, "rule_hits": rule_hits}


def find_browser_binary():
    """Find a local Chromium/Chrome/Brave binary for zero-dependency headless PDF rendering."""
    env_bin = os.environ.get("NJC_CHROME_BIN") or os.environ.get("CHROME_BIN")
    if env_bin and os.path.isfile(env_bin) and os.access(env_bin, os.X_OK):
        return env_bin
    candidates = [
        shutil.which("chromium"),
        shutil.which("chromium-browser"),
        shutil.which("google-chrome"),
        shutil.which("google-chrome-stable"),
        shutil.which("brave"),
        shutil.which("brave-browser"),
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        "/usr/bin/chromium",
        "/usr/bin/google-chrome",
    ]
    for c in candidates:
        if c and os.path.isfile(c) and os.access(c, os.X_OK):
            return c
    return None


def render_pdf(html_path, pdf_path, timeout=30):
    """Compile an HTML file to PDF via headless Chromium/Chrome/Brave (CPU only, --disable-gpu).

    Renders to a temp file in the destination directory and atomically replaces `pdf_path` only
    when Chrome exits 0 and writes a valid PDF, preventing stale-PDF false positives and EXDEV
    failures across NFS/local filesystems.
    """
    chrome = find_browser_binary()
    if not chrome:
        return {"ok": False, "error": "No Chromium, Chrome, or Brave binary found on PATH. Set NJC_CHROME_BIN to enable PDF output."}
    real_pdf = os.path.realpath(os.path.abspath(pdf_path))
    dest_dir = os.path.dirname(real_pdf)
    os.makedirs(dest_dir, exist_ok=True)
    url = Path(os.path.abspath(html_path)).resolve().as_uri()
    last_err = ""
    for headless_flag in ("--headless=new", "--headless"):
        fd, tmp_pdf = tempfile.mkstemp(prefix=".njc-pdf-", suffix=".pdf", dir=dest_dir)
        os.close(fd)
        try:
            os.unlink(tmp_pdf)
        except OSError:
            pass
        try:
            with tempfile.TemporaryDirectory(prefix="njc-pdf-prof-") as prof_dir:
                cmd = [
                    chrome,
                    headless_flag,
                    "--disable-gpu",
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-software-rasterizer",
                    "--no-first-run",
                    "--no-default-browser-check",
                    "--no-pdf-header-footer",
                    "--user-data-dir=" + prof_dir,
                    "--print-to-pdf=" + tmp_pdf,
                    url,
                ]
                try:
                    p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False)
                    if p.returncode == 0 and os.path.isfile(tmp_pdf) and os.path.getsize(tmp_pdf) > 512:
                        with open(tmp_pdf, "rb") as f:
                            magic = f.read(5)
                        if magic == b"%PDF-":
                            os.replace(tmp_pdf, real_pdf)
                            return {
                                "ok": True,
                                "pdf_path": os.path.abspath(pdf_path),
                                "bytes": os.path.getsize(real_pdf),
                                "engine": os.path.basename(chrome),
                            }
                    err_txt = (p.stderr or p.stdout or b"").decode("utf-8", "replace").strip()[:300]
                    last_err = err_txt or ("Chromium exited %d without writing a valid PDF" % p.returncode)
                except Exception as e:
                    last_err = str(e)
        finally:
            if os.path.exists(tmp_pdf):
                try:
                    os.unlink(tmp_pdf)
                except OSError:
                    pass
    return {"ok": False, "error": last_err or "Headless PDF render failed"}


def safe_stem(job, candidate_name=""):
    """Recruiter-friendly, path-safe base filename, e.g. Alex_Rivera_Acme_Cloud_J-001."""
    who = re.sub(r"[^A-Za-z0-9]+", "_", (candidate_name or "Resume").strip()).strip("_")[:32] or "Resume"
    co = re.sub(r"[^A-Za-z0-9]+", "_", CA.company_name(job)).strip("_")[:28] or "Role"
    ref = re.sub(r"[^A-Za-z0-9\-]+", "", str(job.get("ref") or "draft"))[:64] or "draft"
    return "%s_%s_%s" % (who, co, ref)


def _hydrate_bundle(bundle, tailored_dir):
    """Re-derive host-local file paths from filenames in `tailored_dir` so NAS bundles work on any OS/host."""
    if not isinstance(bundle, dict):
        return None
    out = dict(bundle)
    tailored_abs = os.path.abspath(tailored_dir)

    def _resolve(file_key, path_key):
        fn = out.get(file_key)
        if not fn and out.get(path_key):
            fn = os.path.basename(str(out[path_key]))
        if fn:
            fn = os.path.basename(str(fn))
            cand = os.path.join(tailored_abs, fn)
            if os.path.isfile(cand):
                out[file_key] = fn
                out[path_key] = cand
                return
        out[path_key] = None
        if file_key == "pdf_file":
            out[file_key] = None

    for fk, pk in (("md_file", "md_path"), ("txt_file", "txt_path"), ("html_file", "html_path"), ("pdf_file", "pdf_path")):
        _resolve(fk, pk)

    cl = out.get("cover_letter")
    if isinstance(cl, dict):
        cl2 = dict(cl)
        for fk, pk in (("md_file", "md_path"), ("html_file", "html_path"), ("pdf_file", "pdf_path")):
            fn = cl2.get(fk) or (os.path.basename(str(cl2[pk])) if cl2.get(pk) else None)
            if fn:
                fn = os.path.basename(str(fn))
                cand = os.path.join(tailored_abs, fn)
                if os.path.isfile(cand):
                    cl2[fk] = fn
                    cl2[pk] = cand
                    continue
            cl2[pk] = None
            if fk == "pdf_file":
                cl2[fk] = None
        out["cover_letter"] = cl2
    return out


def _strip_host_paths(bundle):
    """Persist only portable filenames in .meta.json (never host-specific absolute paths)."""
    data = {k: v for k, v in bundle.items() if k not in ("md_path", "txt_path", "html_path", "pdf_path", "markdown")}
    if isinstance(data.get("pdf_result"), dict):
        data["pdf_result"] = {k: v for k, v in data["pdf_result"].items() if k != "pdf_path"}
    if isinstance(data.get("cover_letter"), dict):
        cl = {k: v for k, v in data["cover_letter"].items() if k not in ("md_path", "html_path", "pdf_path")}
        if isinstance(cl.get("pdf_result"), dict):
            cl["pdf_result"] = {k: v for k, v in cl["pdf_result"].items() if k != "pdf_path"}
        data["cover_letter"] = cl
    return data


def role_fingerprint(job):
    fields = [str(job.get(k) or "").strip() for k in ("ref", "company", "role", "jd")]
    return hashlib.sha256(json.dumps(fields).encode()).hexdigest()


def save_tailored_bundle(
    resumes_dir,
    job,
    tailored_md,
    analysis=None,
    guard=None,
    style=None,
    render_pdf_file=True,
    cover_letter=None,
    preserve_cover_letter=True,
    edited=False,
    is_example=False,
):
    """Write .md, .txt, .html, .meta.json, and (when Chrome is present) .pdf into resumes_dir/tailored/."""
    tailored_dir = os.path.join(resumes_dir, "tailored")
    os.makedirs(tailored_dir, exist_ok=True)
    prior = load_tailored_bundle(resumes_dir, job.get("ref")) if (preserve_cover_letter and cover_letter is None) else None
    fm, _ = MD.parse_frontmatter(tailored_md)
    stem = safe_stem(job, fm.get("name") or fm.get("legal_name") or "")

    md_name = stem + ".md"
    txt_name = stem + ".txt"
    html_name = stem + ".html"
    pdf_name = stem + ".pdf"
    meta_name = stem + ".meta.json"

    md_path = os.path.join(tailored_dir, md_name)
    txt_path = os.path.join(tailored_dir, txt_name)
    html_path = os.path.join(tailored_dir, html_name)
    pdf_path = os.path.join(tailored_dir, pdf_name)
    meta_path = os.path.join(tailored_dir, meta_name)

    html_doc = render_resume_html(tailored_md, style=style)
    txt_doc = render_resume_txt(tailored_md)
    UMD.write_atomic(md_path, tailored_md)
    UMD.write_atomic(txt_path, txt_doc)
    UMD.write_atomic(html_path, html_doc)

    pdf_res = render_pdf(html_path, pdf_path) if render_pdf_file else {"ok": False, "skipped": True}
    bundle = {
        "ref": job.get("ref"),
        "role_fingerprint": role_fingerprint(job),
        "edited": edited,
        "is_example": is_example,
        "stem": stem,
        "md_file": md_name,
        "txt_file": txt_name,
        "html_file": html_name,
        "pdf_file": pdf_name if pdf_res.get("ok") else None,
        "md_path": md_path,
        "txt_path": txt_path,
        "html_path": html_path,
        "pdf_path": pdf_path if pdf_res.get("ok") else None,
        "pdf_result": pdf_res,
        "analysis": analysis or {},
        "guard": guard or {"ok": True, "issues": []},
        "style": style or fm.get("style") or "clean-blue",
        "updated_at": _now_iso(),
    }

    if cover_letter:
        cl_stem = stem + "_CoverLetter"
        cl_md = os.path.join(tailored_dir, cl_stem + ".md")
        cl_html = os.path.join(tailored_dir, cl_stem + ".html")
        cl_pdf = os.path.join(tailored_dir, cl_stem + ".pdf")
        UMD.write_atomic(cl_md, cover_letter["markdown"])
        UMD.write_atomic(cl_html, cover_letter["html"])
        cl_pdf_res = render_pdf(cl_html, cl_pdf) if render_pdf_file else {"ok": False, "skipped": True}
        bundle["cover_letter"] = {
            "md_file": cl_stem + ".md",
            "html_file": cl_stem + ".html",
            "pdf_file": (cl_stem + ".pdf") if cl_pdf_res.get("ok") else None,
            "md_path": cl_md,
            "html_path": cl_html,
            "pdf_path": cl_pdf if cl_pdf_res.get("ok") else None,
            "pdf_result": cl_pdf_res,
            "text": cover_letter["text"],
            "rule_hits": cover_letter.get("rule_hits") or [],
        }
    elif (prior and prior.get("role_fingerprint") == bundle["role_fingerprint"]
          and isinstance(prior.get("cover_letter"), dict)):
        bundle["cover_letter"] = prior["cover_letter"]

    UMD.write_atomic(meta_path, json.dumps(_strip_host_paths(bundle), indent=2) + "\n")
    return _hydrate_bundle(bundle, tailored_dir)


@lru_cache(maxsize=512)
def _read_metadata(path, mtime_ns, inode, size):
    # Atomic replacements change the inode even when timestamps have low precision.
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def bundle_index(resumes_dir, ref=None):
    """Read the newest metadata per role, never a stray PDF left by a previous build."""
    folder = os.path.join(resumes_dir, "tailored")
    newest, files = {}, set()
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                name = entry.name
                if name.startswith("."):
                    continue
                if name.endswith(".pdf") and entry.is_file():
                    files.add(name)
                elif name.endswith(".meta.json"):
                    key = name[:-len(".meta.json")].rsplit("_", 1)[-1]
                    if ref and key != ref:
                        continue
                    st = entry.stat()
                    candidate = (st.st_mtime_ns, entry.path, st.st_ino, st.st_size)
                    if key not in newest or candidate > newest[key]:
                        newest[key] = candidate
    except OSError:
        return {}
    out = {}
    for key, (stamp, path, inode, size) in newest.items():
        try:
            raw = _read_metadata(path, stamp, inode, size)
        except (OSError, ValueError):
            continue
        if not isinstance(raw, dict) or raw.get("ref") != key:
            continue
        bundle = dict(raw)
        if isinstance(raw.get("cover_letter"), dict):
            bundle["cover_letter"] = dict(raw["cover_letter"])
        for part in (bundle, bundle.get("cover_letter") or {}):
            filename = os.path.basename(str(part.get("pdf_file") or part.get("pdf_path") or ""))
            part["pdf_file"] = filename if filename in files else None
            part.pop("pdf_path", None)
        out[key] = bundle
    return out


def load_tailored_bundle(resumes_dir, ref):
    """Load the same bundle selected by queue triage, with local paths and editable text."""
    if not ref:
        return None
    raw = bundle_index(resumes_dir, ref).get(ref)
    bundle = _hydrate_bundle(raw, os.path.join(resumes_dir, "tailored"))
    if bundle and bundle.get("md_path"):
        with open(bundle["md_path"], encoding="utf-8") as f:
            bundle["markdown"] = f.read()
    return bundle


def find_default_resume(resumes_dir, filename):
    """Locate a configured default resume PDF inside resumes_dir (or its parent Jobs folder), safely."""
    fn = os.path.basename(str(filename or "").strip())
    if not fn or not SAFE_FILENAME_RE.match(fn):
        return None
    roots = [resumes_dir]
    parent = os.path.dirname(os.path.abspath(resumes_dir))
    if parent and parent != os.path.abspath(resumes_dir):
        roots.append(parent)
    for r in roots:
        base = os.path.realpath(r)
        cand = os.path.realpath(os.path.join(base, fn))
        if cand.startswith(base + os.sep) and os.path.isfile(cand):
            return cand
    return None


def reveal_label(platform=None):
    """OS-appropriate button label for revealing a tailored CV file."""
    plat = platform or sys.platform
    if plat == "darwin":
        return "Show in Finder"
    if plat == "win32":
        return "Show in Explorer"
    return "Show in folder"


def reveal_in_file_manager(path, platform=None, timeout=5):
    """Open the OS file manager with `path` highlighted/selected.

    Stdlib only. Respects NJC_NO_REVEAL=1 (useful in headless CI/tests).
    - macOS:  `open -R <path>` opens Finder with the file highlighted (no TCC AppleEvent prompt).
    - Windows: `explorer /select,<path>`.
    - Linux:  FreeDesktop FileManager1.ShowItems via dbus-send, falling back to xdg-open on parent dir.
    """
    abs_path = os.path.realpath(str(path or ""))
    if not abs_path or not os.path.isfile(abs_path):
        return {"ok": False, "error": "File does not exist on disk", "path": abs_path}
    if os.environ.get("NJC_NO_REVEAL") == "1":
        return {"ok": False, "skipped": True, "error": "Reveal disabled by NJC_NO_REVEAL=1", "path": abs_path}

    plat = platform or sys.platform
    label = reveal_label(plat)
    try:
        if plat == "darwin":
            open_bin = shutil.which("open") or "/usr/bin/open"
            if not os.path.isfile(open_bin):
                return {"ok": False, "error": "macOS 'open' command not found", "path": abs_path, "label": label}
            p = subprocess.run([open_bin, "-R", abs_path], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False)
            if p.returncode == 0:
                return {"ok": True, "path": abs_path, "file": os.path.basename(abs_path), "engine": "Finder", "label": label}
            err = (p.stderr or p.stdout or b"").decode("utf-8", "replace").strip()[:240]
            return {"ok": False, "error": err or ("open -R exited %d" % p.returncode), "path": abs_path, "label": label}

        if plat == "win32":
            subprocess.Popen(["explorer", "/select," + os.path.normpath(abs_path)])
            return {"ok": True, "path": abs_path, "file": os.path.basename(abs_path), "engine": "Explorer", "label": label}

        # Linux / BSD desktop
        if not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
            return {"ok": False, "error": "No desktop display (DISPLAY/WAYLAND_DISPLAY unset)", "path": abs_path, "label": label}
        dbus_bin = shutil.which("dbus-send")
        if dbus_bin:
            uri = "file://" + _url_quote(abs_path, safe="/:@-._~")
            p = subprocess.run(
                [
                    dbus_bin, "--session", "--dest=org.freedesktop.FileManager1", "--type=method_call",
                    "/org/freedesktop/FileManager1", "org.freedesktop.FileManager1.ShowItems",
                    "array:string:" + uri, "string:",
                ],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False,
            )
            if p.returncode == 0:
                return {"ok": True, "path": abs_path, "file": os.path.basename(abs_path), "engine": "FileManager1", "label": label}
        xdg = shutil.which("xdg-open")
        if xdg:
            subprocess.Popen([xdg, os.path.dirname(abs_path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return {"ok": True, "path": abs_path, "file": os.path.basename(abs_path), "engine": "xdg-open", "label": label}
        return {"ok": False, "error": "No file manager launcher (dbus-send/xdg-open) found", "path": abs_path, "label": label}
    except Exception as e:
        return {"ok": False, "error": str(e), "path": abs_path, "label": label}


def list_tailored(resumes_dir):
    """List every tailored CV bundle under resumes_dir/tailored/ (ignoring AppleDouble dotfiles)."""
    tailored_dir = os.path.join(resumes_dir, "tailored")
    if not os.path.isdir(tailored_dir):
        return []
    by_ref = {}
    for n in sorted(os.listdir(tailored_dir)):
        if n.startswith(".") or not n.endswith(".meta.json"):
            continue
        try:
            with open(os.path.join(tailored_dir, n), encoding="utf-8") as f:
                raw = json.load(f)
        except Exception:
            continue
        bundle = _hydrate_bundle(raw, tailored_dir)
        if not bundle:
            continue
        ref = bundle.get("ref") or n
        prev = by_ref.get(ref)
        if prev is None or (bundle.get("updated_at") or "") >= (prev.get("updated_at") or ""):
            by_ref[ref] = bundle
    out = list(by_ref.values())
    out.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
    return out
