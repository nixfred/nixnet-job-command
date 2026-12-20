# Changelog

## 0.9.0 - 2026-12-19

Milestone `milestone/job-command-autopilot-2026-12-19`.

- Autopilot starts paused. It scans public Greenhouse, Ashby and Lever boards and checks eligible queue entries against current employer postings, profile preferences and resume evidence.
- Preview matches without changing jobs. Save, run once, schedule, pause, resume or stop from the new Autopilot page. The tracker stores the schedule, daily preparation attempts and recent results across restarts.
- Matching roles receive tailored documents and answers. The extension can fill one ready form for review. The worker never submits an application.
- Added `GET /api/autopilot` and `POST /api/autopilot` for status, search preferences and controls. See the README for actions and limits.

## 0.8.1 - 2026-12-19

- The apply queue now shows matching roles alongside application materials and actions. Prepare all eligible matches in order, stop between roles and open one ready form for review. Recording an application requires confirmation.
- The queue, packet, extension and command-line filler share readiness checks for status, employer pauses, documents, missing answers and human review. The prepare endpoint accepts `queue_only: true` to skip ineligible or completed roles. Reload the unpacked extension after upgrading.
- Document metadata tracks role changes, missing files and edited resumes. Preparation refreshes untouched custom answers when the posting changes. Unfamiliar uploads and questions about specific experience, citizenship or referral sources require evidence.
- Stats count gaps between job IDs without allocating a list of every unused ID. The command-line filler's `--force` flag now applies only to `--dry-run` inspection.

## 0.8.0 - 2026-12-15

Complete Part 2 automation suite + additional Part 1 defense-in-depth hardening across backend, MV3 extension, Playwright CLI builders, and web cockpit.

- **Bounded Multi-Step Wizard Walker (`extension/content.js`, `builder/form_filler.py`)**: walks multi-page Workday/iCIMS/LinkedIn Easy Apply forms up to 6 steps using a strict Next/Continue allowlist and hard Submit/Apply/Send/Consent denylist; pauses immediately on any blocker, missing required field, consent checkbox, unapproved AI draft, or Review/Submit page; never clicks final Submit.
- **AI Dossier Grounding Guard + Accept-Then-Fill (`app/ai_answers.py`, `app/autofill.py`, `app/server.py`, `web/`)**: pure-stdlib verifier flags unverified URLs, calendar years, percentages, currency figures, explicit employer claims, and `never_say` hits against `master.md`, profile, confirmed facts, and JD. Flagged AI drafts stay out of `field_plan` (`action: "review_ai_draft"`) until approved via `POST /api/jobs/<ref>/answers/approve` or explicitly checked in the HUD preview.
- **Learned Verified Label Mappings (`app/autofill.py`, `app/server.py`, `extension/content.js`, `web/app/identity/page.tsx`)**: learns deterministic `normalized_label -> identity:* | fact:*` mappings from clean verified fills (never consent, EEO, secrets, or AI drafts), with `GET /api/learned-mappings` and `POST /api/learned-mappings/clear` visibility/reset controls.
- **Blocker-Grouped Queue Triage & Shared Missing-Fact Resolver (`app/server.py`, `web/components/apply-queue.tsx`, `web/app/jobs/page.tsx`)**: adds `GET /api/queue/triage` and blocker filter chips (`Ready`, `Missing fact`, `Consent`, `Login/1P`, `CAPTCHA`, `Hand fill`, `Needs prep`, `Closed`) plus an inline shared-missing-fact drawer where saving one fact unblocks every matching role in the queue.
- **Batch Prep + Single Active Review Tab Guard (`builder/auto_prep.py`, `extension/background.js`, `web/components/apply-queue.tsx`)**: adds **Batch prep 5** + **Open next ready** one-tab-at-a-time handoff (and `--open-first-ready` + triage summary line in `auto_prep.py`) so batch runs never tab-bomb your browser.
- **1Password Portal Login Card (Zero Passwords) (`app/onepassword.py`, `app/server.py`, `web/components/tailored-resume.tsx`, `extension/content.js`)**: surfaces matched 1Password Login titles, aligned vault, safe copyable `op item get ... --fields label=username` hints, and `check-login` CLI hints without ever touching passwords.
- **Live DOM Question Labels Sync (`POST /api/jobs/<ref>/questions/sync`, `extension/content.js`, `extension/background.js`)**: POSTs discovered live DOM question labels and options (never typed values; skips password/hidden/secret inputs) back into `job.questions` and refreshes the autofill packet.
- **Per-Field Preview Checklist Before Typing (`extension/content.js`, `extension/background.js`)**: shows `label -> source -> exact value` with checkboxes inside the HUD; automatically pauses with flagged AI/fuzzy rows unchecked by default, plus persistent toggles for always-preview and wizard auto-advance.
- **Additional Part 1 Hardening**: disabled `autoStart` on untrusted `#njc_ref=` URL hashes, closed remaining one-sided substring matchers in `autofill.py` and `content.js`, blocked secret-looking questions on `POST /api/profile/facts`, skipped consent/EEO/unapproved AI fields in live AI pre-scan, aligned `client_sync_command` default vault to `"Identity"`, and added subframe domain guards to `builder/form_filler.py`.
- **Second 4-Way Adversarial Bug Hunt Hardening Pass (Backend, Extension/Autofill, Frontend, Cross-Model)**:
  - **Backend**: closed secret-write bypasses (`topic`, `profile_facts`, `CONCEALED`/`NOTES` sync, `user_md` export/parse, secret token regex), hardened `op_hint`/CLI commands with `shlex.quote` + `--` and shared-ATS-host exclusion, fixed sponsorship vs work-auth topic ordering and tech-specific years non-fabrication, hardened AI grounding URL/employer verification and forced deterministic fallbacks to `needs_review: true`, emitted `match_kind` on `field_plan` and strictly gated learned mappings (`SAFE_LEARNABLE_IDENTITY_KEYS`, `verified === true`, never substring/flagged), unified triage & `clear_hand_fill`, added per-`ref` `RLock` around prepare/tailor/probe/draft, unlocked `/api/jobs/<ref>/onepassword` from the global DB lock, and hardened SSRF checks (`fec0::1`, malformed ports, `ProxyHandler({})`, capped redirect drain, isolated headless temp profile).
  - **Extension & CLI Builders**: mounted the HUD inside a closed `ShadowRoot` with `ev.isTrusted` gating, enforced tab-level authorization on all worker messages (`assertAuthorizedTab` + popup `AUTHORIZE_TAB_JOB`), removed `web_accessible_resources` exposure of `config.json`, restricted `/api/lookup` fallback to tracked/ATS hosts with sensitive query params stripped, fixed `autoStart` reload leak while preserving initial ATS iframe handoff, added `LAUNCH_APPLY` mutex, blocked `<button type="submit">` outside verified wizard footers + email-first login gates + synthetic option-index collisions (`idx` instead of `value`), fixed preview checked-state & `canAdvance` checks, added radio/listbox/Ashby-toggle parity to `builder/form_filler.py`, and hardened `builder/auto_prep.py` & `builder/onepassword_sync.py`.
  - **Web Cockpit**: eliminated the `AnswerCard` edit+approve race (`onApprove(liveText)` on both `/job` and `/queue`), fixed `gcalLink` crash on non-ISO `interview_at`, wired `clear_hand_fill` and split non-blocking LLM warnings from `HAND FILL REQUIRED`, hardened `batchPrepTop` (double-click lock, unmount guard, closed/failed counters, starvation prevention) and `openNextReadyOneTab`, fixed shared-facts Hide toggle, stale queue filter bypass on `/queue?ref=...`, `--destructive-foreground` contrast, compact header button layout, and sticky rail scrolling on shorter viewports.

