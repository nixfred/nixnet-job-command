---
name: job-batch-prepare
description: Automate deep pre-flight preparation across the top roles in NixNet Job Command: live ATS checks and form question crawls, per-job tailored Markdown CVs compiled to PDF, custom answers, consolidated missing-facts interview, and optional browser autofill to the review page. Use when the user asks to batch-prepare applications, automate their apply queue, or prep several roles at once.
---

# Deep batch application preparation

Take the top N roles in the apply queue from raw listings to fully tailored CVs, verified custom answers, and ready-to-fill Application Packets in one structured run. **Never submit an application, accept consent, fill voluntary demographics, or solve a CAPTCHA.**

## 1. Load rules and candidate truth

Read `AGENTS.md` and check:

- `GET /api/profile` (stop if `example_profile` is true);
- `GET /api/resumes` (confirm `master_exists` is true; if only the example exists, stop and ask the candidate to set up `data/resumes/master.md`);
- `GET /api/jobs?status=To%20apply` (respects queue order: starred -> HOT -> fit/freshness; skip roles with `company_paused` or `stretch` unless the user asked for them).

## 2. Run the deep pre-flight pipeline

Pick the top N roles (default 5 unless the user named a count or specific refs). For each role, call:

```text
POST /api/jobs/<ref>/prepare
Body: {"crawl": true, "tailor": true, "cover_letter": false, "render_pdf": true}
```

Or run the CLI wrapper for a quick table across the batch:

```bash
python3 builder/auto_prep.py --top 5 --sync-user
```

What this does automatically for each role:
1. **Live ATS check & form crawl** (Greenhouse, Ashby, Lever public JSON APIs): pulls full live JD and exact form `questions[]` (or flags 404/expired postings).
2. **Per-job CV tailoring from `master.md`**: generates `<ref>.md`, `.txt`, `.html`, and ATS-clean `.pdf`, checks `never_say` rules and truth guard, and updates `resume_version`.
3. **Custom answers**: drafts answers grounded in `profile.json` and the real form questions, checked against `profile_rules`.
4. **Application Packet (`GET /api/jobs/<ref>/packet`)**: maps every form field to its exact verified source, separates `human_gates` (consent, EEO, Submit), and lists any `missing_facts`.

For the highest-priority roles (Starred, HOT, or Tier A), optionally run `/job-tailor-resume-prepare` to sharpen the summary and bullet wording further before filling.

## 3. Ask ONE consolidated set of questions

Collect every unique question in `packet.missing_facts` across the whole batch and ask the candidate ONCE, showing any dropdown options the ATS listed.

When the candidate replies:
- Save each reusable answer via `POST /api/profile/facts` (which automatically updates `data/user.md`!).
- Re-check `GET /api/jobs/<ref>/packet` so `readiness.missing_count` drops to 0.

## 4. Optional browser fill to review

Only when the user asks to fill the live forms now:
- Drive the candidate's own signed-in browser (via the agent's browser tool OR `uv run --with playwright python3 builder/form_filler.py <refs...> --cdp http://127.0.0.1:9222`).
- Upload each job's tailored PDF (`packet.resume.pdf_path`), fill verified fields, leave voluntary demographics and consent boxes untouched, and **stop on each review page**.
- Save a verification screenshot and activity log per role.

## 5. Report

Print one clean summary table (`Ref | Company | Role | ATS | Live | CV Match % | Readiness | Tailored PDF | Missing Qs`), note any expired roles found, list what was saved to `facts`/`user.md`, and state plainly that nothing was submitted, no consent was accepted, and nobody was messaged.
