<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/nixfred-logo.svg">
    <img src="brand/nixfred-logo-light.svg" width="420" alt="nixfred">
  </picture>
</p>

<h1 align="center">NixNet Job Command</h1>

<p align="center">
  <strong>Your agents find the jobs. This system organizes, tracks, and preps.<br>You still click submit.</strong>
</p>

<p align="center">
  <img src="https://img.shields.io/badge/version-0.9.0-7ff9bc?style=flat-square&labelColor=070707" alt="0.9.0">
  <img src="https://img.shields.io/badge/python-3.9%2B-0c9793?style=flat-square&labelColor=070707" alt="Python 3.9+">
  <img src="https://img.shields.io/badge/deps-stdlib%20only-17a07e?style=flat-square&labelColor=070707" alt="stdlib only">
  <img src="https://img.shields.io/badge/license-MIT-52ca9a?style=flat-square&labelColor=070707" alt="MIT">
  <img src="https://img.shields.io/badge/runs-localhost-89e0b7?style=flat-square&labelColor=070707" alt="localhost">
</p>

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="brand/nixfred-icon.svg">
    <img src="brand/nixfred-icon-light.svg" width="64" alt="nixfred hexagon">
  </picture>
</p>

NixNet Job Command finds jobs on public employer boards and prepares a tailored application for each match. You can also add roles yourself or import them from your agents. Track custom answers, company limits, receipts, contacts and progress in one place.

It is a local Python and SQLite web app. No cloud account, no telemetry, no pip dependencies to run it. Default bind is `127.0.0.1:8742`.

![Today](docs/screenshots/dashboard.png)

---

## How the search works

A job hunt dies in two places: you cannot find enough of the right roles, and you stall when it is time to apply. Most tools try to "auto-apply." That is a good way to get rejected, and a great way to violate a company's "no automation / no AI-submitted applications" rule.

NixNet Job Command takes the other path.

- **Autopilot checks public boards.** Optional agents can bring in roles from job alerts, career pages and startup lists.
- **The system organizes.** Dedupe, fit scores, company caps, Stretch vs. the main queue, and a next-up apply flow.
- **The system preps.** Per-job answers, a portable 1Password Identity, a contact card, a receipt slot.
- **You submit.** A human opens the real form, reviews the answers, pastes, and clicks. That is the whole point.

If you want a robot to fire applications into the void, this is not that. If you want to run a serious search at volume without getting sloppy, you are in the right repo.

---

## Skills for your agents

The repo ships the agent side too. `AGENTS.md` is the rulebook an agent reads first: the API, how to write a role, and what it must never do. `.agents/skills/` (also linked as `.claude/skills/`) holds one skill per job, so an agent started in this folder (Claude Code, Codex and others that read these folders) picks them up by itself.

| Skill | What it does |
|---|---|
| `job-link-to-tracker` | Reads one job link, checks it is new, scores it against your profile, adds it |
| `job-email-tracker` | Reads recent job mail: receipts, replies, rejections and interview requests update their roles, and alert digests become new ones. Uses Porch Mail when it is installed, otherwise the mail tool you connected |
| `indeed-jobs-to-tracker` | Searches Indeed, reads the adverts that could fit, adds the worthwhile ones |
| `linkedin-top-applicant-tracker` | Reviews LinkedIn's Top Applicant collection |
| `wttj-jobs-to-tracker` | Reads your matches on Welcome to the Jungle (Otta) |
| `wellfound-jobs-to-tracker` | Searches Wellfound's role lists |
| `cord-jobs-to-tracker` | Reads Cord's feed and records company messages waiting for your reply |
| `haystack-jobs-to-tracker` | Reads Haystack's feed and inbox |
| `hn-hiring-to-tracker` | Reads the Hacker News "Who is hiring?" thread |
| `job-boards-to-tracker` | Runs the board skills above as one sweep, with one combined report |
| `porch-mail` | Porch Mail's own guide for agents: read, search and organise mail and write drafts from the command line. It cannot send |
| `job-pick-and-prepare` | Picks the strongest role in your queue, tailors its CV from `master.md`, and fills its form up to the review page |
| `job-tailor-resume-prepare` | Tailors a role-specific plain-text Markdown CV (and optional cover letter) from `master.md`, truth-checks it, and compiles an ATS-clean PDF |
| `job-batch-prepare` | Runs live ATS crawls, per-job tailored PDFs, custom answers, and one consolidated missing-facts interview across your top queued roles |
| `linkedin-easy-apply-prepare` | Finds a fresh Easy Apply role, tailors its CV, and fills its form up to the review page |
| `job-sync-markdown` | Keeps plain-text `data/user.md`, `data/resumes/master.md`, and per-role `.md` files synced with the local database |