## 0.7.3 - 2026-12-12

Security & reliability hardening from full cross-model code audit across the MV3 extension, SSRF fetcher, Identity settings, autofill matching, 1Password CLI, and cockpit launch flow.

- **Extension Bridge & Service Worker Hardening (`extension/jcc-bridge.js`, `extension/background.js`, `web/lib/api.ts`)**:
  - Removed the `document.title` substring heuristic and gated `jcc-bridge.js` message listeners strictly behind `data-njc-app="1"` / `meta[name="njc-app"]` with same-origin `postMessage`.
  - Restricted `SET_SERVER_URL` origin changes to the extension popup (and required a verified `/api/health` response before persisting); restricted `LAUNCH_APPLY` to the popup or the already-saved JCC origin; validated `http(s):` on `applyUrl`; ignored `njc_server` in URL hashes; enforced exact `pendingApply.tabId` matching so another tab can never inherit a handoff.
- **Extension Consent-Plan & Subframe Safety (`extension/content.js`, `extension/popup.js`)**:
  - Preserved empty server `field_plan` stop actions (`human_consent`, `skip_voluntary`, `ask_human`, `upload`) in `resolveFieldPlan` so the extension never falls through to guessing over a server safety decision.
  - Restricted subframe autofill strictly to known ATS embed domains or same-registrable-domain frames of the top tab (preventing candidate PII from ever touching third-party chat/analytics iframes).
- **SSRF Defense-in-Depth (`app/ats_fetch.py`)**:
  - Unwrapped IPv4-mapped IPv6 (`::ffff:100.64.x.x`), 6to4, and Teredo addresses in `_is_public_ip()` so Tailscale CGNAT and private ranges cannot bypass IPv6 checks.
  - Added `_PinnedHTTPHandler` / `_PinnedHTTPSHandler` so `urllib` connects exclusively to pre-validated public IPs while preserving original `Host` headers and TLS SNI (closing DNS-rebinding TOCTOU).
  - Made headless Chromium DOM probing strictly opt-in (`NJC_ENABLE_HEADLESS_PROBE=1`, default OFF) so untrusted live URLs are never handed to `--no-sandbox` Chromium by default.
