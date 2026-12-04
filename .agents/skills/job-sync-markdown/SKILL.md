---
name: job-sync-markdown
description: Keep plain-text Markdown files (data/user.md candidate dossier, data/resumes/master.md master CV, and one .md file per tracked role) synchronized with NixNet Job Command's local SQLite database. Use when the user asks to export, import, or sync Markdown files or user.md.
---

# Sync plain-text Markdown files with NixNet Job Command

Keep the database and plain-text Markdown files in lockstep so both coding agents and the web UI see the exact same candidate dossier, rules, confirmed facts, master CV, and tracked roles.

## 1. Sync `user.md` (identity, fit, rules, confirmed facts)

- **Export current app state to `data/user.md`**: `POST /api/user.md/export`
- **Read `user.md` back into the app** (merges edited or newly added rules and confirmed facts into settings, then writes back normalized `user.md`): `POST /api/user.md/sync`
- **Inspect live `user.md` over HTTP**: `GET /api/user.md`

Note: every `POST /api/profile/facts` and `POST /api/profile/rules` call also refreshes `data/user.md` automatically once the file exists.

## 2. Inspect or update `master.md` (master resume source)

- `GET /api/resumes` reports whether `data/resumes/master.md` exists, how many roles/bullets/projects it holds, whether headless Chrome is available for PDF rendering, and every tailored CV already built.
- `GET /api/resumes/master` reads the raw Markdown source; `POST /api/resumes/master` saves updates cleanly without touching tracked repo files.

## 3. Sync per-role `.md` tracker files

- **Export every tracked role to `data/markdown/<status>/<ref>-<company>-<role>.md`**:
  `POST /api/export/markdown` (or `python3 builder/markdown_tool.py export`)
- **Import a folder of hand-kept `.md` role files** (always preview with `dry_run: true` first!):
  `python3 builder/markdown_tool.py import <folder> --dry-run`
  then run without `--dry-run` once verified.

## 4. Report

State the exact file paths written or synced, counts of facts, rules, and roles updated, and confirm that no personal files were added to git.
