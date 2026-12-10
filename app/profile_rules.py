#!/usr/bin/env python3
"""Profile rules and confirmed facts for NixNet Job Command.

Two short lists that sit beside the profile and tell a person or an agent what
may be said in an application:

  rules  Standing instructions, each with optional phrases that must never
         appear ("Use the title Lead Developer for the Acme role", never say
         "CTO"). Anything written for a form is checked against the phrases.
  facts  Short answers the candidate has confirmed, with the date they were
         confirmed ("Notice period" -> "Two weeks", confirmed 2026-01-05).
         An agent uses these instead of guessing, and asks when one is missing.

Both come from two places and are read as one list: profile.json ("rules",
"facts"), which is the file you edit by hand, and the app's settings table
(profile_rules, profile_facts), which is what the UI and the API write.

Pure functions: nothing here touches the database or the network.
"""
import datetime
import re

RULES_KEY = "profile_rules"
FACTS_KEY = "profile_facts"
MAX_TEXT = 2000


def _text(v, limit=MAX_TEXT):
    return str(v if v is not None else "").strip()[:limit]


def _day(v):
    try:
        return datetime.date.fromisoformat(str(v)[:10]).isoformat()
    except (TypeError, ValueError):
        return ""


def clean_rule(r, source="app"):
    """{"rule", "never_say": [...], "added", "source"} from a string or a dict. None when there is nothing to keep."""
    if isinstance(r, str):
        r = {"rule": r}
    if not isinstance(r, dict):
        return None
    phrases = r.get("never_say") or []
    if isinstance(phrases, str):
        phrases = [p for p in phrases.split(",")]
    seen, never = set(), []
    for p in phrases if isinstance(phrases, list) else []:
        p = _text(p, 200)
        if p and p.lower() not in seen:
            seen.add(p.lower())
            never.append(p)
    rule = _text(r.get("rule") or r.get("text"))
    if not rule and not never:
        return None
    if not rule:
        rule = "Never say: " + ", ".join(never)
    return {"rule": rule, "never_say": never, "added": _day(r.get("added")), "source": source}


def clean_fact(f, source="app"):
    """{"q", "a", "confirmed", "note", "source"} from a dict. None when the question or the answer is missing."""
    if not isinstance(f, dict):
        return None
    q = _text(f.get("q") or f.get("question") or f.get("topic"), 300)
    a = _text(f.get("a") if f.get("a") is not None else f.get("answer"))
    if not q or not a:
        return None
    return {"q": q, "a": a, "confirmed": _day(f.get("confirmed")), "note": _text(f.get("note"), 500), "source": source}


def rules_from(profile, stored):
    """The profile.json rules, then the ones kept by the app."""
    out = []
    for source, items in (("profile.json", (profile or {}).get("rules")), ("app", stored)):
        for r in items if isinstance(items, list) else []:
            c = clean_rule(r, source)
            if c:
                out.append(c)
    return out


def facts_from(profile, stored):
    """Confirmed facts. One kept by the app replaces a profile.json fact with the same question: it is the newer answer."""
    out, at = [], {}
    for source, items in (("profile.json", (profile or {}).get("facts")), ("app", stored)):
        for f in items if isinstance(items, list) else []:
            c = clean_fact(f, source)
            if not c:
                continue
            key = c["q"].lower()
            if key in at:
                out[at[key]] = c
            else:
                at[key] = len(out)
                out.append(c)
    return out


def upsert_fact(stored, fact):
    """Add a fact to the stored list, or replace the one with the same question. Returns the new list."""
    c = clean_fact(fact)
    if not c:
        raise ValueError('expected {"q": "the question", "a": "the confirmed answer", "confirmed": "YYYY-MM-DD"}')
    keep = [f for f in (stored if isinstance(stored, list) else [])
            if isinstance(f, dict) and _text(f.get("q") or f.get("question") or f.get("topic"), 300).lower() != c["q"].lower()]
    c.pop("source")
    return keep + [c]


def add_rule(stored, rule):
    """Add a rule to the stored list, or merge new never_say phrases when the same rule already exists."""
    c = clean_rule(rule)
    if not c:
        raise ValueError('expected {"rule": "the instruction", "never_say": ["phrase", ...]}')
    c.pop("source")
    keep = []
    merged = False
    for raw in (stored if isinstance(stored, list) else []):
        cleaned = clean_rule(raw)
        if not cleaned:
            continue
        cleaned.pop("source", None)
        if cleaned["rule"].lower() == c["rule"].lower():
            seen = {p.lower() for p in cleaned["never_say"]}
            for p in c["never_say"]:
                if p.lower() not in seen:
                    seen.add(p.lower())
                    cleaned["never_say"].append(p)
            if not cleaned.get("added") and c.get("added"):
                cleaned["added"] = c["added"]
            merged = True
        keep.append(cleaned)
    if merged:
        return keep
    return keep + [c]


def _phrase_re(phrase):
    """Match the phrase as whole words, in any letter case, with any whitespace between its words."""
    words = [re.escape(w) for w in phrase.split()]
    if not words:
        return None
    body = r"\s+".join(words)
    left = r"(?<![A-Za-z0-9])" if phrase[:1].isalnum() else ""
    right = r"(?![A-Za-z0-9])" if phrase[-1:].isalnum() else ""
    return re.compile(left + body + right, re.I)


def check(text, rules):
    """Phrases from the rules that appear in the text: [{"phrase", "rule", "found"}]. Empty means the text is clear."""
    hits, seen = [], set()
    t = str(text or "")
    for r in rules or []:
        for phrase in r.get("never_say") or []:
            rx = _phrase_re(phrase)
            m = rx.search(t) if rx else None
            if m and phrase.lower() not in seen:
                seen.add(phrase.lower())
                hits.append({"phrase": phrase, "rule": r.get("rule") or "", "found": m.group(0)})
    return hits


def flag_answers(items, rules):
    """Mark generated answers that contain a phrase the rules forbid, so a person reads them before pasting."""
    if not rules:
        return items
    for it in items or []:
        if not isinstance(it, dict):
            continue
        hits = check(it.get("a"), rules)
        if hits:
            it["needs_review"] = True
            said = ", ".join('"%s"' % h["phrase"] for h in hits)
            note = "Your profile rules say not to use %s. Reword this before you paste it." % said
            it["note"] = (it["note"] + " " + note) if it.get("note") else note
    return items