- **Secret Guard, Short-Answer Guard, 1Password Strictness & Blocker Stop (`app/server.py`, `app/user_md.py`, `app/onepassword.py`, `builder/onepassword_sync.py`, `app/autofill.py`, `web/components/tailored-resume.tsx`)**:
  - Rejected secret-looking identity fields (`Password`, `PIN`, `SSN`, `Token`, `API key`, concealed types) with HTTP 400 on `POST/PATCH /api/settings` and filtered them defensively in `user_md.py` export.
  - Required both live labels and stored `job_answers` questions to be at least 12 characters before allowing substring containment matching (preventing short answers like `"Visa"` from hijacking longer screening questions).
  - Returned an explicit error when `read_identity_fields(..., item_ref=...)` does not match an item instead of silently falling back to `items[0]`, and aligned `builder/onepassword_sync.py`'s default `--vault` with `CFG.identity_vault`.
  - Stopped **Prepare & Autofill** loudly when prep reports `hand_fill_needed` / `fill_mode: "hand_fill"` instead of auto-launching the extension onto a blocked role.

## 0.7.2 - 2026-12-11

Automatic ATS board discovery for LinkedIn/aggregator roles, LinkedIn public guest JD/status extraction, and headless Chromium DOM pre-crawling.

- **Direct ATS Board Discovery (`app/ats_fetch.py: discover_company_ats_job`)**: when probing LinkedIn, Built In, Lensa, or Dice links, automatically queries official public Greenhouse, Ashby, and Lever board endpoints with strict title + region guards (preventing EMEA/APAC mismatches on US roles) to upgrade aggregator links directly into the employer's live ATS form URL and complete question schema.
- **LinkedIn Public Guest JD & Status (`app/ats_fetch.py: fetch_linkedin_guest`)**: when no public ATS board matches a LinkedIn role, pulls full JD text, live/closed status, and Easy Apply vs Offsite classification from LinkedIn's unauthenticated guest snippet (429-safe, never bypasses logins or CAPTCHAs).
- **Headless Chromium JS DOM Pre-Crawler (`app/ats_fetch.py: probe_dom_with_chromium`)**: for JS-only direct career pages returning zero static HTML inputs, runs SSRF-validated local headless Chromium (`--disable-gpu`) to render form controls and uncover embedded Greenhouse/Ashby/Lever iframes.

## 0.7.1 - 2026-12-09

Grounded AI pre-scanner for open-ended form questions and live ATS field-mapping/autofill fixes.

- **AI Pre-Scanner & Open-Ended Question Drafting (`app/ai_answers.py`, `POST /api/jobs/<ref>/draft-answers`)**: configurable `[llm]` section in `config.toml` (any OpenAI-compatible local Ollama/vLLM or cloud endpoint, pure stdlib). Automatically runs during `POST /api/jobs/<ref>/prepare` and live inside the Chrome extension (`DRAFT_OPEN_QUESTIONS`) to pre-draft grounded, first-person answers for open-ended application questions (such as *"Why do you want to work at <Company>?"*, client discovery questions, and technical project walkthroughs) strictly from verified `master.md` + `profile.json` facts, enforcing `never_say` rules, length limits, and hard exclusions (never drafts legal consents, voluntary EEO, identity fields, or immigration/salary facts).
- **Field Mapping, URL Hygiene & Greenhouse React-Select v5 Fixes (`app/autofill.py`, `extension/content.js`)**:
  - Skips hidden helper inputs (`input_hidden`, `latitude`, `longitude`) so Greenhouse geolocation fields no longer pollute `missing_facts`.
  - Maps `"Legal Name (if different than above)"` to `legal_name` ahead of generic name checks, maps combined `"LinkedIn profile, personal website or blog"` questions to the candidate's main `website`, matches `"immigration sponsorship"` variants cleanly, and defaults `"How did you hear about this job?"` to `"LinkedIn"`.
  - Clears inputs before writing via standard `Event("input")` (avoiding doubled LinkedIn slugs like `/in/handlehandle`), sanitizes stale `/ai/` website suffixes, checks React-Select v5 portal listboxes immediately before typing for reliable Yes/No selection, and runs a delayed `+2.2s` readback self-heal guard against slow async ATS resume parsers.
- **UI (`web/components/tailored-resume.tsx`)**: adds one-click **Draft AI answers** button alongside **Probe form** and **Prepare & Autofill**.

## 0.7.0 - 2026-12-09

Multi-client Tailscale architecture, universal pre-connect form inspection, 1-click Prepare & Autofill browser extension (with CV + Cover Letter PDF auto-attachment), cross-machine 1Password identity sync, loud hand-fill failure reporting, and a full security/correctness audit across backend, frontend, and CLI builders.