**[docs/skills.md](docs/skills.md) says how to set them up and what to type for each one**, and the app lists them under Settings → Agent skills, with a button to copy each command.

They drive the browser you are signed in to, read your rules and confirmed answers before writing a word (`GET /api/profile`), and ask the app whether a role is already tracked before adding it (`GET /api/lookup`). The two that fill forms stop on the review page. You read it, and you click submit. `docs/ats-notes.md` collects what has been learned about individual sites, and the skills keep it up to date.

---

## Harvest like it matters

A job search is a pipeline. If you only apply to whatever is still in your tabs, you are leaving warm paths and new postings on the floor. The harvest is the job. The apply session is the payoff.

```mermaid
flowchart LR
  subgraph Sources["Sources your agents sweep"]
    LI[LinkedIn]
    GM[Gmail]
    IM[iMessage]
    X[X]
    CB[Career boards]
    SL[Startup lists]
  end
  Sources --> Sweep[Agent sweep]
  Sweep --> Dedupe[Dedupe]
  Dedupe --> Score[Fit score]
  Score --> Queue[Apply queue]
  Score --> Stretch[Stretch]
  Queue --> Prep[Answers + Identity + contacts]
  Stretch --> Prep
  Prep --> You[You review, paste, and submit]
```

**Why harvesting hard matters:**

- **Volume.** A serious search needs a full queue, not five bookmarked tabs. This app is built to hold hundreds of roles and still feel like a to-do list.
- **Speed.** New postings and recruiter pings go stale in days. A daily sweep keeps the queue fed so an apply session never starts from zero.
- **Warm paths.** A lead from friends and family, a recruiter DM, or a "we're hiring" post is not the same as a cold board. Capture the source, keep the referrer, and apply while the path is still warm.
- **Hot leads jump the line.** Set `hot: true` (and optionally `due_label` or `due_at`) on a job and it gets a red HOT badge, sorts to the top of the queue, and shows an "apply by hand before ..." callout.
- **Never drop a lead.** A weak fit, a low band, or the wrong city is still a role you may want. It goes to **Stretch**, not the trash. Former-employer rules and company caps are explicit, not vibes.

### Where the roles come from

Your agents (or you) can pull from all of this:

- **LinkedIn:** job links, saved searches, recruiter DMs, and posts that say "we're hiring."
- **Gmail:** application receipts auto-matched back to the job card, recruiter mail, and job alerts.
- **iMessage:** leads texted in by friends and family. Those are often the warmest paths in the whole search.
- **X:** hiring posts and threads you would otherwise lose in the timeline.
- **Company career boards:** Greenhouse, Ashby, Lever, and the rest. The ATS is recorded on the card so you know the form you are walking into.
- **Startup lists and outlier roundups:** batch imports, scored and queued the same as a single link.

**Job alerts, handled.** Alert emails (LinkedIn, Dice and Built In digests today) go straight in. Whoever has your mail hands the text to `POST /api/alerts/ingest`; the app parses each role, drops the ones you already track (same LinkedIn job id, same URL, or same company plus a near-identical title, in any status, so a role you closed never comes back), and triages the rest by title. Roles that look like your target work join the apply queue; everything else lands in Stretch with a reason. The built-in title rules fit a solutions, forward deployed and applied AI search; the `[alerts]` section of `config.toml` sets your own target titles, switches a built-in rule off, or adds one (see `config.example.toml`). Pay lines in dollars, pounds and euros are read. It remembers which emails it has read, so running it again is safe, and `dry_run` shows what would happen first.

```bash
curl -s localhost:8742/api/alerts/ingest -d '{"emails":[{"id":"<gmail id>","subject":"...","text":"<email body>"}],"dry_run":true}'
curl -s localhost:8742/api/alerts/seen        # email ids already read
```

Roles from alerts are triaged by title only and left unscored, so a person or agent should read the posting before spending an application on one.

Every inbound role hits the same pipeline: sweep, **dedupe** (same URL, or same company plus a near-identical title), **fit-score**, then **queue or Stretch**. Nothing is applied for you. Nothing is messaged for you.

![Apply queue](docs/screenshots/queue.png)

### Schedule a search with Autopilot

Open **Autopilot** (shortcut `7`). It starts paused. The tracker runs one background worker even with the browser closed. Set up your profile and master resume first.

