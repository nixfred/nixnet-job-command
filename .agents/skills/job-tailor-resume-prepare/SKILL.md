---
name: job-tailor-resume-prepare
description: Tailor a per-job plain-text Markdown resume (and optional cover letter) from the candidate's master.md, verify every fact against profile rules, compile an ATS-clean PDF, and attach it to the role in NixNet Job Command. Use when the user asks to tailor, customize or rebuild a resume or CV for a specific role.
---

# Tailor a per-job CV from plain-text master.md

Turn the candidate's single plain-text master CV (`data/resumes/master.md`) into a role-specific Markdown CV, plain-text CV, and ATS-clean PDF for one tracked vacancy. **Never invent a company, title, date, metric, qualification or technology.**

## 1. Load source truth

Read `AGENTS.md` ("Job-search work") and fetch:

- `GET /api/profile` (profile, standing rules, `never_say` phrases, confirmed facts);
- `GET /api/jobs/<ref>` (full advert `jd`, `requirements`, `gaps`, `fit_notes`, `questions`);
- `GET /api/resumes/master` (the candidate's plain-text `master.md`).

If `example_profile` or `is_example` is true, stop and ask the candidate to create their own `profile.json` and `data/resumes/master.md` first.

If the job has no `jd` yet and its link is Greenhouse, Ashby or Lever, call `POST /api/jobs/<ref>/crawl` first so you tailor against the real live posting.

## 2. Generate the deterministic baseline

Call `POST /api/jobs/<ref>/resume/tailor` with `{"render_pdf": false}`. The server returns:

- `analysis`: detected role `archetype`, `matched` JD keywords already supported by `master.md`, `missing` JD keywords (gaps — never fabricate these!), and `coverage_pct`;
- `markdown`: a baseline tailored plain-text `.md` CV with bullets, projects and skills already re-ranked for this JD.

## 3. Sharpen the Markdown CV (strictly grounded)

Review the baseline `markdown` against the live `jd` and `master.md`:

1. Keep the YAML frontmatter intact (`ref`, `company`, `role`, `archetype`, `style`, contact details, links).
2. Refine the `headline` and `## Summary` (2–4 crisp lines) to mirror the role's real terminology using ONLY experience supported by `master.md`.
3. Keep EVERY employer name, title and date range identical to `master.md`.
4. Lead each recent role with the 3–5 bullets from `master.md` that best prove the posting's must-have requirements; tighten phrasing for clarity without adding unverified claims or numbers.
5. Keep the skills section ordered with JD-matched skills first.
6. Avoid em-dashes and every phrase in `never_say`. Run the full draft through `POST /api/profile/check`.

## 4. Verify and compile to PDF

Send the finished Markdown to `POST /api/jobs/<ref>/resume/tailor` with `X-Actor: <your name>`:

```json
{"markdown": "<full tailored .md>", "cover_letter": false, "render_pdf": true}
```

Set `"cover_letter": true` when the form asks for a cover letter or the user requested one.

Inspect the returned `guard` object:
- If `guard.ok` is false, fix every reported issue (`never_say` hits, unverified years or employers, placeholders) and re-run until `guard.ok` is true.
- Confirm `pdf_file` and `pdf_path` were generated (or report cleanly if Chromium/Chrome is missing on the host).

## 5. Report

Report in a few lines:

- the tailored files written (`.md`, `.txt`, `.html`, `.pdf`) and the role ref;
- archetype selected, JD keyword coverage percentage, top matched keywords, and honest missing gaps (never added to the CV);
- guard status (`OK`) and confirmation that no application was submitted.