- **Universal Pre-Connect Form Inspector (`app/ats_fetch.py`, `POST /api/jobs/<ref>/probe`)**: extends official ATS crawling to EU Greenhouse, EU Lever, Ashby GraphQL `ApiJobPosting.applicationForm` (exact required/optional fields and dropdown choices), Lever `/apply` HTML forms, Workable, and SmartRecruiters, plus an SSRF-safe universal HTTP redirect/HTML probe for Workday, iCIMS, LinkedIn, and custom company sites. Classifies each role into `auto_ready`, `needs_prep`, `needs_answers`, or `hand_fill` with explicit reasons before opening a browser. Guessed `?gh_jid=` slugs no longer falsely mark live jobs closed on 404.
- **1-Click Chrome/Brave/Edge MV3 Autofill Extension (`extension/`, `GET /api/extension/bundle.zip`)**: downloadable directly from Settings with the server URL pre-stamped. Works from any Tailscale/LAN client. Clicking **Prepare & Autofill** prepares custom CV + Cover Letter PDFs, opens the live application tab, fetches both PDFs in the background service worker (bypassing page CORS), injects them via `DataTransfer` + `DragEvent('drop')`, waits for async ATS resume parsers, fills fields across React `_valueTracker`, React-Select/Workday comboboxes, Ashby toggles, Shadow DOM, and iframes, runs a full readback verification audit, and always stops cleanly at final Review (never submits, never accepts legal/privacy/arbitration consents, never fills voluntary EEO, never touches CAPTCHAs).
- **Fail-Loudly Hand-Fill Triage (`POST /api/jobs/<ref>/fill-report`, UI `/`, `/queue`, `/jobs`, `/job`)**: whenever autofill hits a login wall, CAPTCHA, unfillable custom widget, missing required fact, or readback mismatch, it reports loudly back to the tracker, flags `hand_fill_needed = true`, updates `next_action`, and surfaces the role in Today's **Needs you** panel, the Apply Queue triage bar (`All · Auto-ready · Needs prep · Hand fill`), and Pipeline filters.
- **Cross-Host Shared Resumes & Multi-Machine 1Password (`app/resume.py`, `app/onepassword.py`, `builder/onepassword_sync.py`)**: strips host-specific absolute paths from `.meta.json` and re-derives paths dynamically so a shared NAS/SMB/NFS `resumes_dir` works identically across macOS and Linux clients; ignores macOS `._*` AppleDouble dotfiles; adds `client_resume_root`, `public_url`, `allowed_origins`, `bind_device` (Linux `SO_BINDTODEVICE`), `GET /api/resumes/default`, `?download=1`, `GET /api/onepassword/status`, `POST /api/onepassword/sync` (non-secret Identity fields only; passwords/OTPs stripped), and `GET /api/jobs/<ref>/onepassword`.
- **Reliability & Security Audit Fixes (`app/`, `web/`, `builder/`)**: guarded `init()` so a populated database is never re-seeded; atomic temp-file staging for Chromium PDF rendering (never serves a stale PDF on failure); unlocked global `_lock` during slow crawls/probes/PDF renders; fixed cover letter paragraph breaks, O(N^2) company-policy indexing, option matching (`Georgia`/state-code guards), `"Resume URL"` misclassification, strict allowlisted extension CORS, remote `reveal` gating, CSV formula neutralization, Playwright multi-frame/Shadow-DOM/readback autofill (`builder/form_filler.py`), `TrackingField` focus loss on `/job`, queue state isolation across roles, and SWR error alerts.

## 0.6.1 - 2026-12-04

- **Reveal tailored CV in Finder / folder (`app/resume.py`, `app/server.py`)**: adds `POST /api/jobs/<ref>/resume/reveal` and optional `reveal: true` on `POST /api/jobs/<ref>/resume/tailor` and `/prepare` (default `false` for API/batch scripts; enabled on UI clicks). Opens macOS Finder (`open -R`), Windows Explorer (`explorer /select,`), or Linux desktop file managers (`FileManager1.ShowItems` / `xdg-open`) with the exact tailored PDF highlighted, restricted strictly to files inside `resumes/tailored/`
- **Tailored CV card UX (`web/components/tailored-resume.tsx`)**: displays an unmistakable active upload filename + full disk path bar with a one-click `Show in Finder` (or OS-appropriate) button, and puts a prominent primary **Apply ↗** button right next to **Re-tailor CV** (also ticking step 1 on `/queue`)

## 0.6.0 - 2026-12-04

Deep plain-text automation: per-job tailored resumes from a single `master.md`, a living `user.md` candidate dossier, official public ATS crawling, pre-flight Application Packets, batch prep, and a live Chrome/Brave form filler that stops cleanly on the Review page.

