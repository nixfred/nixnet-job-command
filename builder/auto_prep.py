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
import contextlib
import json
import os
import platform
import sys
import urllib.error
import urllib.request
import webbrowser
from pathlib import Path
from urllib.parse import urlparse

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "app"))
sys.path.insert(0, str(REPO / "builder"))
import config as CFG_MOD  # noqa: E402
import resume_tool as RT  # noqa: E402


def default_server_url():
    for k in ("NJC_URL", "JCC_URL"):
        v = os.environ.get(k)
        if v:
            return v.rstrip("/")
    cfg = CFG_MOD.Config()
    if cfg.public_url:
        return cfg.public_url.rstrip("/")
    return "http://127.0.0.1:%d" % cfg.port


def api(base, path, method="GET", body=None, actor="auto-prep", timeout=120):
    return RT.api_call(base, path, method=method, body=body, actor=actor, timeout=timeout)


def pick_targets(base, args):
    if args.refs:
        return [api(base, "/api/jobs/" + r) for r in args.refs]
    jobs = api(base, "/api/jobs?status=To%20apply")
    out = []
    ats_filter = {a.strip().lower() for a in args.ats.split(",") if a.strip()} if args.ats else None
    for j in jobs:
        if not args.include_stretch and j.get("stretch") in (True, 1, "true", "1"):
            continue
        if j.get("company_paused"):
            continue
        if not (args.probe_only or args.force_crawl) and not j.get("can_prepare", True):
            continue
        if args.starred and not j.get("starred"):
            continue
        if ats_filter and not any(tok in (j.get("ats") or "").lower() for tok in ats_filter):
            continue
        out.append(j)
        if len(out) >= args.top:
            break
    return out


