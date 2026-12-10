#!/usr/bin/env python3
"""Plain-text resume tailoring & PDF compiler CLI for NixNet Job Command.

Commands:
  python3 builder/resume_tool.py tailor J-001 [--style clean-blue] [--cover-letter] [--llm-url URL --llm-model MODEL]
  python3 builder/resume_tool.py rebuild J-001 path/to/edited.md [--style clean-blue]
  python3 builder/resume_tool.py render path/to/cv.md out.pdf [--style clean-blue]
  python3 builder/resume_tool.py batch --top 10 [--cover-letter] [--llm-url URL --llm-model MODEL]

Talks to the local app (default http://127.0.0.1:8742, or --url, or NJC_URL).
Optional --llm-url points at any OpenAI-compatible endpoint (for example a local
Ollama / vLLM server) to tighten summary and bullet phrasing using ONLY verified
facts from master.md; output is always verified by the truth & never_say guard
before compiling to PDF.

Standard library only (Python 3.9+).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "app"))

import config as CFG_MOD  # noqa: E402
import resume as RES  # noqa: E402


def default_server_url():
    for k in ("NJC_URL", "JCC_URL"):
        v = os.environ.get(k)
        if v:
            return v.rstrip("/")
    cfg = CFG_MOD.Config()
    if cfg.public_url:
        return cfg.public_url.rstrip("/")
    return "http://127.0.0.1:%d" % cfg.port


def api_call(base, path, method="GET", body=None, actor="resume-tool", timeout=120):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"X-Actor": actor, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base.rstrip("/") + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            ct = r.headers.get("Content-Type") or ""
            return json.loads(raw) if "json" in ct else raw
    except urllib.error.HTTPError as e:
        raise SystemExit("API %s %s failed (%s): %s" % (method, path, e.code, e.read().decode("utf-8", "replace")[:300]))
    except urllib.error.URLError as e:
        raise SystemExit("Could not reach app at %s (%s). Is it running?" % (base, e.reason))


def llm_refine_markdown(llm_url, model, master_md, draft_md, job, rules, api_key="", effort="", timeout=120):
    """Optionally ask a local/OpenAI-compatible LLM to sharpen the summary and bullet emphasis.

    Strict grounding: every employer, title, date, metric, and skill must come verbatim
    from master_md. Returns (refined_md, note) or (None, error).
    """
    never_say = []
    for r in rules or []:
        never_say.extend(r.get("never_say") or [])
    system = (
        "You are an honest, precision-focused technical resume editor. "
        "Rewrite ONLY the Summary and lightly tighten bullet phrasing in DRAFT_CV so it directly "
        "addresses the target job description using the job's real vocabulary. "
        "HARD RULES:\n"
        "1. Keep the EXACT YAML frontmatter keys and values from DRAFT_CV.\n"
        "2. Keep EVERY employer name, job title, and date range IDENTICAL to MASTER_CV.\n"
        "3. NEVER invent a company, role, date, metric, certification, degree, or technology not supported by MASTER_CV.\n"
        "4. Never use em-dashes (\u2014). Use commas, colons, or hyphens.\n"
        "5. Never use any forbidden phrase: %s.\n"
        "6. Output ONLY the complete Markdown document starting with --- (no prose before or after, no markdown code fences)."
        % (", ".join(never_say) if never_say else "(none)")
    )
    user = (
        "TARGET ROLE: %s at %s\n\n"
        "JOB DESCRIPTION (excerpt):\n%s\n\n"
        "MASTER_CV (source of all allowed facts):\n%s\n\n"
        "DRAFT_CV (baseline tailored CV to refine):\n%s\n"
        % (
            job.get("role") or "",
            job.get("company") or "",
            str(job.get("jd") or job.get("fit_notes") or "")[:5000],
            master_md[:12000],
            draft_md[:10000],
        )
    )
    endpoint = llm_url.rstrip("/")
    if not endpoint.endswith("/chat/completions"):
        endpoint += "/chat/completions"
    payload = {
        "model": model,
        "temperature": 0.2,
        "max_tokens": 8192,
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    if effort:
        payload["reasoning_effort"] = effort
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = "Bearer " + api_key
    req = urllib.request.Request(endpoint, data=json.dumps(payload).encode("utf-8"), method="POST", headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            res = json.loads(r.read().decode("utf-8", "replace"))
    except Exception as e:
        return None, "LLM call failed: %s" % e
    msg = ((res.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
    # Strip <think>...</think> reasoning blocks emitted by local thinking models (Qwen3/DeepSeek/etc.)
    msg = re.sub(r"(?s)<think>.*?</think>\s*", "", msg).strip()
    msg = re.sub(r"^```(?:markdown|md)?\s*\n", "", msg)
    msg = re.sub(r"\n```\s*$", "", msg).strip()
    if not msg.startswith("---") or "## Experience" not in msg:
        return None, "LLM output missing required frontmatter or Experience section"
    msg = msg.replace("\u2014", ", ")
    return msg + "\n", "ok"


def tailor_one(base, ref, style=None, cover_letter=False, llm_url="", llm_model="", api_key="", llm_effort="", render_pdf=True):
    body = {"style": style, "cover_letter": cover_letter, "render_pdf": render_pdf}
    if llm_url and llm_model:
        # First get deterministic baseline + master + profile rules, refine via LLM, verify strictly, then compile.
        base_res = api_call(base, "/api/jobs/%s/resume/tailor" % ref, method="POST", body={"style": style, "render_pdf": False})
        master_info = api_call(base, "/api/resumes/master")
        prof_info = api_call(base, "/api/profile")
        job = api_call(base, "/api/jobs/%s" % ref)
        refined, status = llm_refine_markdown(
            llm_url, llm_model,
            master_info.get("markdown") or "",
            base_res.get("markdown") or "",
            job,
            prof_info.get("rules") or [],
            api_key=api_key,
            effort=llm_effort,
        )
        if refined:
            guard = RES.verify_tailored_cv(refined, master_info.get("markdown") or "", rules=prof_info.get("rules") or [])
            if guard["ok"]:
                body["markdown"] = refined
                print("  [%s] LLM (%s) refined CV passed truth & rule guard" % (ref, llm_model))
            else:
                print("  [%s] LLM output tripped guard (%s); falling back to deterministic master.md tailor" % (ref, "; ".join(guard["issues"])))
        else:
            print("  [%s] LLM refine skipped (%s); using deterministic master.md tailor" % (ref, status))
    res = api_call(base, "/api/jobs/%s/resume/tailor" % ref, method="POST", body=body)
    an = res.get("analysis") or {}
    print("%s -> %s | archetype=%s | match=%s%% | guard=%s" % (
        ref,
        res.get("pdf_file") or res.get("md_file"),
        an.get("archetype") or "-",
        an.get("coverage_pct") if an.get("coverage_pct") is not None else "-",
        "OK" if (res.get("guard") or {}).get("ok", True) else "WARN",
    ))
    if render_pdf and res.get("pdf_error"):
        raise SystemExit("ERROR: CV PDF render failed for %s: %s" % (ref, res["pdf_error"]))
    if render_pdf and cover_letter and res.get("cover_letter_pdf_error"):
        raise SystemExit("ERROR: Cover letter PDF render failed for %s: %s" % (ref, res["cover_letter_pdf_error"]))
    if res.get("pdf_path"):
        print("  PDF: %s" % res["pdf_path"])
    if res.get("md_path"):
        print("  MD:  %s" % res["md_path"])
    if an.get("missing"):
        print("  JD gaps not in master.md: %s" % ", ".join(an["missing"][:10]))
    return res


def main():
    p = argparse.ArgumentParser(description="Tailor plain-text Markdown CVs and compile PDFs.")
    p.add_argument("--url", default=default_server_url())
    sub = p.add_subparsers(dest="cmd", required=True)

    t = sub.add_parser("tailor", help="tailor CV from master.md for one job ref")
    t.add_argument("ref")
    t.add_argument("--style", choices=list(RES.STYLES), default=None)
    t.add_argument("--cover-letter", action="store_true")
    t.add_argument("--no-pdf", action="store_true")
    t.add_argument("--llm-url", default=os.environ.get("NJC_LLM_URL") or "")
    t.add_argument("--llm-model", default=os.environ.get("NJC_LLM_MODEL") or "")
    t.add_argument("--llm-key", default=os.environ.get("NJC_LLM_KEY") or "")
    t.add_argument("--llm-effort", default=os.environ.get("NJC_LLM_EFFORT") or "")

    rb = sub.add_parser("rebuild", help="compile an edited tailored .md file into PDF and register on the job")
    rb.add_argument("ref")
    rb.add_argument("md_file")
    rb.add_argument("--style", choices=list(RES.STYLES), default=None)
    rb.add_argument("--cover-letter", action="store_true")

    rn = sub.add_parser("render", help="offline: render any tailored .md file directly to HTML + PDF")
    rn.add_argument("md_file")
    rn.add_argument("out_pdf")
    rn.add_argument("--style", choices=list(RES.STYLES), default=None)

    bt = sub.add_parser("batch", help="tailor CVs for the top N roles in the apply queue")
    bt.add_argument("--top", type=int, default=5)
    bt.add_argument("--style", choices=list(RES.STYLES), default=None)
    bt.add_argument("--cover-letter", action="store_true")
    bt.add_argument("--llm-url", default=os.environ.get("NJC_LLM_URL") or "")
    bt.add_argument("--llm-model", default=os.environ.get("NJC_LLM_MODEL") or "")
    bt.add_argument("--llm-key", default=os.environ.get("NJC_LLM_KEY") or "")
    bt.add_argument("--llm-effort", default=os.environ.get("NJC_LLM_EFFORT") or "")

    args = p.parse_args()
    if args.cmd == "render":
        md_text = Path(args.md_file).read_text(encoding="utf-8")
        html_doc = RES.render_resume_html(md_text, style=args.style)
        out_pdf = Path(args.out_pdf).resolve()
        html_path = out_pdf.with_suffix(".html")
        html_path.write_text(html_doc, encoding="utf-8")
        res = RES.render_pdf(str(html_path), str(out_pdf))
        if not res.get("ok"):
            raise SystemExit("PDF render failed: %s" % res.get("error"))
        print("Rendered %s (%d bytes via %s)" % (out_pdf, res["bytes"], res["engine"]))
        return

    if args.cmd == "rebuild":
        md_text = Path(args.md_file).read_text(encoding="utf-8")
        res = api_call(args.url, "/api/jobs/%s/resume/tailor" % args.ref, method="POST", body={
            "markdown": md_text, "style": args.style, "cover_letter": args.cover_letter, "render_pdf": True,
        })
        print("Rebuilt %s -> %s (guard=%s)" % (args.ref, res.get("pdf_path") or res.get("md_path"), (res.get("guard") or {}).get("ok")))
        if not (res.get("guard") or {}).get("ok", True):
            for iss in (res.get("guard") or {}).get("issues") or []:
                print("  WARN:", iss)
        return

    if args.cmd == "tailor":
        tailor_one(args.url, args.ref, style=args.style, cover_letter=args.cover_letter,
                   llm_url=args.llm_url, llm_model=args.llm_model, api_key=args.llm_key, llm_effort=args.llm_effort, render_pdf=not args.no_pdf)
        return

    if args.cmd == "batch":
        jobs = api_call(args.url, "/api/jobs?status=To%20apply")
        queue = [j for j in jobs if not j.get("stretch") and not j.get("company_paused")][:args.top]
        print("Tailoring %d roles from %s..." % (len(queue), args.url))
        for j in queue:
            tailor_one(args.url, j["ref"], style=args.style, cover_letter=args.cover_letter,
                       llm_url=args.llm_url, llm_model=args.llm_model, api_key=args.llm_key, llm_effort=args.llm_effort)


if __name__ == "__main__":
    main()