1. Check your target titles, locations, base pay and daily preparation limit. Use `|` between alternatives, including locations that contain commas. Industry filters look for keywords in the title or description. A title match earns 60 points, with up to 40 more for the share of recognized job keywords in your master resume. The score helps prioritize review. It cannot verify every requirement.
2. Choose sources. Autopilot can use eligible queue roles, including imported alerts, and learn Greenhouse, Ashby and Lever board names from tracked links. To follow another employer, enter one board per line, for example `Acme Cloud = greenhouse:acme`, `Globex AI = ashby:globex` or `Example Labs = lever:examplelabs`. A hosted board URL also works. Supply the company name before `=` to override the board identifier. Autopilot does not read your mailbox or sign in to job sites.
3. Set resume emphasis to reorder existing experience. AI writing preferences guide open-ended drafts when a model is configured. They cannot add qualifications to your resume.
4. **Preview** checks live postings and records a report without saving edits, adding jobs, using daily slots or preparing documents. **Save** updates the rules. **Run once** saves and runs them once. **Start schedule** saves the rules and runs immediately, then every two hours by default. Each cycle checks up to eight boards and verifies up to 24 postings, rotating sources between runs.
5. A match requires a live employer posting with a description, the requested role and location, and a stated annual range reaching your pay floor. Enable undisclosed pay to consider unknown ranges. The worker skips duplicates, paused employers, Stretch roles, manual stops and edited resumes. It reserves a daily slot before each document build, including failed builds. The limit resets on the tracker's local calendar date.
6. **Pause** keeps the next scheduled time. **Resume** uses that time or runs immediately if overdue. **Stop** clears the schedule. A current network or preparation step can finish first. The last six reports show matches, skipped reasons, failures and roles needing review.
7. **Autofill for review** rechecks a ready role and opens one form through the browser extension. Sign-in, missing facts, consent, final review and submission remain yours.

The HTTP interface uses `GET /api/autopilot` for state and `POST /api/autopilot` with an `X-Actor` header and a JSON body such as `{"action":"preview","settings":{"daily_limit":3}}`. Supported actions are `save`, `preview`, `run`, `start`, `pause` and `stop`. Settings are optional. Read the current state for field names.

### Prepare a batch for review

1. Set up your profile and master resume. In the apply queue, use search or the status filters to narrow the list.
2. Choose **Prepare all** or **Prepare matches**. The count shows eligible roles. Each gets a tailored resume, a cover letter and custom answers. Stay on the queue while preparation runs. **Stop after this role** leaves the rest for later.
3. Review missing fields and flagged drafts. **Shared facts** saves an answer for matching questions across roles. Use it only for answers you want to reuse.
4. Choose **Open next ready** to open one form for review. With the extension connected, **Prepare & autofill** also works for a single role. Without it, the form opens for manual entry.
5. Check the files and answers on the employer's form. Handle sign-in, consent and submission yourself. Choose **Mark applied** only after you have confirmation.

**Ready** means the saved checks passed. Live forms can still ask for more information. Batch preparation skips paused companies, Stretch roles, existing completed packets and hand-edited resumes.

![Stretch](docs/screenshots/stretch.png)

Stretch is the honest second lane. The role stays, the reason stays, and you can still apply. Move anything between Stretch and the main queue from the job page.

---

## Answers that sound like you, because they are built from your work

Custom answers are the difference between a form you dread and a form you finish. NixNet Job Command drafts, for every job:

- Why this company
- Why this role
- Why here
- Relevant experience
- A project you are proud of
- Plus the open-ended questions on that company's form

![Custom answers for a live role](docs/screenshots/job-detail-answers.png)

**Make them portfolio-aware.** Point your AI at your real proof: GitHub repos, personal sites, posts, case studies, and your resume. The engine in this repo reads a local `profile.json` of hooks and proof paragraphs, then weaves them into paste-ready answers for that JD. Your agent should keep that profile honest: no invented credentials, no placeholder voice, no generic "I am passionate about your mission."

You review, you edit, you paste, you own it. Amber answers are flagged when a fact is thin and needs your call.

**Rules for what may be said.** The profile carries two short lists that every agent reads first (`GET /api/profile`, and the Profile rules page under Settings):

- **Rules**: standing instructions such as "use the title Lead Developer for the Acme role", each with optional **never say** phrases. A drafted answer that uses one is marked Needs review, and an agent can test its own text with `POST /api/profile/check`.
- **Confirmed answers**: the short facts forms keep asking for (notice period, sponsorship, pay expectation), with the day you confirmed each. An agent uses these instead of guessing, asks you when one is missing, and saves your answer with `POST /api/profile/facts`.

Keep them in `profile.json` under `rules` and `facts`, add them in the app, or both.

---

## 1Password Identities: faster forms, still human

