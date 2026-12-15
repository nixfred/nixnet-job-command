#!/usr/bin/env python3
"""Plain-text candidate dossier (user.md) for NixNet Job Command.

A single Markdown file that holds the candidate's identity, target fit, standing
rules ("never say" phrases), confirmed screening answers, and core proofs. Agents
can read and update it like any text file, and the app syncs it with profile.json
and the settings table so forms never ask the same confirmed question twice.

Pure functions and the standard library only.
"""
from __future__ import annotations

import datetime
import json
import os
import re
import tempfile

import markdown as MD
import onepassword as OP
import profile_rules as PR


IDENTITY_KEYS = [
    ("name", "Preferred name"),
    ("legal_name", "Full legal name"),
    ("first_name", "First name"),
    ("last_name", "Last name"),
    ("preferred_name", "Preferred first name"),
    ("email", "Email"),
    ("phone", "Phone"),
    ("location", "Location"),
    ("address", "Address"),
    ("city", "City"),
    ("state", "State"),
    ("zip", "ZIP"),
    ("country", "Country"),
    ("job_title", "Job title"),
    ("linkedin", "LinkedIn"),
    ("github", "GitHub"),
    ("portfolio", "Portfolio"),
    ("website", "Website"),
]


def _scalar(v):
    if v is None or v == "":
        return ""
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return str(v)
    return json.dumps(str(v), ensure_ascii=False)


def _cell(text):
    return " ".join(str(text or "").replace("|", "/").split())


def _extract_identity_map(profile, identity_setting):
    """Build a normalized dict of identity fields from settings.identity + profile.json."""
    out = {}
    prof = profile or {}
    if prof.get("display_name"):
        out["name"] = str(prof["display_name"]).strip()
    if prof.get("legal_name"):
        out["legal_name"] = str(prof["legal_name"]).strip()
    if prof.get("location"):
        out["location"] = str(prof["location"]).strip()
    if prof.get("default_resume"):
        out["default_resume"] = str(prof["default_resume"]).strip()

    ident = identity_setting if isinstance(identity_setting, dict) else prof.get("identity")
    extra_fields = []
    if isinstance(ident, dict):
        label_map = {
            "full name": "legal_name",
            "full legal name": "legal_name",
            "legal name": "legal_name",
            "first name": "first_name",
            "middle name / initial": "middle_name",
            "last name": "last_name",
            "suffix": "suffix",
            "preferred name": "preferred_name",
            "preferred first name": "preferred_name",
            "email": "email",
            "phone": "phone",
            "address": "address",
            "street address": "address",
            "city": "city",
            "state": "state",
            "zip": "zip",
            "postal code": "zip",
            "country": "country",
            "location": "location",
            "job title": "job_title",
            "website": "website",
            "portfolio": "portfolio",
            "linkedin": "linkedin",
            "github": "github",
        }
        for f in ident.get("fields") or []:
            if not isinstance(f, dict) or OP.is_secret_field(f):
                continue
            lab = str(f.get("label") or "").strip()
            val = str(f.get("value") or "").strip()
            sec = str(f.get("section") or "").strip()
            if not lab or not val:
                continue
            key = label_map.get(lab.lower())
            if key and not out.get(key):
                out[key] = val
            else:
                extra_fields.append((lab, val, sec))
    if not out.get("name"):
        if out.get("preferred_name") and out.get("last_name"):
            out["name"] = "%s %s" % (out["preferred_name"], out["last_name"])
        elif out.get("legal_name"):
            out["name"] = out["legal_name"]
    return out, extra_fields


