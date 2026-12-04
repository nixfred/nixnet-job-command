# Using the agent skills

A skill is a set of instructions for a coding agent such as Claude Code or Codex. The app does not run them; your agent does, in a terminal you started in this repository. The app's **Settings → Agent skills** page lists the same skills with a button to copy each command.

## Set up once

1. **Run the app** (`make run`). The skills read and write your roles through its API at `http://127.0.0.1:8742`.
2. **Fill in `profile.json`** and your profile rules (Settings → Profile rules). A skill stops if it finds the example profile, because it has nothing true to say about you.
3. **Start your agent in this folder.** It finds the skills in `.claude/skills/` and `.agents/skills/` by itself, and reads `AGENTS.md` for the rules they share.
4. **Give the agent a browser.** The job-board and form-filling skills drive the browser you are signed in to, through whatever browser tool your agent has. The link, email and Hacker News skills do not need one.
5. **For email**, install [Porch Mail](../.agents/skills/porch-mail/SKILL.md) and give the agent a read token, or connect another mail tool such as a Gmail connector.

## Running a skill

Type its name as a command, or ask in plain words. Both work:

```text
/job-link-to-tracker https://jobs.example.com/acme/senior-engineer
track this job: https://jobs.example.com/acme/senior-engineer
```

Every skill ends with a report: what it added, changed and skipped, the questions only you can answer, and a plain statement of what it did not do.

## Find and track roles

None of these starts an application.

| Skill | Say | What you get | Needs |
|---|---|---|---|
| `job-link-to-tracker` | "Track this link: `<url>`" | One role, read from the live advert, scored against your profile | Nothing extra |
| `job-email-tracker` | "Check my job email from the last two days" | Receipts, replies, rejections and interview requests applied to their roles; new roles from alert digests | Porch Mail or a mail connector |
| `job-boards-to-tracker` | "Check the job boards" | Every board below in one sweep, with one combined report | Browser; your sign-ins |
| `indeed-jobs-to-tracker` | "Check Indeed", or paste a search URL | The worthwhile roles from several searches | Browser |
| `linkedin-top-applicant-tracker` | "Check my LinkedIn Top Applicant jobs" | The strong roles from that collection | Browser, signed in |
| `wttj-jobs-to-tracker` | "Check Welcome to the Jungle" | Roles from your matches | Browser, signed in, matching set up |
| `wellfound-jobs-to-tracker` | "Check Wellfound" | Roles from its lists for your titles and places | Browser, signed in |
| `cord-jobs-to-tracker` | "Check Cord" | Roles from the feed, and company messages waiting for your reply | Browser, signed in |
| `haystack-jobs-to-tracker` | "Check Haystack" | Roles from your feed and inbox | Browser, signed in |
| `hn-hiring-to-tracker` | "Check Hacker News hiring" | Roles from this month's "Who is hiring?" thread | Nothing extra |

The sweep asks once which boards to run and which you are signed in to. Name the boards to skip the question: "check Indeed and Hacker News".

## Prepare an application

These fill the form and stop on the final review page. You read it, and you click submit.

| Skill | Say | What you get | Needs |
|---|---|---|---|
| `job-pick-and-prepare` | "Prepare my next application" | The strongest role in your queue, its CV tailored from `master.md`, its form filled and checked, left at review | Browser |
| `job-tailor-resume-prepare` | "Tailor my resume for J-001" | A role-specific Markdown CV, plain-text CV and ATS-clean PDF built strictly from `master.md` and checked against your rules | Nothing extra (Chrome/Chromium for PDF) |
| `job-batch-prepare` | "Batch-prepare my top 5 applications" | Live ATS checks, form crawls, per-job tailored PDFs, custom answers, and one consolidated missing-facts interview across the top N roles | Browser optional (for form fill) |
| `linkedin-easy-apply-prepare` | "Find and prepare a LinkedIn Easy Apply" | A fresh Easy Apply role tracked, CV tailored, and its form filled, left at review | Browser, signed in |

When a form asks something your profile does not answer, the agent asks you, and saves a reusable answer as a confirmed fact (and updates `data/user.md`) so it does not ask twice. After you submit, tell the agent, or let `job-email-tracker` find the receipt: a role is marked Applied on the site's own confirmation, not because a form was filled.

## Tools

| Skill | What it is |
|---|---|
| `job-sync-markdown` | Keeps `data/user.md`, `data/resumes/master.md`, and per-role `.md` files synced with the local database. |
| `porch-mail` | Porch Mail's own guide for agents. `job-email-tracker` uses it; you can also ask the agent to search or triage mail directly. It cannot send. |

## What no skill does

- Submit an application.
- Accept terms, a privacy notice, a declaration or consent to data processing, or answer a voluntary demographic question for you.
- Send a message, a reply, a connection request or an email.
- Solve a CAPTCHA or enter a password. It stops and asks.
- Say something about you that your profile, your resume or you did not supply.

## A day with them

```text
check my job email since yesterday        # outcomes and follow-ups first
check the job boards                      # new roles into the queue
prepare my next application               # one form, filled to review
```

Then open the app: the queue, the follow-ups and the activity on each role show what the agent did, under the name it gave in `X-Actor`.

## Writing your own

Copy a folder in `.agents/skills/`, keep the `name` and `description` frontmatter, and write the steps. Point it at `AGENTS.md` for the shared rules instead of repeating them. A skill whose name ends in `-tracker` is listed under "Find and track roles" in the app, one ending in `-prepare` under "Prepare an application", and anything else under "Tools".