Connect 1Password and create custom **Identities** (legal name, contact, work history, links). When the application opens, you click the first field and let 1Password fill it. That is the grind, automated, without a bot touching the form.

This is how you go faster **without** breaking a company's "no automation / no AI-submitted applications" rule:

- **Autofill is your password manager**, a feature the site already expects humans to use. It is not a headless submitter.
- **AI preps the long answers.** You read them, edit them, and paste them. They are yours.
- **No bot submits the form.** There is no "Apply for me" button in this app. You open the official posting, you review, you click submit.
- **Receipts come back to the job card** so the tracker stays in sync with what you actually sent.

The job page walks that order: fill with your Identity, attach the resume, copy the answers, submit, paste the confirmation, mark applied.

---

## Know who to talk to

Each job can carry a **Who to contact** card: hiring manager, peers, recruiter. Research only. Nobody is messaged from this app. Your agent can look people up and store the results. You decide whether to reach out.

![Who to contact](docs/screenshots/who-to-contact.png)

---

## Progress you can feel, and show

Applying is a habit, not a mood. The Progress page is built to keep you honest and to let you show the work.

![Job hunt progress](docs/screenshots/progress.png)

- A **daily applications graph** from your reset day (first boot uses today, or set your own)
- A **running total** across the window
- **Streaks**, **best day**, and a **daily goal line** you can change on the page
- A **Prepare for screenshot** share card: chrome hides, the card stays, Esc brings the UI back

That share card is for a mentor, for friends and family, or for anyone who asked how the search is going. Accountability works better when the graph is real.

![Progress share card](docs/screenshots/progress-share-card.png)

**After you apply.** A role moves through Applied, Recruiter screen, Next steps, Interview scheduled and Offer. Each one carries a **next action** and a follow-up date, which show under "needs you" on the Today page, and an **activity log**: dated notes on what happened (a call, a reply, a take-home sent), added by you or by an agent with `POST /api/jobs/<ref>/activity` and never edited or deleted. A saved role with a blocker goes **On hold** with the reason, out of the apply queue but not closed. Set `no_response_days` in `config.toml` and an Applied role with nothing heard for that long moves to **No response** by itself; it still counts as an application, and you set it back if they reply.

Company limits and skips live in the same system. If a company caps you at three applications per rolling 30 days, the app tracks the window, pauses the leftover roles, and tells you when the door opens again. Roles are not closed. They wait.

---

## What you get

- **Today page** with a next-up card, streak, and a first-run setup checklist
- **Apply queue** with search, keyboard (`o` open, `c` copy next answer, `a` applied), and a next-up flow
- **Keyboard and paste first**. Keys `1` to `7` switch tabs, `⌘K` opens a command bar, and pasting a job link anywhere adds the role
- **Stretch** for roles you still want that are not a top fit
- **Custom answers** per JD, copy buttons, in-place edit
- **Gmail receipts** matched back to the job (the app does not send mail)
- **Company limits and Skip company**, with a reopen date
- **Next action, activity log, On hold and No response**, so nothing you applied to goes quiet unnoticed
- **Progress graph**, goal, streak, best day, share card
- **Who to contact**, stored locally
- **Duplicate guard** on URL or company plus similar title
- **Answer library**, referrals, 1Password identity sheet, local screenshots, CSV/JSON export
- **Markdown export and import**: one file per role, both ways

All of it runs from a SQLite file in `data/`. Your real search never has to leave the machine.

### Your roles as Markdown files

The database is the store, and every role can also be a plain file: YAML frontmatter for the fields, then sections for the summary, your notes, the activity log and the job description.

```
python3 builder/markdown_tool.py export                      # one .md per role, in a folder per status
python3 builder/markdown_tool.py import ~/notes/applications --dry-run
```

Export writes into `data/markdown/` (or `markdown_dir` in `config.toml`), so you can search the tracker with grep, keep it in git, or let an agent read it without the API. Import reads a folder of such files. A file needs only a company and a title, and a tracker kept by hand reads too: lowercase statuses such as `interested`, `applied` and `recruiter-screen`, `salary_min` and `salary_max`, a `job_url`, and a folder per status. A file that describes a role you already track updates it and keeps your edits (`--overwrite` lets the file win); nothing is deleted. The Data page has the same two buttons.

---

## Quick start

Python 3.9 or newer. No packages to install.

```
git clone <this-repo>
cd nixnet-job-command
./setup.sh          # or: make setup
make run            # http://127.0.0.1:8742
```

`setup.sh` copies `config.example.toml` to `config.toml` and `profile.example.json` to `profile.json` if they are not already there, then creates `data/`. It will not overwrite your files.