def main():
    p = argparse.ArgumentParser(description="Deep pre-flight batch preparation for NixNet Job Command.")
    p.add_argument("--url", default=default_server_url())
    p.add_argument("--top", type=int, default=5, help="number of queued roles to prepare (default 5)")
    p.add_argument("--refs", nargs="*", help="specific job refs (e.g. J-506 J-336)")
    p.add_argument("--starred", action="store_true", help="only starred roles")
    p.add_argument("--ats", default="", help="comma-separated ATS filter (e.g. greenhouse,ashby)")
    p.add_argument("--include-stretch", action="store_true", help="include Stretch lane roles")
    p.add_argument("--force-crawl", action="store_true", help="re-crawl even when JD & questions exist")
    p.add_argument("--close-gone", action="store_true", help="mark 404/expired ATS postings as Closed")
    p.add_argument("--style", default=None, help="CV print style: clean-blue | cyber-cyan | minimal-ats")
    p.add_argument("--no-cover-letter", action="store_true", help="skip tailored cover letter PDF generation (default: ON)")
    p.add_argument("--cover-letter", action="store_true", help="(default ON) generate tailored cover letter PDF per role")
    p.add_argument("--probe-only", action="store_true", help="only run live pre-connect form probes to classify auto-ready vs hand-fill")
    p.add_argument("--no-pdf", action="store_true", help="skip PDF compilation (write .md/.txt/.html only)")
    p.add_argument("--llm-url", default=os.environ.get("NJC_LLM_URL") or "", help="optional OpenAI-compatible LLM base URL for CV refinement")
    p.add_argument("--llm-model", default=os.environ.get("NJC_LLM_MODEL") or "", help="model name for --llm-url")
    p.add_argument("--llm-key", default=os.environ.get("NJC_LLM_KEY") or "", help="optional bearer token for --llm-url")
    p.add_argument("--llm-effort", default=os.environ.get("NJC_LLM_EFFORT") or "", help="optional reasoning_effort for thinking models")
    p.add_argument("--sync-user", action="store_true", help="export/sync user.md before preparing")
    p.add_argument("--interactive", action="store_true", help="prompt once for each missing required fact and save to profile/user.md")
    p.add_argument("--open-first-ready", action="store_true", help="after batch prep, open ONLY the single top auto_ready role in your browser (never opens multiple tabs)")
    p.add_argument("--json", action="store_true", help="print machine-readable JSON report")
    args = p.parse_args()
    if args.top < 1:
        p.error("--top must be positive")
    want_cover = not args.no_cover_letter

    if args.sync_user:
        s = api(args.url, "/api/user.md/export", method="POST", body={})
        if not args.json:
            print("Exported user.md -> %s (%d facts, %d rules)" % (s["path"], s["facts"], s["rules"]))

    targets = pick_targets(args.url, args)
    if not targets:
        if args.json:
            print(json.dumps({
                "results": [],
                "missing_facts": [],
                "triage_counts": {"ready": 0, "need_fact": 0, "login": 0, "captcha": 0, "hand_fill": 0, "closed": 0},
                "triage_summary": "0 ready, 0 need a fact, 0 login, 0 captcha, 0 hand fill, 0 closed",
                "first_ready": None,
            }, indent=2))
        else:
            print("No matching roles found.")
        return

    results = []
    missing_by_q = {}

    hand_fill_roles = []
    for j in targets:
        ref = j["ref"]
        try:
            if args.probe_only:
                pr = api(args.url, "/api/jobs/%s/probe" % ref, method="POST", body={"close_if_gone": args.close_gone})
                ptags = []
                if pr.get("live") is False:
                    ptags.append("closed")
                if pr.get("has_bot_gate"):
                    ptags.append("captcha")
                if pr.get("needs_login"):
                    ptags.append("login_1password")
                if pr.get("fill_mode") == "hand_fill":
                    ptags.append("hand_fill")
                elif pr.get("fill_mode") == "auto_ready" and not ptags:
                    ptags.append("ready")
                results.append({
                    "ref": ref, "company": j.get("company"), "role": j.get("role"),
                    "ats": pr.get("ats") or j.get("ats") or "-",
                    "apply_url": pr.get("discovered_apply_url") or j.get("apply_url") or j.get("posting_url") or "",
                    "live": pr.get("live"),
                    "fill_mode": pr.get("fill_mode"),
                    "blocker_tags": ptags,
                    "questions": pr.get("questions_count") or 0,
                    "hand_fill_reasons": pr.get("hand_fill_reasons") or [],
                })
                if pr.get("fill_mode") == "hand_fill":
                    hand_fill_roles.append((ref, j.get("company"), "; ".join(pr.get("hand_fill_reasons") or ["hand fill"])))
                continue

            use_llm = bool(args.llm_url and args.llm_model)
            prep = api(args.url, "/api/jobs/%s/prepare" % ref, method="POST", body={
                "crawl": True,
                "force_crawl": args.force_crawl,
                "close_if_gone": args.close_gone,
                "tailor": not use_llm,
                "style": args.style,
                "cover_letter": want_cover,
                "render_pdf": not args.no_pdf,
                "force_answers": False,
                "queue_only": not (args.refs or args.force_crawl or args.include_stretch),
            })
            if prep.get("live") is False:
                results.append({"ref": ref, "company": j.get("company"), "role": j.get("role"), "live": False, "blocker_tags": ["closed"], "crawl": prep.get("crawl")})
                continue

            if use_llm and not prep.get("skipped"):
                cm = contextlib.redirect_stdout(sys.stderr) if args.json else contextlib.nullcontext()
                with cm:
                    RT.tailor_one(
                        args.url, ref, style=args.style, cover_letter=want_cover,
                        llm_url=args.llm_url, llm_model=args.llm_model, api_key=args.llm_key,
                        llm_effort=args.llm_effort, render_pdf=not args.no_pdf,
                    )
                prep["packet"] = api(args.url, "/api/jobs/%s/packet" % ref)
                prep["resume"] = api(args.url, "/api/jobs/%s/resume" % ref)

            pkt = prep.get("packet") or {}
            res_info = prep.get("resume") or {}
            errs = []
            for e_msg in prep.get("errors") or []:
                if e_msg and e_msg not in errs:
                    errs.append(e_msg)
            if res_info.get("pdf_error") and not any("CV PDF" in x for x in errs):
                errs.append("CV PDF: " + str(res_info["pdf_error"]))
            if res_info.get("cover_letter_pdf_error") and not any("Cover" in x for x in errs):
                errs.append("Cover PDF: " + str(res_info["cover_letter_pdf_error"]))
            if not (res_info.get("guard") or {}).get("ok", True):
                errs.append("Truth guard warnings: %d" % len((res_info.get("guard") or {}).get("issues") or []))
            for mf in pkt.get("missing_facts") or []:
                if mf.get("document"):
                    continue
                key = mf.get("label") or ""
                if key:
                    rec = missing_by_q.setdefault(key, {"label": key, "refs": [], "options": mf.get("options") or []})
                    if ref not in rec["refs"]:
                        rec["refs"].append(ref)
            if pkt.get("hand_fill_needed") or errs:
                hand_fill_roles.append((ref, j.get("company"), "; ".join(errs or pkt.get("hand_fill_reasons") or ["needs hand fill"])))
            results.append({
                "ref": ref,
                "company": j.get("company"),
                "role": j.get("role"),
                "ats": (prep.get("job") or {}).get("ats") or j.get("ats") or "-",
                "apply_url": pkt.get("apply_url") or (prep.get("job") or {}).get("apply_url") or j.get("apply_url") or "",
                "live": prep.get("live_status", "unchecked"),
                "coverage_pct": ((res_info.get("analysis") or {}).get("coverage_pct")),
                "pdf_file": res_info.get("pdf_file"),
                "cover_pdf": ((res_info.get("cover_letter") or {}).get("pdf_file")),
                "fill_mode": pkt.get("fill_mode") or "needs_prep",
                "blocker_tags": pkt.get("blocker_tags") or [],
                "errors": errs,
                "readiness": (pkt.get("readiness") or {}),
            })
        except BaseException as e:
            if isinstance(e, KeyboardInterrupt):
                raise
            hand_fill_roles.append((ref, j.get("company"), "Error: %s" % e))
            results.append({"ref": ref, "company": j.get("company"), "role": j.get("role"), "live": "error", "error": str(e)})

    # Feature 2.5: Concise blocker triage counts + single top auto_ready role (never opens 5 tabs at once!)
    triage_counts = {"ready": 0, "need_fact": 0, "login": 0, "captcha": 0, "hand_fill": 0, "closed": 0}
    ready_roles = []
    for r in results:
        tags = set(r.get("blocker_tags") or [])
        if r.get("live") is False or "closed" in tags:
            triage_counts["closed"] += 1
        if "captcha" in tags:
            triage_counts["captcha"] += 1
        if "login_1password" in tags:
            triage_counts["login"] += 1
        if "missing_fact" in tags or ((r.get("readiness") or {}).get("missing_count") or 0) > 0:
            triage_counts["need_fact"] += 1
        if r.get("fill_mode") == "hand_fill" or "hand_fill" in tags or r.get("error"):
            triage_counts["hand_fill"] += 1
        is_blocked_tag = any(t in tags for t in ("closed", "captcha", "hand_fill", "missing_fact", "login_1password"))
        if ("ready" in tags and not is_blocked_tag and not args.probe_only
                and (r.get("readiness") or {}).get("ready_for_autofill") and not r.get("errors") and r.get("apply_url")):
            triage_counts["ready"] += 1
            ready_roles.append(r)

    first_ready = ready_roles[0] if ready_roles else None
    triage_line = "%d ready, %d need a fact, %d login, %d captcha, %d hand fill, %d closed" % (
        triage_counts["ready"], triage_counts["need_fact"], triage_counts["login"],
        triage_counts["captcha"], triage_counts["hand_fill"], triage_counts["closed"],
    )

    def _maybe_open_first_ready(out_stream):
        if not args.open_first_ready:
            return
        if not first_ready:
            out_stream.write("\nNo auto_ready role available to open in this batch.\n")
            return
        open_url = str(first_ready.get("apply_url") or "").strip()
        if urlparse(open_url).scheme not in ("http", "https"):
            out_stream.write("\nRefused to open non-HTTP(S) URL for %s.\n" % first_ready["ref"])
            return
        out_stream.write("\nNext single auto_ready review tab: %s (%s - %s)\n  URL: %s\n" % (
            first_ready["ref"], first_ready["company"], first_ready["role"], open_url
        ))
        has_display = bool(os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") or platform.system() in ("Darwin", "Windows"))
        if has_display:
            webbrowser.open_new_tab(open_url)
            out_stream.write("Opened 1 review tab (never opens multiple apply tabs at once). Review and submit yourself.\n")
        else:
            out_stream.write("Headless host detected: open the URL above on your desktop client (or click 'Open next ready' in /queue).\n")

    if args.json:
        print(json.dumps({
            "results": results,
            "missing_facts": list(missing_by_q.values()),
            "triage_counts": triage_counts,
            "triage_summary": triage_line,
            "first_ready": first_ready,
        }, indent=2))
        _maybe_open_first_ready(sys.stderr)
        return

    print("\n%-7s %-20s %-30s %-11s %-9s %-12s %-5s %-4s %s" % (
        "REF", "COMPANY", "ROLE", "ATS", "LIVE", "MODE", "CV%", "MISS", "ARTIFACTS"
    ))
    print("-" * 126)
    for r in results:
        if r.get("live") is False:
            print("%-7s %-20s %-30s %-11s %-9s %s" % (
                r["ref"], str(r["company"])[:20], str(r["role"])[:30], "-", "GONE",
                (r.get("crawl") or {}).get("closed_reason") or "expired"
            ))
            continue
        if r.get("error"):
            print("%-7s %-20s %-30s %-11s %-9s %s" % (
                r["ref"], str(r["company"])[:20], str(r["role"])[:30], "-", "ERROR", r["error"][:55]
            ))
            continue
        rd = r.get("readiness") or {}
        arts = " + ".join(x for x in (r.get("pdf_file"), r.get("cover_pdf")) if x) or (
            "%d fields" % r.get("questions", 0) if args.probe_only else "(PDF MISSING!)"
        )
        print("%-7s %-20s %-30s %-11s %-9s %-12s %-5s %-4d %s" % (
            r["ref"],
            str(r["company"])[:20],
            str(r["role"])[:30],
            str(r.get("ats") or "-")[:11],
            str(r.get("live") or "?")[:9],
            str(r.get("fill_mode") or "-")[:12],
            ("%s%%" % r["coverage_pct"]) if r.get("coverage_pct") is not None else "-",
            rd.get("missing_count") or 0,
            arts,
        ))

    print("\nBatch triage: %s" % triage_line)
    if hand_fill_roles:
        print("\nHAND FILL / ATTENTION NEEDED (%d):" % len(hand_fill_roles))
        for ref, co, why in hand_fill_roles:
            print("  ! %s (%s): %s" % (ref, co, why))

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
    elif not args.probe_only:
        print("\n%d of %d roles are ready for autofill." % (len(ready_roles), len(results)))

    _maybe_open_first_ready(sys.stdout)


if __name__ == "__main__":
    main()