def export_user_md(profile=None, rules=None, facts=None, identity=None, fit=None, updated_at=None):
    """Render the candidate's living user.md Markdown dossier."""
    prof = profile or {}
    id_map, extra_fields = _extract_identity_map(prof, identity)
    fit = fit if isinstance(fit, dict) else (prof.get("fit") if isinstance(prof.get("fit"), dict) else {})
    rules = list(rules or [])
    facts = list(facts or [])
    ts = updated_at or datetime.date.today().isoformat()

    lines = ["---"]
    fm_order = [
        "name", "legal_name", "preferred_name", "first_name", "last_name", "suffix",
        "email", "phone", "location", "address", "city", "state", "zip", "country",
        "job_title", "linkedin", "github", "portfolio", "website", "default_resume",
    ]
    for k in fm_order:
        if id_map.get(k):
            lines.append("%s: %s" % (k, _scalar(id_map[k])))
    lines.append("updated_at: %s" % _scalar(ts))
    lines += ["---", "", "# Candidate Dossier: %s" % (id_map.get("name") or id_map.get("legal_name") or "Candidate"), ""]

    # Target fit
    lines += ["## Target Fit", ""]
    if fit.get("min_base_pay") not in (None, ""):
        lines.append("- **Minimum base pay:** %s" % fit.get("min_base_pay"))
    locs = fit.get("locations") or []
    if locs:
        lines.append("- **Locations:** %s" % ", ".join(str(x) for x in locs))
    kinds = fit.get("kinds") or []
    if kinds:
        lines.append("- **Target roles:** %s" % ", ".join(str(x) for x in kinds))
    if fit.get("notes"):
        lines.append("- **Notes:** %s" % str(fit.get("notes")).strip())
    if lines[-1] == "":
        lines.append("- *(Set target locations, minimum pay, and role kinds here or in config.toml.)*")
    lines.append("")

    # Standing rules
    lines += ["## Standing Rules", ""]
    if rules:
        for r in rules:
            rule_txt = str(r.get("rule") or "").strip()
            never = r.get("never_say") or []
            suffix = (" [never_say: %s]" % ", ".join(never)) if never else ""
            if rule_txt:
                lines.append("- %s%s" % (rule_txt, suffix))
    else:
        lines.append("- *(Add standing rules here, e.g. 'Use verified titles only [never_say: CTO]')*")
    lines.append("")

    # Confirmed facts table
    lines += [
        "## Confirmed Facts",
        "",
        "| Question | Answer | Confirmed | Note |",
        "| --- | --- | --- | --- |",
    ]
    for f in facts:
        q = _cell(f.get("q"))
        a = _cell(f.get("a"))
        c = _cell(f.get("confirmed"))
        n = _cell(f.get("note"))
        if q and a and not OP.is_secret_label(q) and not OP.is_secret_value(a):
            lines.append("| %s | %s | %s | %s |" % (q, a, c, n))
    lines.append("")

    # Extra identity fields (application answers / custom links, excluding voluntary EEO blanks)
    non_eeo = [(l, v, s) for (l, v, s) in extra_fields if "eeo" not in s.lower() and "eeo" not in l.lower()]
    if non_eeo:
        lines += ["## Additional Identity & Links", ""]
        for lab, val, sec in non_eeo:
            tag = " (%s)" % sec if sec else ""
            lines.append("- **%s%s:** %s" % (lab, tag, val))
        lines.append("")

    # Core pitch & proofs (reference for agents writing custom answers or tailoring CVs)
    lines += ["## Pitch & Core Proofs", ""]
    if prof.get("headline"):
        lines.append("- **Headline:** %s" % str(prof["headline"]).strip())
    if prof.get("why_looking"):
        lines.append("- **Why looking:** %s" % str(prof["why_looking"]).strip())
    if prof.get("proud_project"):
        lines.append("- **Proud project:** %s" % str(prof["proud_project"]).strip())
    proofs = prof.get("proofs") if isinstance(prof.get("proofs"), dict) else {}
    for pk, pv in proofs.items():
        if str(pv or "").strip():
            lines.append("- **Proof (%s):** %s" % (pk, str(pv).strip()))
    lines.append("")
    return "\n".join(lines)


def _split_md_row(line):
    line = line.strip()
    if not line.startswith("|"):
        return None
    parts = [p.strip() for p in line.strip("|").split("|")]
    return parts


def parse_user_md(text):
    """Parse user.md back into structured {identity, fit, rules, facts}."""
    fm, body = MD.parse_frontmatter(text or "")
    sec = MD.split_sections(body)

    identity = {}
    for k, v in fm.items():
        if isinstance(v, str) and v.strip():
            identity[k] = v.strip()

    # Standing rules
    rules = []
    for raw in (sec.get("standing rules") or "").splitlines():
        line = raw.strip()
        if not re.match(r"^[-*]\s+", line):
            continue
        item = re.sub(r"^[-*]\s+", "", line).strip()
        if not item or item.startswith("*("):
            continue
        never = []
        m = re.search(r"\[never_say:\s*([^\]]+)\]\s*$", item, re.I)
        if m:
            never = [p.strip() for p in m.group(1).split(",") if p.strip()]
            item = item[:m.start()].strip()
        cleaned = PR.clean_rule({"rule": item, "never_say": never}, source="user.md")
        if cleaned:
            cleaned.pop("source", None)
            rules.append(cleaned)

    # Confirmed facts table
    facts = []
    table_lines = [l for l in (sec.get("confirmed facts") or "").splitlines() if l.strip().startswith("|")]
    for raw in table_lines:
        cols = _split_md_row(raw)
        if not cols or len(cols) < 2:
            continue
        if cols[0].lower() in ("question", "---") or all(set(c) <= set("-: ") for c in cols):
            continue
        q = cols[0].strip()
        a = cols[1].strip()
        conf = cols[2].strip() if len(cols) > 2 else ""
        note = cols[3].strip() if len(cols) > 3 else ""
        cleaned = PR.clean_fact({"q": q, "a": a, "confirmed": conf, "note": note}, source="user.md")
        if cleaned and not OP.is_secret_label(cleaned.get("q")) and not OP.is_secret_value(cleaned.get("a")):
            cleaned.pop("source", None)
            facts.append(cleaned)

    # Target fit
    fit = {}
    for raw in (sec.get("target fit") or "").splitlines():
        m = re.match(r"^[-*]\s+\*\*([^*]+)\*\*\s*(.+)$", raw.strip())
        if not m:
            continue
        key = m.group(1).strip().rstrip(":").lower()
        val = m.group(2).strip().lstrip(":").strip()
        if not val or val.startswith("*("):
            continue
        if "minimum base pay" in key or "min_base_pay" in key:
            digits = re.sub(r"[^0-9]", "", val)
            if digits:
                fit["min_base_pay"] = int(digits)
        elif "location" in key:
            fit["locations"] = [x.strip() for x in val.split(",") if x.strip()]
        elif "target role" in key or "kind" in key:
            fit["kinds"] = [x.strip() for x in val.split(",") if x.strip()]
        elif "note" in key:
            fit["notes"] = val

    return {"identity": identity, "fit": fit, "rules": rules, "facts": facts}


def write_atomic(path, text):
    """Write UTF-8 text atomically on the target's real filesystem without breaking symlinks or racing threads."""
    real = os.path.realpath(path)
    parent = os.path.dirname(real)
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".njc-tmp-", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, real)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return path