- **Plain-text Master CV & Per-Job Resume Tailoring (`app/resume.py`, `builder/resume_tool.py`)**: keep one plain-text Markdown master CV (`data/resumes/master.md`, template at `resumes/master.example.md`) with tagged accomplishment bullets, projects, skills, and headline/summary variants. For any role, `POST /api/jobs/<ref>/resume/tailor` detects the role archetype (`fde`, `sa`, `se`, `ce`, `devrel`, `ai-infra`, `consult`), builds a JD keyword match/gap matrix, re-orders verified bullets/projects/skills into a per-job editable `.md` + `.txt` + ATS-clean single-column `.html` + selectable-text `.pdf` (compiled via local headless Chrome/Chromium/Brave with zero pip dependencies), checks every claim with a Truth & Profile-Rule Guard (`never_say` phrases, no unverified employers/years), optionally builds a matching cover letter PDF, and updates `resume_version`. Any tailored `.md` can be edited in the UI or by an agent and rebuilt to PDF in under a second. Optional `--llm-url` / `--llm-model` on `builder/resume_tool.py` lets a local OpenAI-compatible model sharpen wording under the same mandatory Truth Guard
- **Living `user.md` Candidate Dossier (`app/user_md.py`)**: `GET /api/user.md`, `POST /api/user.md/export`, and `POST /api/user.md/sync` keep `data/user.md` (template at `user.example.md`) synchronized with identity, target fit, standing rules, and confirmed screening answers. Saving a new fact or rule (`POST /api/profile/facts`, `/rules`) refreshes `data/user.md` automatically
- **Official Public ATS Crawler (`app/ats_fetch.py`)**: `POST /api/jobs/<ref>/crawl` queries documented public JSON APIs for Greenhouse (hosted boards and `?gh_jid=` embeds), Ashby, and Lever to check live status, pull full JDs and exact form question schemas (including dropdown options), and refresh custom answers without opening a browser
- **Pre-Flight Application Packet & One-Call Prepare (`app/autofill.py`)**: `GET /api/jobs/<ref>/packet` maps every known form field to its verified source (identity with ATS-appropriate legal vs preferred name, confirmed facts, answer library, custom answers, tailored PDF path), separates human-only gates (consent, voluntary EEO, Submit), and lists missing required questions. `POST /api/jobs/<ref>/prepare` runs crawl + tailored CV + custom answers + packet in one call
- **Batch Prep & Live Browser Form Filler CLIs (`builder/auto_prep.py`, `builder/form_filler.py`)**: `auto_prep.py` prepares the top N queued roles and prompts once for any missing required screening facts. `form_filler.py` connects to your signed-in Chrome/Brave over CDP (`--cdp`) or persistent profile via Playwright, uploads the tailored PDF, fills verified fields with React/ATS-safe 3-method readback, saves a verification screenshot and activity note, and refuses to click Submit, accept consent, fill voluntary EEO, or touch CAPTCHAs
- **Agent Skills & UI**: adds `job-tailor-resume-prepare`, `job-batch-prepare`, and `job-sync-markdown` under `.agents/skills/`, upgrades `job-pick-and-prepare` and `linkedin-easy-apply-prepare` to tailor per-job CVs and pull fill packets, adds a `Tailored CV & Pre-flight` card with inline `.md` editor to `/job` and `/queue`, and adds `user.md` / `master.md` controls to `/data`
- Includes the earlier Unreleased PR #10 changes below:

- Agent skills ship with the repo. A root `AGENTS.md` gives an agent the rules (use only what the profile supports, never submit, never accept consent, never message anyone), the API and how to write a role. `.agents/skills/`, linked as `.claude/skills/`, holds thirteen skills: `job-link-to-tracker`, `job-email-tracker`, one per job board (`indeed-jobs-to-tracker`, `linkedin-top-applicant-tracker`, `wttj-jobs-to-tracker`, `wellfound-jobs-to-tracker`, `cord-jobs-to-tracker`, `haystack-jobs-to-tracker`, `hn-hiring-to-tracker`), `job-boards-to-tracker`, which runs the board skills as one sweep with one report, and `job-pick-and-prepare` and `linkedin-easy-apply-prepare`. The two that fill forms stop on the review page. `job-email-tracker` reads mail through Porch Mail when it is installed, and otherwise through whichever mail tool is connected. `porch-mail` is Porch Mail's own agent guide, shipped so the email skill has it to hand
- Finding the skills: `docs/skills.md` says how to set them up, what to say for each one and what none of them does. A new Settings → Agent skills page lists the skills that are in the repo, each with its command to copy, and shows whether the profile is still the example. `GET /api/skills` reads the names and descriptions from `.agents/skills/*/SKILL.md`
- `docs/ats-notes.md`: dated notes on how individual job sites and application forms behave (Ashby, Dover, LinkedIn, Indeed, Wellfound, Cord, Haystack and others)
- `GET /api/lookup?url=&company=&role=` answers "is this role already tracked?": `match` is the tracked role for that posting and `same_company` lists every role at that company. A link's query is kept where it names the posting (`viewjob?jk=…`, `item?id=…`) and tracking parameters are ignored
- `GET /api/profile` includes `default_resume`