The first boot loads a fictional seed (Acme Cloud, Globex AI, and friends) so the UI is not empty. Dates in the seed shift to today so the Progress graph has something to show. Replace `profile.json` with your own facts before you use any generated answer in a real application.

```
make test           # boots a temp database, hits /api/health, /api/jobs, /api/progress
```

**Working on the UI.** The web UI is a Next.js app in `web/` (TypeScript, Tailwind, shadcn/ui). It is built as static files into `app/static/`, which is committed, so `make run` needs only Python. Node is for people changing the UI: `make web-install` once, then `make dev-api` and `make web-dev` side by side for hot reload, and `make web-build` before you commit. See [web/README.md](web/README.md).

Optional install units, with `__INSTALL_DIR__` placeholders:

- `contrib/nixnet-job-command.service` for a systemd user service
- `contrib/com.nixfred.nixnet-job-command.plist` for launchd

---

## Configure it for you

| File | What it is |
|---|---|
| `config.toml` | Port (default 8742), bind, timezone, daily goal, progress start, job-alert title rules (`[alerts]`), `no_response_days`, `markdown_dir`, paths, database file name (`db_file`), branding (`logo`, `favicon`, `static_overlay`), `dev_origins` for a front-end dev server (loopback only), `seed_path = "none"` to never seed |
| `profile.json` | Display name, proofs, company hooks, skills, fit rules, Identity sheet, `rules` and `facts` for what may be said |
| `seed/example_seed.json` | Fictional first-run jobs. Your real jobs live in `data/njc.db` |
| `.env` | Optional. See `.env.example`. Never commit real keys |

**Branding.** `logo` and `favicon` take any URL path, and `static_overlay` names a folder whose files are served in place of the built-in ones, which is the easy way to ship your own `logo.svg` or `favicon.svg`. Since 0.4.0 the UI is a compiled build, so overlaying its scripts or styles no longer works; change `web/` and rebuild instead.

Environment variables (`NJC_PORT`, `NJC_BIND`, `NJC_DATA`, `NJC_PROFILE`, `NJC_STATIC_OVERLAY`, and the older `JCC_*` aliases) override the file. The server refuses to bind `0.0.0.0` unless you set `NJC_ALLOW_PUBLIC_BIND=1`.

**Keeping the database off a network share.** SQLite and NFS do not mix. If the code lives on a share, point `data_dir` at a local folder. `db_file` lets you keep an existing database name, and a database that still has the older `fred_decides` answers column keeps working (the app reads both names), so you can switch code without migrating data and roll back by pointing launchd or systemd at the old folder.

**Running it under launchd on a Mac.** launchd's `/usr/bin/python3` is refused ("Operation not permitted") when the code sits on a network share, because macOS treats that as a protected network volume. An ssh session is not refused, which makes the failure easy to miss. Keep the share as the place you edit and commit, and run a local clone: `git clone <share>/job.command.center.nixnet ~/njc`, copy your `config.toml` and `profile.json` into it, point the plist's `ProgramArguments` and `NJC_ROOT` at the clone, then `launchctl bootout` and `bootstrap` (a plain `kickstart -k` does not re-read a changed plist). To ship an update: `git -c safe.directory='*' -C ~/njc pull`, then `launchctl kickstart -k gui/$(id -u)/<label>`. To roll back, put the old plist back and bootout/bootstrap again; the database is shared and compatible both ways.

Fit rules in the profile (`min_base_pay`, locations, kinds) are for you and your agents. The score on each job is stored on the card, not invented by the server on the fly.

Regenerate answers after you edit the profile:

```
python3 builder/gen_custom_answers.py --profile profile.json path/to/jobs.json
```

Or `POST /api/jobs/<ref>/custom-answers` with `{"force": true}`. Answers you already edited are left alone unless you force a rewrite.

---

## Brand

The hexagon and wordmark in `brand/` are the official nixfred marks, copied unmodified from the [nixfredOS brand standard](https://github.com/nixfred/nixfredOS/blob/main/brand/README.md). Do not recolor or redraw them. The Larry face belongs only on the i in `nixfred`. The hexagon always shows the `>_` prompt.

---

## Status

v0.9.0 runs on Python 3.9+ and the standard library. The UI ships prebuilt. For issues and pull requests, see [CONTRIBUTING.md](CONTRIBUTING.md). The screenshots use the fictional example seed.

## License

[MIT](LICENSE) © 2026 Fred Nix. See [CONTRIBUTING.md](CONTRIBUTING.md) and [CHANGELOG.md](CHANGELOG.md).
