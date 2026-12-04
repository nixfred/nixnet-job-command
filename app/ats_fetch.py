#!/usr/bin/env python3
"""Official public ATS job-board API fetcher for NixNet Job Command.

Reads live posting status, full job descriptions, and exact application form
question schemas from documented public JSON endpoints for:
  - Greenhouse (boards-api.greenhouse.io/v1/boards/<slug>/jobs/<id>?questions=true)
  - Ashby      (api.ashbyhq.com/posting-api/job-board/<slug>?includeCompensation=true)
  - Lever      (api.lever.co/v0/postings/<slug>/<id>)

Only connects to those exact official ATS API hosts (no arbitrary URL fetch,
no scraping bypasses, no bot-check workarounds). Stdlib only (Python 3.9+).
"""
from __future__ import annotations

import html
import json
import re
import urllib.error
import urllib.request
from urllib.parse import parse_qs, quote, urlparse

USER_AGENT = "NixNetJobCommand/0.6 (+https://github.com/nixfred/nixnet-job-command)"
SAFE_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,96}$")
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-]{0,96}$")


def strip_html(raw):
    """Turn ATS HTML descriptions into readable plain text."""
    if not raw:
        return ""
    s = html.unescape(str(raw))
    # Greenhouse sometimes double-encodes HTML entities inside JSON.
    if "&lt;" in s and "&gt;" in s:
        s = html.unescape(s)
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>", "\n", s)
    s = re.sub(r"(?i)<li[^>]*>", "- ", s)
    s = re.sub(r"(?s)<(script|style)[^>]*>.*?</\1>", "", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    lines = [re.sub(r"[ \t]+", " ", l).strip() for l in s.splitlines()]
    out = []
    for l in lines:
        if l:
            out.append(l)
        elif out and out[-1] != "":
            out.append("")
    return "\n".join(out).strip()


def _slug_candidates(host, company=None):
    """Guess Greenhouse board token candidates from a custom careers domain or company name."""
    cands = []
    parts = [p for p in (host or "").lower().split(".") if p and p not in ("www", "careers", "jobs", "apply", "com", "io", "ai", "dev", "co", "org", "net")]
    for p in parts:
        cleaned = re.sub(r"[^a-z0-9]", "", p)
        if cleaned and cleaned not in cands:
            cands.append(cleaned)
    if company:
        base = company.split(" (")[0].strip().lower()
        for v in (re.sub(r"[^a-z0-9]", "", base), re.sub(r"[^a-z0-9]+", "-", base).strip("-")):
            if v and v not in cands:
                cands.append(v)
    return [c for c in cands if SAFE_SLUG.match(c)]


def parse_ats_url(url, company=None):
    """Identify supported ATS and extract (ats, board_slugs, job_id), or None."""
    u = urlparse(str(url or "").strip())
    host = (u.hostname or "").lower()
    path = u.path.strip("/")
    qs = parse_qs(u.query)

    # Greenhouse hosted boards
    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io"):
        m = re.match(r"^([^/]+)/jobs/(\d+)", path)
        if m and SAFE_SLUG.match(m.group(1)):
            return {"ats": "Greenhouse", "slugs": [m.group(1)], "job_id": m.group(2)}
        if qs.get("for") and qs.get("token"):
            slug, jid = qs["for"][0], qs["token"][0]
            if SAFE_SLUG.match(slug) and jid.isdigit():
                return {"ats": "Greenhouse", "slugs": [slug], "job_id": jid}

    # Custom company career site embedding Greenhouse (?gh_jid=...)
    if qs.get("gh_jid") and qs["gh_jid"][0].isdigit():
        cands = _slug_candidates(host, company)
        if cands:
            return {"ats": "Greenhouse", "slugs": cands, "job_id": qs["gh_jid"][0]}

    # Ashby hosted boards: https://jobs.ashbyhq.com/<board>/<uuid>[/application]
    if host == "jobs.ashbyhq.com":
        segs = [s for s in path.split("/") if s]
        if len(segs) >= 2 and SAFE_SLUG.match(segs[0]) and SAFE_ID.match(segs[1]):
            return {"ats": "Ashby", "slugs": [segs[0]], "job_id": segs[1]}

    # Lever hosted boards: https://jobs.lever.co/<board>/<uuid>[/apply]
    if host in ("jobs.lever.co", "jobs.eu.lever.co"):
        segs = [s for s in path.split("/") if s]
        if len(segs) >= 2 and SAFE_SLUG.match(segs[0]) and SAFE_ID.match(segs[1]):
            return {"ats": "Lever", "slugs": [segs[0]], "job_id": segs[1]}

    return None


def _get_json(api_url, timeout=15):
    req = urllib.request.Request(api_url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        return e.code, None
    except Exception as e:
        return 0, {"error": str(e)}


def _normalize_gh_questions(raw_qs):
    """Turn Greenhouse's questions[] array into JCC's form question schema."""
    out = []
    for q in raw_qs or []:
        if not isinstance(q, dict):
            continue
        label = re.sub(r"\s+", " ", str(q.get("label") or "")).strip()
        required = bool(q.get("required"))
        fields = q.get("fields") or []
        if not fields:
            if label:
                out.append({"label": label, "name": "", "type": "text", "required": required, "options": []})
            continue
        # Prefer file field over textarea companion on Resume/Cover Letter so upload is primary.
        primary = fields[0]
        for f in fields:
            if f.get("type") == "input_file":
                primary = f
                break
        ftype = str(primary.get("type") or "text")
        opts = []
        for v in primary.get("values") or []:
            if isinstance(v, dict) and v.get("label") is not None:
                opts.append({"label": str(v["label"]).strip(), "value": str(v.get("value") if v.get("value") is not None else v["label"])})
        out.append({
            "label": label or str(primary.get("name") or ""),
            "name": str(primary.get("name") or ""),
            "type": ftype,
            "required": required,
            "options": opts,
            "all_fields": [{"name": f.get("name"), "type": f.get("type")} for f in fields if isinstance(f, dict)],
        })
    return out


def fetch_greenhouse(slugs, job_id, timeout=15):
    saw_404 = False
    last_err = ""
    for slug in slugs:
        api_url = "https://boards-api.greenhouse.io/v1/boards/%s/jobs/%s?questions=true" % (quote(slug, safe=""), quote(str(job_id), safe=""))
        code, data = _get_json(api_url, timeout=timeout)
        if code == 200 and isinstance(data, dict) and data.get("id"):
            loc = data.get("location")
            loc_name = loc.get("name") if isinstance(loc, dict) else (str(loc) if loc else "")
            jd = strip_html(data.get("content") or "")
            questions = _normalize_gh_questions(data.get("questions"))
            return {
                "supported": True,
                "ats": "Greenhouse",
                "board": slug,
                "live": True,
                "title": str(data.get("title") or "").strip(),
                "location": str(loc_name or "").strip(),
                "updated_at": str(data.get("updated_at") or "")[:10],
                "apply_url": str(data.get("absolute_url") or "").strip(),
                "jd": jd,
                "questions": questions,
                "api_url": api_url,
            }
        if code == 404:
            saw_404 = True
        elif isinstance(data, dict) and data.get("error"):
            last_err = data["error"]
    if saw_404:
        return {
            "supported": True,
            "ats": "Greenhouse",
            "live": False,
            "closed_reason": "Posting returned 404 on Greenhouse public job board API",
        }
    return {"supported": True, "ats": "Greenhouse", "live": None, "error": last_err or "Greenhouse API request failed"}


def fetch_ashby(slug, job_id, timeout=15):
    api_url = "https://api.ashbyhq.com/posting-api/job-board/%s?includeCompensation=true" % quote(slug, safe="")
    code, data = _get_json(api_url, timeout=timeout)
    if code == 404:
        return {"supported": True, "ats": "Ashby", "board": slug, "live": False, "closed_reason": "Job board returned 404 on Ashby public API"}
    if code != 200 or not isinstance(data, dict):
        err = data.get("error") if isinstance(data, dict) else ("HTTP %s" % code)
        return {"supported": True, "ats": "Ashby", "board": slug, "live": None, "error": str(err)}
    jobs = data.get("jobs") or []
    match = None
    for j in jobs:
        if isinstance(j, dict) and (str(j.get("id") or "") == str(job_id) or str(job_id) in str(j.get("jobUrl") or "")):
            match = j
            break
    if not match:
        return {
            "supported": True,
            "ats": "Ashby",
            "board": slug,
            "live": False,
            "closed_reason": "Posting is no longer listed on Ashby job board (%d active roles checked)" % len(jobs),
        }
    comp = ""
    cobj = match.get("compensation")
    if isinstance(cobj, dict):
        comp = str(cobj.get("compensationTierSummary") or cobj.get("scrapeableCompensationSalarySummary") or "").strip()
    remote = "Remote" if match.get("isRemote") else str(match.get("workplaceType") or "").strip()
    jd = str(match.get("descriptionPlain") or "").strip() or strip_html(match.get("descriptionHtml") or "")
    apply_url = str(match.get("applyUrl") or "").strip() or ("https://jobs.ashbyhq.com/%s/%s/application" % (slug, job_id))
    return {
        "supported": True,
        "ats": "Ashby",
        "board": slug,
        "live": True,
        "title": str(match.get("title") or "").strip(),
        "location": str(match.get("location") or "").strip(),
        "remote": remote,
        "employment_type": str(match.get("employmentType") or "").strip(),
        "comp": comp,
        "posted": str(match.get("publishedAt") or "")[:10],
        "apply_url": apply_url,
        "jd": jd,
        "questions": [],
        "api_url": api_url,
    }


def fetch_lever(slug, job_id, timeout=15):
    api_url = "https://api.lever.co/v0/postings/%s/%s" % (quote(slug, safe=""), quote(str(job_id), safe=""))
    code, data = _get_json(api_url, timeout=timeout)
    if code == 404:
        return {"supported": True, "ats": "Lever", "board": slug, "live": False, "closed_reason": "Posting returned 404 on Lever public API"}
    if code != 200 or not isinstance(data, dict):
        err = data.get("error") if isinstance(data, dict) else ("HTTP %s" % code)
        return {"supported": True, "ats": "Lever", "board": slug, "live": None, "error": str(err)}
    cats = data.get("categories") or {}
    parts = [str(data.get("descriptionPlain") or "").strip()]
    for lst in data.get("lists") or []:
        if isinstance(lst, dict):
            if lst.get("text"):
                parts.append("\n" + str(lst["text"]).strip())
            if lst.get("content"):
                parts.append(strip_html(lst["content"]))
    if data.get("additionalPlain"):
        parts.append("\n" + str(data["additionalPlain"]).strip())
    jd = "\n\n".join(p for p in parts if p).strip()
    return {
        "supported": True,
        "ats": "Lever",
        "board": slug,
        "live": True,
        "title": str(data.get("text") or "").strip(),
        "location": str(cats.get("location") or "").strip(),
        "remote": str(data.get("workplaceType") or "").strip(),
        "employment_type": str(cats.get("commitment") or "").strip(),
        "apply_url": str(data.get("applyUrl") or "").strip(),
        "jd": jd,
        "questions": [],
        "api_url": api_url,
    }


def fetch_posting(url, company=None, timeout=15):
    """Fetch live posting data from official public ATS APIs (Greenhouse, Ashby, Lever)."""
    info = parse_ats_url(url, company=company)
    if not info:
        return {
            "supported": False,
            "ats": None,
            "live": None,
            "reason": "URL is not a Greenhouse, Ashby, or Lever public job board link; inspect in the candidate's signed-in browser.",
        }
    if info["ats"] == "Greenhouse":
        return fetch_greenhouse(info["slugs"], info["job_id"], timeout=timeout)
    if info["ats"] == "Ashby":
        return fetch_ashby(info["slugs"][0], info["job_id"], timeout=timeout)
    if info["ats"] == "Lever":
        return fetch_lever(info["slugs"][0], info["job_id"], timeout=timeout)
    return {"supported": False, "ats": None, "live": None, "reason": "Unsupported ATS"}