- Roles as Markdown files. The database stays the store; each role can be written as one `.md` file (YAML frontmatter for the fields, then Summary, Requirements, Gaps, Application notes, Activity, Interview notes and Original job description) and read back
- `POST /api/export/markdown` writes one file per role, in a folder per status, into `markdown_dir` (config or `NJC_MARKDOWN_DIR`; default `data/markdown`). A request cannot name a path. Files the app wrote before and no longer needs are removed; any other file in the folder is left alone. `GET /api/export.md?ref=<ref>` returns one role, and without `ref` every role in one download
- `POST /api/import/markdown {"files":[{"name","text"}], "dry_run", "overwrite"}` reads one role per file. It needs only a company and a title, and also reads a hand-kept tracker: lowercase statuses (`interested`, `applied`, `recruiter-screen`, `no-response` and so on, or the folder name), `salary_min`/`salary_max`/`salary_currency`, `job_url`, `interest` out of 10, `tags`, and dated lines under Activity. A file matching a tracked role (its `ref`, the same file name, the same posting, or the same company and title) updates it with the rules of `/api/import`; the rest are added. A section with no field of its own is kept in the notes
- `builder/markdown_tool.py export` and `import <folder> [--dry-run] [--overwrite]` do both from the command line; the Data page has a button for each
- The job page shows a role's `requirements` when it has them

- Profile rules: `profile.json` takes a `rules` list (standing instructions, each with optional `never_say` phrases) and a `facts` list (short confirmed answers with a `confirmed` date). More can be added in the app; those are kept in settings as `profile_rules` and `profile_facts`, and a fact saved in the app replaces a `profile.json` fact with the same question
- `GET /api/profile` returns the profile, the rules and the facts in one read, for an agent to load before it writes anything. `POST /api/profile/check {"text"}` lists any forbidden phrase in a draft (whole words, any letter case). `POST /api/profile/facts {"q","a"}` saves a confirmed answer dated today, and `POST /api/profile/rules {"rule","never_say"}` adds a rule
- Custom answers: a generated answer that uses a `never_say` phrase is marked Needs review with a note naming the phrase
- UI: a Profile rules page under Settings to read, add and remove rules and confirmed answers. `profile.example.json` ships a few of each

- Three new statuses. **On hold**: a saved role with a blocker, recorded in `hold_reason`; it leaves the apply queue but is not closed. **Recruiter screen**: the first call after applying; it counts as moving in the funnel, the Today pipeline and Referrals. **No response**: applied and never heard back. All three work with `PATCH /api/jobs/<ref>` and `GET /api/jobs?status=`, and Recruiter screen and No response count as "applied or later" for the duplicate guard
- `no_response_days` (config, or `NJC_NO_RESPONSE_DAYS`; default 0, which is off): an Applied role with nothing heard for that many days moves to No response, once a day and at startup, with actor `auto` in the timeline. An activity entry counts as hearing something, and a follow-up date still ahead keeps the role where it is. `POST /api/no-response/sweep` runs it now. `date_applied` is kept, so Progress and company limits do not change
- Activity log: dated free-text notes on a role. `POST /api/jobs/<ref>/activity {"text", "date"}` adds one (date defaults to today), `GET` lists them, and `GET /api/jobs/<ref>` and the JSON export include them as `activity`. Entries are never edited or deleted, and a PATCH cannot change them. Import adds entries it does not already have
- `next_action`: a text field beside `follow_up`. `/api/stats` `followups` now lists roles with a follow-up date or a next action (dated ones first) and carries `next_action`; the Today page shows it under "needs you"
- UI: the new statuses on the job page and the Jobs filter, an On hold and a Next action banner, "Next action" and "On hold because" fields in Tracking, and an Activity card on the job page
- The CSV export gains `next_action` and `hold_reason`. Import no longer stores computed fields (`history`, `screenshots`, pause state and the like) when an export is imported back

