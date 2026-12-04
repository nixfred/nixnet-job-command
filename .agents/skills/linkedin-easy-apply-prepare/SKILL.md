---
name: linkedin-easy-apply-prepare
description: Find the strongest fresh LinkedIn Easy Apply job that fits the candidate's profile, fill its Easy Apply form up to the review page for the candidate to submit, and track it in NixNet Job Command. Use when the user asks to find and prepare a LinkedIn Easy Apply application, wants a fresh or last-24-hours LinkedIn job prepared, or pastes a LinkedIn jobs search URL and says to prepare it. Use job-pick-and-prepare for roles already in the app, and linkedin-top-applicant-tracker when the user only wants roles tracked.
---

# LinkedIn Easy Apply, prepared to review

Read fresh LinkedIn Easy Apply results, pick one role, fill Easy Apply to its review page, and track it. One application a run unless the user asks for more. **You never submit.** The candidate reads the review page and clicks "Submit application".

## 1. Load the rules

Read the repository's `AGENTS.md` ("Job-search work") and call `GET /api/profile`. `AGENTS.md` sets the consent, demographic and submission rules, and they apply here unchanged. The profile's facts hold the confirmed answers that can be reused.

## 2. Browser

Use the candidate's own signed-in browser. Read `docs/ats-notes.md` for LinkedIn first. If LinkedIn asks for a login, stop and ask the user to sign in.

Read the pages the site shows a signed-in person. Do not call LinkedIn's internal APIs.

## 3. Collect fresh results

If the user pasted a URL:

- one with `currentJobId=<id>` names their choice. Assess that job first, and collect wider results only if it fails the fit check;
- any other search URL: open it as it is.

Otherwise open a jobs search built from the profile: its kinds of role as keywords, one of its locations, posted in the last 24 hours, Easy Apply only. Run it once per location and read two pages of each.

For each card take the job id, title, company, location, pay and badges. An "Applied" badge means LinkedIn already holds an application: skip it. Ask the app about the rest: `GET /api/lookup?url=https://www.linkedin.com/jobs/view/<id>/&company=<company>&role=<title>`.

- `tracked`: skip it.
- `same_company`: read the tracked role. A recruiter may repost one client under a new title, so treat it as the same vacancy unless the location, pay or client clearly differ.

## 4. Pick one role

1. Screen the cards by title, location and pay. Drop roles whose core stack or specialism the profile does not support.
2. Open the three to five strongest and read each advert in full, with "Requirements added by the job poster" and the name under "Meet the hiring team".
3. Judge each against the profile: must-have technologies, seniority, office days and location, pay against the floor, contract or permanent.
4. Choose one. Office days above the candidate's stated preference, a pay choice, or a requirement they have not confirmed are questions for step 6, not reasons to skip.

Tell the user in a line or two which role you picked and why, then carry on.

## 5. Track it and fill Easy Apply

Add the role first, so the work is recorded even if the form is abandoned: `POST /api/jobs` with the fields from the table in `AGENTS.md`, `posting_url` `https://www.linkedin.com/jobs/view/<id>/`, `linkedin_job_id`, `ats: "LinkedIn"`, the advert in `jd`, and the poster stored with `POST /api/jobs/<ref>/contacts`.

Open the job page and start Easy Apply. The dialog is a modal: read the modal, not the page behind it. The usual order:

1. **Contact info**: check email, phone country code and number against the profile, and correct them.
2. **Resume**: if `GET /api/resumes` shows `master_exists: true`, tailor a per-job PDF first via `POST /api/jobs/<ref>/resume/tailor` (grounded strictly in `master.md` and checked by `guard.ok`) and upload that tailored PDF through the modal's file input; otherwise select or upload `default_resume`. Confirm the uploaded file name shown.
3. **Mark as top choice**: leave it unticked.
4. **Additional questions**: LinkedIn prefills answers saved from earlier forms. Check every one against the profile. Answer only from the profile's facts, and keep a list of each question you cannot answer from a source.
5. **Review**: stop here.

Some jobs use one scrolling page with no progress bar and no Review step. Scroll the whole modal and treat that page as the review page.

Run free-text answers through `POST /api/profile/check`. Leave voluntary demographic questions blank. Three different attempts at one field, then stop and report it.

### More than one

When the user asks for several, fill each form to Review in turn, close it with X and choose **Save** (never Discard), then open the next. Ask the questions in step 6 once for the whole batch. Point out same-day roles from one poster that may be the same client, and let the user choose.

## 6. One set of questions, then hand over

Ask once, covering everything:

- **each required answer you could not source**, with options worked out from the profile's dates and roles, showing how you worked them out;
- **each unconfirmed condition**: office days above their preference, relocation, the pay figure.

Enter the answers they give, in their words, and save reusable ones with `POST /api/profile/facts`. Open Review and scroll the whole modal. Then give the candidate the final summary: contact details, resume file name, every screening answer, and the boxes left unticked, including "Follow company".

Tell them the form is on its review page for them to read and submit. Do not click "Submit application". If they would rather finish later, close the modal with **Save**: the job page then shows **Continue** where Easy Apply was.

## 7. Record it

Before the candidate submits: an activity line on the role with the resume used, a table of screening questions with answer and source, the boxes left unticked, and that the form is waiting at review. `PATCH` the role with `next_action: "Read the Easy Apply review page and submit"`.

After the candidate says they submitted, read the job page. When it shows "Application status: Application submitted", or a dialog says the application was sent:

1. `PATCH /api/jobs/<ref>` with `status: "Applied"`, a `follow_up` about two weeks out and a `next_action`.
2. Add an activity line quoting LinkedIn's confirmation.
3. Check `GET /api/lookup` returns this one role for the job link.

If you cannot tell whether it went through, read the job page again. Never submit to find out.

## 8. Report

In a few lines: the role and the recruiter or employer; where the form stands (waiting at review, saved as a draft, or submitted by the candidate, with LinkedIn's confirmation text); every answer on it; what was left unticked; the ref; any fact saved to the profile. Leave the browser on the review or confirmation page.
