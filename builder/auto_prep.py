#!/usr/bin/env python3
"""Deep batch application prep pipeline for NixNet Job Command.

Walks the top roles in your apply queue (or specific refs) and runs the full
pre-flight automation pipeline:
  1. Live ATS check & form question crawl (Greenhouse, Ashby, Lever public APIs).
  2. Per-job tailored CV generation from data/resumes/master.md -> .md, .txt, .html, .pdf
     (with optional local/OpenAI-compatible LLM sharpening + strict truth guard).
  3. JD-specific custom answers for every crawled form question.
  4. Pre-flight Application Packet assembly & readiness scoring.
  5. Consolidated missing-facts list (with optional --interactive Q&A to save confirmed
     facts to /api/profile/facts + data/user.md once so forms fill uninterrupted).

Never submits an application. Never accepts consent or fills voluntary EEO fields.
Standard library only (Python 3.9+).
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "builder"))
import resume_tool as RT  # noqa: E402


def api(base, path, method="GET", body=None, actor="auto-prep", timeout=120):
    return RT.api_call(base, path, method=method, body=body, actor=actor, timeout=timeout)


def pick_targets(base, args):
    if args.refs:
        return [api(base, "/api/jobs/" + r) for r in args.refs]
    jobs = api(base, "/api/jobs?status=To%20apply")
    out = []
    ats_filter = {a.strip().lower() for a in args.ats.split(",") if a.strip()} if args.ats else None
    for j in jobs:
        if not args.include_stretch and j.get("stretch"):
            continue
        if j.get("company_paused"):
            continue
        if args.starred and not j.get("starred"):
            continue
        if ats_filter and (j.get("ats") or "").lower() not in ats_filter:
            continue
        out.append(j)
        if len(out) >= args.top:
            break
    return out


def main():
    p = argparse.ArgumentParser(description="Deep pre-flight batch preparation for NixNet Job Command.")
    p.add_argument("--url", default=os.environ.get("NJC_URL") or "http://127.0.0.1:%s" % (os.environ.get("NJC_PORT") or 8742))
    p.add_argument("--top", type=int, default=5, help="number of queued roles to prepare (default 5)")
    p.add_argument("--refs", nargs="*", help="specific job refs (e.g. J-506 J-336)")
    p.add_argument("--starred", action="store_true", help="only starred roles")
    p.add_argument("--ats", default="", help="comma-separated ATS filter (e.g. greenhouse,ashby)")
    p.add_argument("--include-stretch", action="store_true", help="include Stretch lane roles")
    p.add_argument("--force-crawl", action="store_true", help="re-crawl even when JD & questions exist")
    p.add_argument("--close-gone", action="store_true", help="mark 404/expired ATS postings as Closed")
    p.add_argument("--style", default=None, help="CV print style: clean-blue | cyber-cyan | minimal-ats")
    p.add_argument("--cover-letter", action="store_true", help="also generate a tailored cover letter PDF per role")
    p.add_argument("--no-pdf", action="store_true", help="skip PDF compilation (write .md/.txt/.html only)")
    p.add_argument("--llm-url", default=os.environ.get("NJC_LLM_URL") or "", help="optional OpenAI-compatible LLM base URL for CV refinement")
    p.add_argument("--llm-model", default=os.environ.get("NJC_LLM_MODEL") or "", help="model name for --llm-url")
    p.add_argument("--llm-key", default=os.environ.get("NJC_LLM_KEY") or "", help="optional bearer token for --llm-url")
    p.add_argument("--sync-user", action="store_true", help="export/sync user.md before preparing")
    p.add_argument("--interactive", action="store_true", help="prompt once for each missing required fact and save to profile/user.md")
    p.add_argument("--json", action="store_true", help="print machine-readable JSON report")
    args = p.parse_args()

    if args.sync_user:
        s = api(args.url, "/api/user.md/export", method="POST", body={})
        if not args.json:
            print("Exported user.md -> %s (%d facts, %d rules)" % (s["path"], s["facts"], s["rules"]))

    targets = pick_targets(args.url, args)
    if not targets:
        print("No matching roles found.")
        return

    results = []
    missing_by_q = {}

    for j in targets:
        ref = j["ref"]
        prep = api(args.url, "/api/jobs/%s/prepare" % ref, method="POST", body={
            "crawl": True,
            "force_crawl": args.force_crawl,
            "close_if_gone": args.close_gone,
            "tailor": True,
            "style": args.style,
            "cover_letter": args.cover_letter,
            "render_pdf": not args.no_pdf and not (args.llm_url and args.llm_model),
        })
        if prep.get("live") is False:
            results.append({"ref": ref, "company": j.get("company"), "role": j.get("role"), "live": False, "crawl": prep.get("crawl")})
            continue

        # Optional local-LLM refinement pass with mandatory truth & rule guard
        if args.llm_url and args.llm_model:
            RT.tailor_one(
                args.url, ref, style=args.style, cover_letter=args.cover_letter,
                llm_url=args.llm_url, llm_model=args.llm_model, api_key=args.llm_key, render_pdf=not args.no_pdf,
            )
            prep["packet"] = api(args.url, "/api/jobs/%s/packet" % ref)
            prep["resume"] = api(args.url, "/api/jobs/%s/resume" % ref)

        pkt = prep.get("packet") or {}
        res_info = prep.get("resume") or {}
        for mf in pkt.get("missing_facts") or []:
            key = mf.get("label") or ""
            if key:
                rec = missing_by_q.setdefault(key, {"label": key, "refs": [], "options": mf.get("options") or []})
                if ref not in rec["refs"]:
                    rec["refs"].append(ref)
        results.append({
            "ref": ref,
            "company": j.get("company"),
            "role": j.get("role"),
            "ats": (prep.get("job") or {}).get("ats") or j.get("ats") or "-",
            "live": True,
            "coverage_pct": ((res_info.get("analysis") or {}).get("coverage_pct")),
            "pdf_file": res_info.get("pdf_file"),
            "readiness": (pkt.get("readiness") or {}),
        })

    if args.json:
        print(json.dumps({"results": results, "missing_facts": list(missing_by_q.values())}, indent=2))
        return

    print("\n%-7s %-20s %-34s %-11s %-5s %-6s %-6s %-4s %s" % (
        "REF", "COMPANY", "ROLE", "ATS", "LIVE", "CV%", "READY", "MISS", "TAILORED RESUME"
    ))
    print("-" * 122)
    for r in results:
        if not r.get("live"):
            print("%-7s %-20s %-34s %-11s %-5s %s" % (
                r["ref"], str(r["company"])[:20], str(r["role"])[:34], "-", "GONE",
                (r.get("crawl") or {}).get("closed_reason") or "expired"
            ))
            continue
        rd = r["readiness"]
        print("%-7s %-20s %-34s %-11s %-5s %-6s %-6s %-4d %s" % (
            r["ref"],
            str(r["company"])[:20],
            str(r["role"])[:34],
            str(r["ats"])[:11],
            "LIVE",
            ("%s%%" % r["coverage_pct"]) if r["coverage_pct"] is not None else "-",
            "%d%%" % (rd.get("score") or 0),
            rd.get("missing_count") or 0,
            r.get("pdf_file") or "(md only)",
        ))

    if missing_by_q:
        print("\nMissing required screening questions across this batch (%d unique):" % len(missing_by_q))
        for idx, item in enumerate(missing_by_q.values(), 1):
            opts = ("  options: " + ", ".join(item["options"][:8])) if item["options"] else ""
            print("  %d. [%s] %s%s" % (idx, ", ".join(item["refs"]), item["label"], opts))
        if args.interactive:
            print("\nAnswer any reusable question below (blank to skip). Saved to /api/profile/facts and user.md:")
            saved = 0
            for item in missing_by_q.values():
                ans = input("  %s\n  > " % item["label"]).strip()
                if ans:
                    api(args.url, "/api/profile/facts", method="POST", body={"q": item["label"], "a": ans})
                    saved += 1
            if saved:
                print("Saved %d confirmed facts (and refreshed user.md). Re-run to verify 100%% readiness." % saved)
    else:
        print("\nZero missing required facts. Ready to run builder/form_filler.py or /job-pick-and-prepare!")


if __name__ == "__main__":
    main()