- Alerts: the title triage rules can come from config (#8). An optional `[alerts]` section in `config.toml` sets the target titles that join the apply queue (`[alerts.main]`, with its own `no_match_reason`), changes or turns off a built-in Stretch rule by name (`junior`, `clearance`, `agency`, `leadership`; `enabled = false`, or an `unless` exception), and adds new Stretch rules. With no section, triage is exactly what it was. A pattern that does not compile is reported at startup and ignored, so it cannot break an ingest. No API change
- Alerts: pay lines in pounds and euros are read from LinkedIn and Built In alerts (`£70K/yr - £90K/yr`), not only dollars, and no longer end up as the location
- Config: on Python 3.9 and 3.10 the built-in reader now applies backslash escapes in double-quoted strings, as `tomllib` does, so a pattern reads the same on every Python. Single-quoted strings are taken as written

## 0.5.1 — 2026-11-30

Thanks to @charles-hood (PRs #4 to #6: dashboard timezone, alert docs, answers without posting text) and @perminder-klair (PR #7, the 0.3.8 security fixes), merged today.

- STAR: a role can be starred so it never gets lost. `starred` is a real boolean on every job (false by default), returned by `GET /api/jobs` and `GET /api/jobs/<ref>`, set with `PATCH /api/jobs/<ref> {"starred": true|false}`, and filterable with `GET /api/jobs?starred=1`
- Starred roles always sort first, above HOT and above the `newest_best` score, in both queue orders, and keep that place through every re-score and `queue_rank` renumbering. Only the web app can move a starred role to Stretch; an API caller with another `X-Actor` gets a 400
- UI: a gold star toggle on every row of the Jobs list, on the job page and on the apply queue card; a ★ Starred page in the nav; a "Starred only" filter on the Jobs list. The Jobs list "fit" filter also redraws on change now
- Fix: a partial PATCH can no longer touch the computed fields `company_paused`, `pause_until` and `pause_reason` (they come from the company skip list and apply limits), and `GET /api/jobs/<ref>` and the PATCH answer now include them, so a single job shows the same pause state as the list

## 0.5.0 — 2026-11-29

A redesign of the UI. Same server, API and database; nothing to migrate.

- Six tabs, each on a number key: today (1), queue (2), pipeline (3), progress (4), answers (5), settings (6). Stretch lives under queue, the job page and Referrals under pipeline, and 1Password identity, company limits, data and feedback under settings
- Today replaces the dashboard: the next role with its answers, contacts and resume checked, a 14-day streak, what needs you, and a first-run setup checklist (profile, goal, identity, first real role, clearing the example roles, first apply session). The checklist ticks the goal and identity steps for anyone who has already applied to a real role, and can be hidden
- ⌘K opens a command bar: jump to a page, find a role, set a goal, or paste a job link. Pasting a link anywhere outside a text box opens Add a role
- The queue is three columns: the steps on the left, answers in the middle (`c` copies the next one), the brief and contacts on the right
- A terminal-style look with bundled Inter, Space Grotesk and JetBrains Mono, so it still works offline
- `/api/stats` reports a `setup` block (example profile, example and real roles, real applications) for the checklist
- Fix: the root `.gitignore` rule `data/` also matched `web/app/data/` and `app/static/data/`, so the Data page's source was never committed and a fresh clone built without it. The rule is now `/data/`

## 0.4.0 — 2026-11-29

A new UI. Same server, same API, same database: nothing to migrate, and `make run` still needs only Python.

- The UI is rebuilt in Next.js (TypeScript, Tailwind, shadcn/ui) from source in `web/`, and ships prebuilt in `app/static/`. Every page and action carries over. Node is needed only to change the UI; see `web/README.md`
- Pages have real addresses: `/queue`, `/jobs`, `/job?ref=J-001` and so on. Old `#/queue`, `#/queue/J-001` and `#/job/J-001` bookmarks redirect
- Company apply limits move from Data & API to their own Limits page
- The Progress card shows daily applications and the running total as two charts instead of one chart with two y-axes, which was easy to misread. Charts have hover tooltips
- Browser `confirm()` and `prompt()` pop-ups are now in-app dialogs. The amber review label reads "Needs review"
- `static_overlay` still replaces individual files such as `logo.svg` and `favicon.svg`, but no longer the UI's scripts or styles, which are now a compiled build. A custom `favicon` setting is applied at runtime
- Server: pages resolve by path (`/queue` serves `queue.html`), unknown paths get the UI's 404 page with status 404, hashed UI assets are cached (`immutable`) while pages and the API stay `no-store`, and `.txt` is served as `text/plain`
- New `dev_origins` setting (or `NJC_DEV_ORIGINS`) for a UI dev server that proxies `/api`: extra origins allowed to write, loopback `http(s)` only. `NJC_STATIC_OVERLAY` sets `static_overlay` from the environment
- CI: server tests on Python 3.9 and 3.13, and a UI job that lints, typechecks and fails when the committed `app/static/` does not match a fresh build

## 0.3.8 — 2026-11-28

Security fixes. Upgrade if you run the app in a browser you also use for the web.

- Cross-site writes are refused. A browser lets any web page send a plain-text POST to `localhost` without asking first, and the server read every body as JSON, so a page you visited could add jobs, change settings or overwrite answers. Writes that carry an `Origin` header must now come from the app's own origin; requests without one (curl, agents, scripts) work as before
- DNS rebinding is blocked. Requests whose `Host` is not localhost, a bind address or a name in the new `allowed_hosts` setting get 403. Add your tailnet or LAN name to `allowed_hosts` if you open the app by name
- Refs may only use letters, digits and `-`, and answer ids also `_` (max 64). Create returns 400 and import lists what it skipped under `rejected`
- The front end escapes every ref and id it writes into the page, and links from job data open only as `http(s):` or `mailto:`, never `javascript:`. Together with the fixes above, this closes a path where a crafted job could run script inside the app

## 0.3.7 — 2026-11-26

- Queue order: new `queue_order` setting. `"manual"` (the default) keeps the stored order. `"newest_best"` ranks every role by fit score plus a freshness bonus on every read, with HOT roles always first, so a new strong role rises and a stale one sinks without hand re-ranking. Unscored roles use a tier stand-in; "posted" dates, LinkedIn relative ages ("2 weeks ago") and the day we found the role are all understood
- The job page shows the live queue number

## 0.3.6 — 2026-11-25

Three community fixes from @charles-hood, merged as PRs #1 to #3. Thank you.

- Config: on Python 3.9 and 3.10 the built-in config reader no longer splits quoted values on commas or cuts them at a `#` (for example `"Portland, OR"` stays one item)
- Alerts: roles read from Dice and Built In emails are labelled "Dice job alert" and "Built In job alert" instead of "LinkedIn job alert"; a `source` sent in the ingest request still wins
- README: the quick start `cd` matches the cloned folder name

## 0.3.5 — 2026-11-25

- The Apply queue and Dashboard no longer list companies you skipped (paused). They were one banner card each and pushed the first role off the screen. Apply-limit banners (for example 3/3 used) still show. A skipped company's roles still leave the queue, the header count still says how many are paused, and Resume company stays on that company's own job page

## 0.3.4 — 2026-11-25

- The space-and-punctuation-ignoring search pass now runs only when the search text itself has a space or punctuation, so a short word such as "neo" no longer matches across word boundaries

## 0.3.3 — 2026-11-25

- Jobs: the status, fit, source and tier dropdowns are no longer remembered between
  visits, so a filter left over from earlier (for example "To apply") can never
  hide a role you applied to. Only the search text and sort order are kept
- Search ignores spaces and punctuation as a second pass, so "neo 4j" and
  "neo-4j" find "Neo4j"

## 0.3.2 — 2026-11-25

- Job alerts now read Dice and Built In emails as well as LinkedIn. Send the email
  text to `POST /api/alerts/ingest`; the app picks the reader from the body
- Two postings with the same title and different links (Dice ids, Built In ids)
  both appear. A title match still means "already tracked" only for roles you
  applied to or closed, roles with the same link, or curated roles that have no
  alert id to compare

## 0.3.1 — 2026-11-25

- Job alerts: a LinkedIn job id is now authoritative. Two postings with the same
  title (one per city) are two roles and both appear; before, the
  company-plus-title rule folded them into one. A title match still counts as
  "already tracked" when the tracked role is one you applied to or closed, has
  the same apply URL, or came from a source with no LinkedIn id to compare

## 0.3.0 — 2026-11-25

Job alerts flow into the app, and a search that dead-ended after you applied is fixed.

- Job-alert intake: `POST /api/alerts/ingest` takes alert email text (LinkedIn
  digests) or already-parsed roles, dedupes against every tracked role in any
  status (LinkedIn job id, apply URL, or company plus near-identical title),
  triages by title into the apply queue or Stretch with a reason (clearance and
  staffing-agency titles go to Stretch), and records
  which emails it has read (`GET /api/alerts/seen`). `dry_run` previews. New
  `alert_seen` table; the old app can still open the database
- Search fix, Apply queue and Stretch: the queue lists only roles still to apply, and the
  search text is remembered between visits, so searching a company you had just
  applied to (for example "acme") showed "No matches" even though the role
  was tracked. Both queues now show an "Also tracked, not in the queue" card
  with every match that already left it (applied, closed, paused or in the other
  queue), each with its status and a link, plus an "Open all in Jobs" button
- Jobs: the status, fit, source and tier filters are remembered too. When they
  hide roles that match your search, a note now says how many and offers
  "Clear filters"
- The queue's no-match page now says which queue it searched

## 0.2.0 — 2026-11-25

Brings the repo up to the private Job Command Center 1.6.1 behavior so one
code base can run a real, already-populated database.

- Hot leads: `hot`, `due_at`, `due_label` fields, a HOT badge, sort-first in the
  queue, searchable, and a due callout on the job and queue cards
- Config: `db_file` (keep an existing database name), `seed_path = "none"`,
  `first_name`, `logo`, `favicon`, `static_overlay`, `default_resume`,
  `resume_note`, `timezone_label`; `index.html` is templated from config
- Answers table works with both `needs_review` and the older `fred_decides`
  column, and the API returns both names, so an existing database needs no
  migration and the old app can still open it for a rollback
- Progress page: the first stat tile now reads "Since <your start date>" instead of a fixed date
- Screenshots regenerated from the fictional example seed
- Tests no longer read a local `config.toml`; new tests for HOT, the legacy
  column and seed-off

## 0.1.0 — 2026-11-25

First public-shaped release of NixNet Job Command, generalized from the
private Job Command Center (v1.6.0) so anyone can run it locally.

- Apply queue, Stretch lane, custom answers, receipt links, company limits
- Progress graph with a daily goal, streak, best day, and a share card
- Who-to-contact cards, duplicate detection, search, and a local answer library
- Profile, proofs, fit rules and daily goal are config- and data-driven
- Example seed (Acme Cloud and friends) so the app runs on first boot
- `make setup`, `make run`, `make test`, plus systemd and launchd examples

