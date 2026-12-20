#!/usr/bin/env python3
"""Boot the server on a temp database and hit /api/health, /api/jobs, /api/progress."""
import json
import os
import socket
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "app"
sys.path.insert(0, str(APP))


def _free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


class ApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="njc-test-")
        data = Path(cls.tmp.name) / "data"
        data.mkdir()
        cls.port = _free_port()
        os.environ["NJC_ROOT"] = str(REPO)
        # Hermetic: never pick up a local config.toml with real settings.
        os.environ["NJC_CONFIG"] = str(REPO / "config.example.toml")
        os.environ["NJC_DB_FILE"] = "njc.db"
        os.environ["NJC_DATA"] = str(data)
        os.environ["NJC_PORT"] = str(cls.port)
        os.environ["NJC_BIND"] = "127.0.0.1"
        os.environ["NJC_PROFILE"] = str(REPO / "profile.example.json")
        os.environ["NJC_SEED"] = str(REPO / "seed" / "example_seed.json")
        os.environ["NJC_TIMEZONE"] = "local"
        import config
        config.CFG.reload()
        import server
        server.apply_runtime()
        server.init()
        cls.server_mod = server
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", cls.port), server.H)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = "http://127.0.0.1:%d" % cls.port
        # Wait until health answers.
        deadline = time.time() + 8
        last = None
        while time.time() < deadline:
            try:
                with urllib.request.urlopen(cls.base + "/api/health", timeout=1) as r:
                    if r.status == 200:
                        return
            except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
                last = e
                time.sleep(0.1)
        raise RuntimeError("server did not start: %s" % last)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.httpd.shutdown()
            cls.httpd.server_close()
        except Exception:
            pass
        cls.tmp.cleanup()

    def get(self, path):
        with urllib.request.urlopen(self.base + path, timeout=5) as r:
            body = r.read()
            ctype = r.headers.get("Content-Type", "")
            if "json" in ctype:
                return r.status, json.loads(body)
            return r.status, body

    def test_health(self):
        status, data = self.get("/api/health")
        self.assertEqual(status, 200)
        self.assertTrue(data.get("ok"))
        self.assertIn("version", data)
        self.assertGreaterEqual(data.get("jobs", 0), 1)
        self.assertEqual(data.get("app_name"), "NixNet Job Command")

    def test_jobs(self):
        status, data = self.get("/api/jobs")
        self.assertEqual(status, 200)
        self.assertIsInstance(data, list)
        self.assertGreaterEqual(len(data), 8)
        refs = {j.get("ref") for j in data}
        self.assertIn("J-001", refs)
        acme = next(j for j in data if j["ref"] == "J-001")
        self.assertEqual(acme.get("company"), "Acme Cloud")
        self.assertNotIn("jd", acme)  # light list omits the job description

    def test_progress(self):
        status, data = self.get("/api/progress")
        self.assertEqual(status, 200)
        self.assertIn("days", data)
        self.assertIn("goal", data)
        self.assertIn("start_date", data)
        self.assertIsInstance(data["days"], list)
        self.assertGreaterEqual(len(data["days"]), 1)
        self.assertGreaterEqual(data.get("total", 0), 1)

    def test_index(self):
        status, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn(b"NixNet Job Command", body)


    def _send(self, method, path, body=None):
        req = urllib.request.Request(
            self.base + path, method=method,
            data=json.dumps(body).encode() if body is not None else None,
            headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read() or b"{}")

    def test_hot_leads_sort_first_and_are_searchable(self):
        self._send("PATCH", "/api/jobs/J-003", {"hot": True, "due_label": "Friday noon"})
        try:
            _, jobs = self.get("/api/jobs")
            self.assertEqual(jobs[0]["ref"], "J-003")
            self.assertTrue(self.server_mod.is_hot(jobs[0]))
        finally:
            self._send("PATCH", "/api/jobs/J-003", {"hot": False, "due_label": ""})

    def test_answers_flag_has_both_names(self):
        _, made = self._send("POST", "/api/answers", {"question": "q", "answer": "a", "fred_decides": True})
        _, rows = self.get("/api/answers")
        row = next(r for r in rows if r["id"] == made["id"])
        self.assertEqual(row["needs_review"], 1)
        self.assertEqual(row["fred_decides"], 1)

    def test_legacy_fred_decides_column_is_detected(self):
        import sqlite3
        c = sqlite3.connect(":memory:")
        self.addCleanup(c.close)
        c.execute("CREATE TABLE answers(id TEXT, fred_decides INTEGER)")
        self.assertEqual(self.server_mod.detect_answers_flag(c), "fred_decides")
        c.execute("DROP TABLE answers")
        c.execute("CREATE TABLE answers(id TEXT, needs_review INTEGER)")
        self.assertEqual(self.server_mod.detect_answers_flag(c), "needs_review")
        # restore for the live test database
        real = sqlite3.connect(self.server_mod.DB)
        self.server_mod.detect_answers_flag(real)
        real.close()

    def test_dashboard_stats_use_the_configured_timezone_date(self):
        # The Dashboard must count "today" the way Progress does: in the configured timezone,
        # not by the host clock. Pretend the configured zone is already on a later date.
        import config, datetime
        later = datetime.date.today() + datetime.timedelta(days=3)
        _, before = self.get("/api/jobs/J-002")
        config.CFG.today = lambda: later
        try:
            self._send("PATCH", "/api/jobs/J-002", {"date_applied": later.isoformat()})
            _, st = self.get("/api/stats")
            _, pr = self.get("/api/progress")
            self.assertEqual(st["today"], later.isoformat())
            self.assertEqual(st["today"], pr["today"])
            self.assertEqual(st["applied_today"], pr["today_count"])
            self.assertGreaterEqual(st["applied_today"], 1)
            self.assertGreaterEqual(st["streak"], 1)
        finally:
            del config.CFG.today
            self._send("PATCH", "/api/jobs/J-002", {"date_applied": before.get("date_applied") or ""})


    def test_stats_report_first_run_setup(self):
        # The Today page's setup checklist reads this: example profile, example jobs vs. real ones.
        _, st = self.get("/api/stats")
        setup = st["setup"]
        self.assertTrue(setup["example_profile"])
        self.assertGreater(setup["example_jobs"], 0)
        before = setup["real_jobs"]
        code, j = self._send("POST", "/api/jobs", {"company": "Setup Co", "role": "Engineer", "source": "LinkedIn"})
        self.assertEqual(code, 201)
        _, st = self.get("/api/stats")
        self.assertEqual(st["setup"]["real_jobs"], before + 1)

    def test_seed_can_be_turned_off(self):
        import config
        os.environ["NJC_SEED"] = "none"
        try:
            config.CFG.reload()
            self.assertIsNone(config.CFG.seed_path)
        finally:
            os.environ["NJC_SEED"] = str(REPO / "seed" / "example_seed.json")
            config.CFG.reload()


    def test_toml_fallback_keeps_commas_and_hashes_inside_quotes(self):
        # Python 3.9 and 3.10 have no tomllib, so config.toml goes through the fallback reader.
        import config
        got = config._parse_toml_fallback(
            'name = "Acme #1"   # trailing comment\n'
            'port = 8742 # comment\n'
            '[fit]\n'
            'locations = ["Remote US", "Portland, OR", \'Austin, TX\']  # comment, with a comma\n'
            'kinds = ["SE", "SA",]\n'
            'empty = []\n')
        self.assertEqual(got["name"], "Acme #1")
        self.assertEqual(got["port"], 8742)
        self.assertEqual(got["fit"]["locations"], ["Remote US", "Portland, OR", "Austin, TX"])
        self.assertEqual(got["fit"]["kinds"], ["SE", "SA"])
        self.assertEqual(got["fit"]["empty"], [])
        # The shipped example reads the same with or without tomllib.
        example = (REPO / "config.example.toml").read_text(encoding="utf-8")
        self.assertEqual(config._parse_toml_fallback(example)["fit"]["locations"], ["Remote US", "Portland, OR"])


    # ---- tracking: statuses, next action, activity log, no-response sweep ----
    def _new_job(self, **kw):
        body = {"company": "Tracking Test Co", "role": "Role %s" % len(kw) + str(kw.get("n", "")), "source": "test"}
        body.update(kw)
        body.pop("n", None)
        return self._send("POST", "/api/jobs", body)[1]

    def test_new_statuses_and_hold_reason(self):
        stats = self.get("/api/stats")[1]
        for st in ("On hold", "Recruiter screen", "No response"):
            self.assertIn(st, stats["statuses"])
        j = self._new_job(role="Hold role")
        held = self._send("PATCH", "/api/jobs/" + j["ref"], {"status": "On hold", "hold_reason": "Needs a clearance I do not hold"})[1]
        self.assertEqual((held["status"], held["hold_reason"]), ("On hold", "Needs a clearance I do not hold"))
        on_hold = [x["ref"] for x in self.get("/api/jobs?status=On%20hold")[1]]
        self.assertIn(j["ref"], on_hold)
        stats = self.get("/api/stats")[1]
        self.assertEqual(stats["census_sum"], stats["total"])                    # the tiles still add up
        self.assertIn("On hold", [row[0] for row in stats["census"]])
        screen = self._send("PATCH", "/api/jobs/" + j["ref"], {"status": "Recruiter screen"})[1]
        self.assertEqual(screen["status"], "Recruiter screen")
        stats = self.get("/api/stats")[1]
        self.assertGreaterEqual(dict(stats["funnel"])["Next steps+"], 1)       # a recruiter screen counts as moving
        self.assertEqual(stats["census_sum"], stats["total"])

    def test_next_action_shows_with_follow_ups(self):
        j = self._new_job(role="Next action role")
        self._send("PATCH", "/api/jobs/" + j["ref"], {"next_action": "Send the portfolio link"})
        k = self._new_job(role="Dated follow-up role")
        self._send("PATCH", "/api/jobs/" + k["ref"], {"follow_up": "2031-01-05", "next_action": "Chase the recruiter"})
        fu = self.get("/api/stats")[1]["followups"]
        mine = [f for f in fu if f["ref"] in (j["ref"], k["ref"])]
        self.assertEqual([(f["ref"], f["at"], f["next_action"]) for f in mine],
                         [(k["ref"], "2031-01-05", "Chase the recruiter"), (j["ref"], "", "Send the portfolio link")])   # dated first

    def test_activity_log(self):
        j = self._new_job(role="Activity role")
        ref = j["ref"]
        self.assertEqual(j["activity"], [])
        status, out = self._send("POST", "/api/jobs/%s/activity" % ref, {"text": "Recruiter called, wants salary range", "date": "2031-02-01"})
        self.assertEqual(status, 201)
        self._send("POST", "/api/jobs/%s/activity" % ref, {"text": "Sent the range"})
        log = self.get("/api/jobs/%s/activity" % ref)[1]["activity"]
        self.assertEqual({e["text"] for e in log}, {"Recruiter called, wants salary range", "Sent the range"})
        self.assertEqual(next(e for e in log if e["text"].startswith("Recruiter"))["date"], "2031-02-01")
        with self.assertRaises(urllib.error.HTTPError) as e:
            self._send("POST", "/api/jobs/%s/activity" % ref, {"text": "   "})
        self.assertEqual(e.exception.code, 400)
        with self.assertRaises(urllib.error.HTTPError) as e:
            self._send("POST", "/api/jobs/J-NOPE/activity", {"text": "x"})
        self.assertEqual(e.exception.code, 404)
        # A PATCH cannot rewrite the log, and the list view does not carry it.
        after = self._send("PATCH", "/api/jobs/" + ref, {"activity": [], "notes": "n"})[1]
        self.assertEqual(len(after["activity"]), 2)
        self.assertNotIn("activity", next(x for x in self.get("/api/jobs")[1] if x["ref"] == ref))
        # An export imported back keeps the log once, and does not store computed fields.
        full = self.get("/api/jobs/" + ref)[1]
        self._send("POST", "/api/import", {"jobs": [dict(full)]})
        self._send("POST", "/api/import", {"jobs": [{"ref": "J-ACT-IMPORT", "company": "Imported Co", "role": "R", "history": [{"x": 1}],
                                                     "activity": [{"date": "2031-03-01", "text": "Found the role"}]}]})
        self.assertEqual(len(self.get("/api/jobs/" + ref)[1]["activity"]), 2)
        got = self.get("/api/jobs/J-ACT-IMPORT")[1]
        self.assertEqual([(e["date"], e["text"]) for e in got["activity"]], [("2031-03-01", "Found the role")])
        self.assertNotEqual(got["history"], [{"x": 1}])

    def test_no_response_sweep(self):
        srv = self.server_mod
        old = (srv.today_et() - __import__("datetime").timedelta(days=40)).isoformat()
        recent = (srv.today_et() - __import__("datetime").timedelta(days=3)).isoformat()
        quiet = self._new_job(role="Quiet role", status="Applied", date_applied=old)["ref"]
        heard = self._new_job(role="Heard-from role", status="Applied", date_applied=old)["ref"]
        self._send("POST", "/api/jobs/%s/activity" % heard, {"text": "Recruiter replied", "date": recent})
        waiting = self._new_job(role="Waiting role", status="Applied", date_applied=old, follow_up="2099-01-01")["ref"]
        self.assertEqual(self._send("POST", "/api/no-response/sweep", {})[1], {"days": 0, "moved": []})    # off by default
        srv.CFG.no_response_days = 30
        try:
            moved = self._send("POST", "/api/no-response/sweep", {})[1]["moved"]
        finally:
            srv.CFG.no_response_days = 0
        self.assertIn(quiet, moved)
        self.assertNotIn(heard, moved)
        self.assertNotIn(waiting, moved)
        q = self.get("/api/jobs/" + quiet)[1]
        self.assertEqual(q["status"], "No response")
        self.assertEqual(q["date_applied"], old)                                   # still counts as an application
        self.assertIn("Moved to No response", q["activity"][0]["text"])
        self.assertEqual(q["history"][0]["actor"], "auto")
        self.assertEqual(self.get("/api/jobs/" + heard)[1]["status"], "Applied")

    # ---- profile rules and confirmed facts ----
    def test_profile_rules_and_facts(self):
        PR = __import__("profile_rules")
        rules = PR.rules_from({"rules": ["Keep dates exact.", {"rule": "Use the title Lead Developer.", "never_say": ["CTO", "Chief Technology Officer", "cto"]}]},
                              [{"never_say": "Initech, Globex"}, {}, 7])
        self.assertEqual([(r["rule"], r["never_say"], r["source"]) for r in rules],
                         [("Keep dates exact.", [], "profile.json"),
                          ("Use the title Lead Developer.", ["CTO", "Chief Technology Officer"], "profile.json"),
                          ("Never say: Initech, Globex", ["Initech", "Globex"], "app")])
        hits = PR.check("I was chief  technology officer at Initech, then a director.", rules)
        self.assertEqual([h["phrase"] for h in hits], ["Chief Technology Officer", "Initech"])
        self.assertEqual(PR.check("I led the doctor-facing product.", rules), [])                # "cto" inside a word is not a hit
        items = PR.flag_answers([{"q": "x", "a": "As CTO I shipped it."}, {"q": "y", "a": "As lead developer I shipped it."}], rules)
        self.assertTrue(items[0]["needs_review"])
        self.assertIn('"CTO"', items[0]["note"])
        self.assertNotIn("needs_review", items[1])
        facts = PR.facts_from({"facts": [{"q": "Notice period", "a": "One month", "confirmed": "2030-01-05"}, {"q": "No answer"}]},
                              [{"q": "notice period", "a": "Two weeks", "confirmed": "2030-06-01"}, {"question": "Sponsorship", "answer": "Not needed"}])
        self.assertEqual([(f["q"], f["a"], f["confirmed"], f["source"]) for f in facts],
                         [("notice period", "Two weeks", "2030-06-01", "app"), ("Sponsorship", "Not needed", "", "app")])

    def test_profile_api(self):
        status, out = self.get("/api/profile")
        self.assertEqual(status, 200)
        self.assertTrue(out["example_profile"])
        self.assertIn("display_name", out["profile"])
        self.assertNotIn("rules", out["profile"])
        self.assertTrue(any(r["source"] == "profile.json" for r in out["rules"]))               # the example ships a few
        self.assertTrue(any(f["source"] == "profile.json" for f in out["facts"]))
        status, got = self._send("POST", "/api/profile/rules", {"rule": "Do not name the old employer.", "never_say": ["Vandelay"]})
        self.assertEqual(status, 201)
        self._send("POST", "/api/profile/rules", {"rule": "do not name the old employer."})       # the same rule is not added twice
        mine = [r for r in self.get("/api/profile")[1]["rules"] if r["source"] == "app"]
        self.assertEqual([(r["rule"], r["never_say"]) for r in mine], [("Do not name the old employer.", ["Vandelay"])])
        self.assertTrue(mine[0]["added"])
        self.assertEqual(self._send("POST", "/api/profile/check", {"text": "I worked at Vandelay Industries."})[1]["hits"][0]["phrase"], "Vandelay")
        self.assertTrue(self._send("POST", "/api/profile/check", {"text": "I worked at Acme."})[1]["ok"])
        self._send("POST", "/api/profile/facts", {"q": "Salary expectation", "a": "100,000"})
        self._send("POST", "/api/profile/facts", {"q": "salary expectation", "a": "110,000", "confirmed": "2031-04-02"})
        facts = [f for f in self.get("/api/profile")[1]["facts"] if f["q"].lower() == "salary expectation"]
        self.assertEqual([(f["a"], f["confirmed"]) for f in facts], [("110,000", "2031-04-02")])
        with self.assertRaises(urllib.error.HTTPError) as e:
            self._send("POST", "/api/profile/facts", {"q": "No answer given"})
        self.assertEqual(e.exception.code, 400)
        # A generated answer that uses a forbidden phrase is flagged for review, not silently pasted.
        j = self._send("POST", "/api/jobs", {"company": "Vandelay", "role": "Senior Solutions Engineer", "source": "test"})[1]
        items = self._send("POST", "/api/jobs/%s/custom-answers" % j["ref"], {"force": True})[1]["custom_answers"]["items"]
        flagged = [i for i in items if "Vandelay" in i["a"]]
        self.assertTrue(flagged)
        self.assertTrue(all(i.get("needs_review") and "profile rules" in i["note"] for i in flagged))
        self._send("POST", "/api/settings", {"profile_rules": []})
        self.assertEqual([r for r in self.get("/api/profile")[1]["rules"] if r["source"] == "app"], [])

    # ---- roles as Markdown ----
    HAND_KEPT = """---
company: Hand Kept Co
title: 'Staff Engineer, Platform'
location: UK - London
work_arrangement: hybrid
employment_type: full-time
status: recruiter-screen
date_found: '2031-05-01'
date_applied: '2031-05-03'
last_activity: '2031-05-09'
next_action: Send availability for the screen.
next_action_date: '2031-05-12'
job_url: https://jobs.example.com/hand-kept/staff-platform?utm_source=x
source: A recruiter message, then the employer's own
  listing was verified
salary_min: 90000
salary_max: 110000
salary_currency: GBP
contact_name: Sam Recruiter
contact_email: sam@example.com
interest: 8
tags:
- platform
- typescript
---

# Hand Kept Co: Staff Engineer, Platform

## Summary

Strong match on the platform work.

## Requirements

- Eight years of TypeScript.

## Fit assessment

Kubernetes depth is not established.

## Application notes

Applied with the standard resume.

## Salary research

Glassdoor says the band is fair.

## Activity

- 2031-05-09: Recruiter replied and asked for
  availability.
- 2031-05-03: Applied through the careers page.
- Found the role.

## Interview notes

## Original job description

# Staff Engineer, Platform

## About us

We build platforms.
"""

    def test_markdown_reads_a_hand_kept_tracker_file(self):
        MD = __import__("markdown")
        j = MD.md_to_job(self.HAND_KEPT, "applications/recruiter-screen/2031-05-01-hand-kept-co-staff-engineer.md")
        self.assertEqual((j["company"], j["role"], j["status"], j["source_status"]),
                         ("Hand Kept Co", "Staff Engineer, Platform", "Recruiter screen", "recruiter-screen"))
        self.assertEqual((j["remote"], j["created_at"], j["date_applied"], j["follow_up"]), ("hybrid", "2031-05-01", "2031-05-03", "2031-05-12"))
        self.assertEqual(j["source"], "A recruiter message, then the employer's own listing was verified")      # a folded value
        self.assertEqual((j["comp"], j["comp_max"], j["fit_score"], j["skills"]), ("£90,000 – £110,000", 110000, 80, ["platform", "typescript"]))
        self.assertEqual(j["contacts"], "Sam Recruiter, sam@example.com")
        self.assertEqual((j["fit_notes"], j["gaps"]), ("Strong match on the platform work.", "Kubernetes depth is not established."))
        self.assertIn("## Salary research\nGlassdoor", j["notes"])                    # a section with no field of its own is kept
        self.assertTrue(j["jd"].startswith("# Staff Engineer, Platform"))
        self.assertIn("## About us", j["jd"])                                          # the advert's own headings stay in it
        self.assertEqual([(e["date"], e["text"]) for e in j["activity"]],
                         [("2031-05-09", "Recruiter replied and asked for availability."), ("2031-05-03", "Applied through the careers page."),
                          ("2031-05-09", "Found the role.")])                          # an undated note takes last_activity
        # A folder name is a status when the file names none; a file with no company and title is not a role.
        self.assertEqual(MD.md_to_job("# Folder Co: Engineer\n", "tracker/on-hold/x.md")["status"], "On hold")
        self.assertIsNone(MD.md_to_job("# Job applications\n\nHow this folder works.", "applications/README.md"))
        # Written out and read back, it is the same role.
        back = MD.md_to_job(MD.job_to_md(dict(j, ref="J-RT")), "x.md")
        for k in ("company", "role", "status", "location", "remote", "date_applied", "follow_up", "next_action", "posting_url",
                  "comp", "comp_max", "fit_score", "skills", "fit_notes", "gaps", "requirements", "notes", "jd"):
            self.assertEqual(back.get(k), j.get(k), k)
        self.assertEqual(sorted((e["date"], e["text"]) for e in back["activity"]), sorted((e["date"], e["text"]) for e in j["activity"]))

    def test_markdown_matching_keeps_distinct_postings_apart(self):
        MD = __import__("markdown")
        tracked = [{"ref": "J-1", "company": "Acme", "role": "Engineer", "posting_url": "https://uk.indeed.com/viewjob?jk=aaa&from=serp"},
                   {"ref": "J-2", "company": "Board Co", "role": "Lead", "posting_url": "https://board.example.com/search?q=lead"},
                   {"ref": "J-3", "company": "No Link Ltd", "role": "Staff Engineer"}]
        m = lambda **j: MD.match_existing(j, tracked)
        self.assertEqual(m(company="Globex", role="Developer", posting_url="https://uk.indeed.com/viewjob?jk=bbb"), "")       # the query names the posting
        self.assertEqual(m(company="Acme", role="Engineer", posting_url="https://uk.indeed.com/viewjob?utm_source=x&jk=aaa"), "J-1")   # tracking is ignored
        self.assertEqual(m(company="Other Co", role="Designer", posting_url="https://board.example.com/search?q=lead"), "")   # a board's search page is not a role
        self.assertEqual(m(company="Acme", role="Engineer", posting_url="https://jobs.example.com/acme/2"), "")              # a second posting of one title
        self.assertEqual(m(company="no link ltd", role="Staff  Engineer", posting_url="https://jobs.example.com/nl/1"), "J-3")
        self.assertEqual(m(ref="J-2", company="Renamed", role="Renamed"), "J-2")

    def test_markdown_import_and_export(self):
        name = "applications/recruiter-screen/2031-05-01-hand-kept-co-staff-engineer.md"
        files = [{"name": name, "text": self.HAND_KEPT}, {"name": "applications/README.md", "text": "# Job applications\n"},
                 {"name": "applications/applied/blank.md", "text": "nothing here"}]
        dry = self._send("POST", "/api/import/markdown", {"files": files, "dry_run": True})[1]
        self.assertEqual((dry["add"], dry["update"], len(dry["skipped"])), (1, 0, 2))
        self.assertFalse([j for j in self.get("/api/jobs")[1] if j["company"] == "Hand Kept Co"])                 # a dry run adds nothing
        done = self._send("POST", "/api/import/markdown", {"files": files})[1]
        self.assertEqual((done["added"], done["roles"][0]["action"]), (1, "add"))
        ref = done["roles"][0]["ref"]
        got = self.get("/api/jobs/" + ref)[1]
        self.assertEqual((got["status"], got["date_applied"], got["next_action"], got["source_file"]), ("Recruiter screen", "2031-05-03", "Send availability for the screen.", name))
        self.assertEqual(len(got["activity"]), 3)
        # Importing the same file again matches the role (same file name, same posting) and changes nothing you edited.
        self._send("PATCH", "/api/jobs/" + ref, {"status": "Interview scheduled", "notes": "My own note"})
        again = self._send("POST", "/api/import/markdown", {"files": files[:1]})[1]
        self.assertEqual((again["add"], again["update"], again["roles"][0]["ref"]), (0, 1, ref))
        got = self.get("/api/jobs/" + ref)[1]
        self.assertEqual((got["status"], got["notes"], len(got["activity"])), ("Interview scheduled", "My own note", 3))
        # One role as Markdown, carrying its ref, reads back onto the same role.
        status, text = self.get("/api/export.md?ref=" + ref)
        text = text.decode()
        self.assertIn('ref: "%s"' % ref, text)
        self.assertIn('status: "Interview scheduled"', text)
        self.assertIn("- 2031-05-03: Applied through the careers page.", text)
        edited = text.replace("My own note", "Edited in the file")
        over = self._send("POST", "/api/import/markdown", {"files": [{"name": "anything.md", "text": edited}], "overwrite": True})[1]
        self.assertEqual(over["roles"][0]["ref"], ref)
        self.assertEqual(self.get("/api/jobs/" + ref)[1]["notes"], "Edited in the file")
        # Export writes a folder per status into the configured folder, and tidies up after a status change.
        out = self._send("POST", "/api/export/markdown", {})[1]
        root = Path(out["dir"])
        self.assertEqual(root.resolve(), Path(self.server_mod.CFG.markdown_dir).resolve())
        self.assertEqual(out["roles"], len(self.get("/api/jobs")[1]))
        mine = list(root.glob("interview-scheduled/%s-hand-kept-co-*.md" % ref))
        self.assertEqual(len(mine), 1)
        self._send("PATCH", "/api/jobs/" + ref, {"status": "Offer"})
        other = root / "keep-me.md"
        other.write_text("not ours", encoding="utf-8")
        out = self._send("POST", "/api/export/markdown", {})[1]
        self.assertEqual((out["written"], out["removed"]), (1, 1))
        self.assertFalse(mine[0].exists())
        self.assertTrue(list(root.glob("offer/%s-hand-kept-co-*.md" % ref)))
        self.assertTrue(other.exists())                                                 # a file the app did not write is left alone
        self.assertEqual(self._send("POST", "/api/export/markdown", {})[1]["written"], 0)

    def test_skills_are_listed_for_the_ui(self):
        SK = __import__("skills")
        self.assertEqual(SK.split_description("Adds a link. Use when asked to track one. Do not use for applying."),
                         ("Adds a link.", "Use when asked to track one. Do not use for applying."))
        self.assertEqual(SK.split_description("Reads mail."), ("Reads mail.", ""))
        self.assertEqual([SK.kind(n) for n in ("indeed-jobs-to-tracker", "job-email-tracker", "job-pick-and-prepare", "porch-mail")],
                         ["find", "find", "prepare", "tool"])
        self.assertEqual(SK.list_skills("/nonexistent/folder"), [])
        status, out = self.get("/api/skills")
        self.assertEqual(status, 200)
        by = {s["name"]: s for s in out["skills"]}
        self.assertIn("job-link-to-tracker", by)
        self.assertEqual(by["job-pick-and-prepare"]["kind"], "prepare")
        for s in out["skills"]:                                   # every shipped skill says what it does and when to use it
            self.assertTrue(s["summary"] and s["when"], s["name"])
            self.assertEqual(s["path"], ".agents/skills/%s/SKILL.md" % s["name"])
        self.assertEqual([s["kind"] for s in out["skills"]], sorted((s["kind"] for s in out["skills"]), key=["find", "prepare", "tool"].index))

    def test_lookup_says_whether_a_role_is_tracked(self):
        from urllib.parse import urlencode
        look = lambda **kw: self.get("/api/lookup?" + urlencode(kw))[1]
        j = self._send("POST", "/api/jobs", {"company": "Lookup Labs", "role": "Staff Engineer", "source": "test",
                                             "posting_url": "https://uk.indeed.com/viewjob?jk=look1"})[1]
        self.assertEqual(look(url="https://uk.indeed.com/viewjob?jk=look1&from=serp")["match"]["ref"], j["ref"])     # by link alone
        self.assertFalse(look(url="https://uk.indeed.com/viewjob?jk=other")["tracked"])                              # another posting
        got = look(company="lookup labs", role="Principal Engineer", url="https://jobs.example.com/ll/9")
        self.assertFalse(got["tracked"])
        self.assertEqual([x["ref"] for x in got["same_company"]], [j["ref"]])                                        # but the company is known
        self.assertEqual(got["same_company"][0]["status"], "To apply")
        self.assertEqual(look(company="Nobody Inc", role="X"), {"tracked": False, "match": None, "same_company": []})
        # Webmail/hash-routed app hosts must never match by bare URL alone (e.g. Gmail #inbox vs #all/<id>)
        self._send("POST", "/api/jobs", {"company": "Digest Co", "role": "SE", "source": "test",
                                         "posting_url": "https://mail.google.com/mail/u/0/#all/abc123",
                                         "apply_url": "https://mail.google.com/mail/u/0/#all/abc123"})
        self.assertFalse(look(url="https://mail.google.com/mail/u/0/#inbox")["tracked"])

    # ---- job-alert intake ----
    ALERT = """Your job alert for Solutions Engineer in United States
Forward Deployed Engineer
Initrode Labs
Austin, TX

This company is actively hiring
View job: https://www.linkedin.com/comm/jobs/view/9000000001/?trackingId=abc%3D%3D&refId=xyz&trk=eml-1

---------------------------------------------------------

Senior Accountant
Globex Foods
Chicago, IL
Fast growing
$80K/yr - $95K/yr
View job: https://www.linkedin.com/comm/jobs/view/9000000002/?trackingId=def

---------------------------------------------------------

Director of Solutions Engineering
Initrode Labs
Remote
1 connection
View job: https://www.linkedin.com/comm/jobs/view/9000000003/?trackingId=ghi

---------------------------------------------------------

See all jobs on LinkedIn: https://www.linkedin.com/comm/jobs/search-results/?keywords=x
Manage your job alerts: https://www.linkedin.com/comm/jobs/alerts
"""
    FACET = """Expand your search

Remote jobs
https://www.linkedin.com/comm/jobs/search-results/?keywords=Senior+Solutions+Architect

Senior Solutions Architect - Presales
Umbrella Storage
United States
View job: https://www.linkedin.com/comm/jobs/view/9000000004/?trackingId=jkl
"""

    def _ingest(self, body):
        return self._send("POST", "/api/alerts/ingest", body)[1]

    def test_alert_parser_reads_blocks_badges_and_headings(self):
        AL = __import__("alerts")
        got = AL.parse_linkedin(self.ALERT, "e1")
        self.assertEqual([g["job_id"] for g in got], ["9000000001", "9000000002", "9000000003"])
        self.assertEqual((got[0]["title"], got[0]["company"], got[0]["location"]), ("Forward Deployed Engineer", "Initrode Labs", "Austin, TX"))
        self.assertEqual(got[0]["alert"], "Solutions Engineer in United States")
        self.assertEqual(got[1]["comp"], "$80K/yr - $95K/yr")
        self.assertEqual(got[2]["location"], "Remote")          # "1 connection" badge is not a location
        f = AL.parse_linkedin(self.FACET, "e2")
        self.assertEqual([(g["title"], g["company"]) for g in f], [("Senior Solutions Architect - Presales", "Umbrella Storage")])

    def test_alert_ingest_triages_dedupes_and_is_idempotent(self):
        dry = self._ingest({"emails": [{"id": "t-e1", "text": self.ALERT}], "dry_run": True})
        self.assertTrue(dry["dry_run"]); self.assertEqual(len(dry["added"]), 3)
        _, before = self.get("/api/jobs")
        self.assertFalse(any(j.get("company") == "Initrode Labs" for j in before))   # dry run wrote nothing
        r = self._ingest({"emails": [{"id": "t-e1", "text": self.ALERT}]})
        lanes = {a["role"]: a["lane"] for a in r["added"]}
        self.assertEqual(lanes["Forward Deployed Engineer"], "main")
        self.assertEqual(lanes["Senior Accountant"], "stretch")
        self.assertEqual(lanes["Director of Solutions Engineering"], "stretch")
        _, jobs = self.get("/api/jobs")
        fde = next(j for j in jobs if j["role"] == "Forward Deployed Engineer" and j["company"] == "Initrode Labs")
        self.assertEqual((fde["status"], fde["source"], fde["apply_url"]), ("To apply", "LinkedIn job alert", "https://www.linkedin.com/jobs/view/9000000001/"))
        self.assertTrue(next(j for j in jobs if j["role"] == "Senior Accountant")["stretch"])
        # Same email again: skipped. Same roles in a new email: duplicates, nothing added.
        again = self._ingest({"emails": [{"id": "t-e1", "text": self.ALERT}]})
        self.assertEqual((again["emails_read"], again["emails_already_read"], again["added"]), (0, ["t-e1"], []))
        twice = self._ingest({"emails": [{"id": "t-e1b", "text": self.ALERT}]})
        self.assertEqual((twice["added"], len(twice["duplicates"])), ([], 3))
        self.assertIn("t-e1", self.get("/api/alerts/seen")[1]["email_ids"])

    def test_answers_for_a_role_without_posting_text_do_not_quote_its_notes(self):
        AL, CA = __import__("alerts"), __import__("custom_answers")
        role = AL.role_record({"title": "Forward Deployed Engineer", "company": "Initrode Labs", "job_id": "9000000009"})
        self.assertIn("triaged by title", role["fit_notes"])          # the note every alert role starts with
        self.assertEqual(CA.jd_themes(role), [])                       # no posting text, so no posting themes
        text = " ".join(str(i.get("a") or "") for i in CA.generate(role))
        self.assertTrue(text)
        self.assertNotIn("leans on", text)
        self.assertNotIn("triaged by title", text)
        skill = CA.skills()[0]                                         # a posting that names a skill still gets its theme
        self.assertEqual(CA.jd_themes(dict(role, jd="Daily work with %s." % skill)), [skill])

    def test_alert_items_dedupe_against_existing_roles_by_company_and_title(self):
        _, jobs = self.get("/api/jobs")
        have = jobs[0]
        r = self._ingest({"items": [{"title": have["role"], "company": have["company"], "location": "x", "job_id": "9000000099"},
                                    {"title": "Solutions Engineer", "company": "Hooli Test Co", "location": "Remote", "source": "dice", "url": "https://www.dice.com/job-detail/zzz"}],
                          "dry_run": True})
        self.assertEqual([d["tracked_as"] for d in r["duplicates"]], [have["ref"]])
        self.assertEqual([a["company"] for a in r["added"]], ["Hooli Test Co"])


    def test_alert_triage_lanes(self):
        AL = __import__("alerts")
        self.assertEqual(AL.triage("Senior Solutions Architect supporting Classified programs")[0], "stretch")
        self.assertEqual(AL.triage("Hiring for Clinical Domain Solutions & Presales")[0], "stretch")
        self.assertEqual(AL.triage("Associate Solutions Engineer")[0], "stretch")
        self.assertEqual(AL.triage("Forward Deployed Engineer")[0], "main")
        self.assertEqual(AL.triage("Sr. Solutions Architect, AI Infrastructure")[0], "main")


    def test_alert_triage_rules_from_config(self):
        AL = __import__("alerts")
        try:
            # A search in another field: its own target titles, the leadership rule off, one rule added.
            problems = AL.configure({
                "main": {"pattern": r"full[- ]stack|react native|product engineer"},
                "stretch": {
                    "leadership": {"enabled": False},
                    "junior": {"unless": "associate director"},
                    "contract": {"pattern": r"\bcontract\b", "reason": "Contract role."},
                },
            })
            self.assertEqual(problems, [])
            self.assertEqual(AL.triage("Senior Full-Stack Engineer"), ("main", ""))
            self.assertEqual(AL.triage("Engineering Manager, React Native")[0], "main")        # leadership rule is off
            self.assertEqual(AL.triage("Associate Director, Product Engineer")[0], "main")     # the junior exception
            self.assertEqual(AL.triage("Associate Product Engineer")[0], "stretch")            # the built-in still runs
            self.assertEqual(AL.triage("Full Stack Engineer (Contract)"), ("stretch", "Contract role."))
            lane, reason = AL.triage("Forward Deployed Engineer")                              # no longer a target
            self.assertEqual(lane, "stretch")
            self.assertNotIn("solutions", reason)
            # A pattern that does not compile is reported and ignored; the built-in rule keeps working.
            problems = AL.configure({"main": {"pattern": "("}, "stretch": {"junior": {"pattern": "["}, "new": {"reason": "x"}}})
            self.assertEqual(len(problems), 3)
            self.assertEqual(AL.triage("Forward Deployed Engineer")[0], "main")
            self.assertEqual(AL.triage("Junior Solutions Engineer")[0], "stretch")
        finally:
            AL.configure(None)
        self.assertEqual(AL.triage("Forward Deployed Engineer")[0], "main")                    # back to the defaults
        self.assertEqual(AL.triage("Director of Solutions Engineering")[0], "stretch")

    def test_alert_rules_read_the_same_with_and_without_tomllib(self):
        import config
        text = """
[alerts.main]
pattern = 'full[- ]stack|\\bai\\s+engineer'
no_match_reason = "Not my field."

[alerts.stretch.leadership]
enabled = false

[alerts.stretch.clearance]
pattern = "clearance|ts\\\\s*/\\\\s*sci"
reason = "Needs \\"clearance\\"."
"""
        got = config._parse_toml_fallback(text)
        self.assertEqual(got["alerts"]["main"]["pattern"], r"full[- ]stack|\bai\s+engineer")   # literal string, as written
        self.assertEqual(got["alerts"]["stretch"]["clearance"]["pattern"], r"clearance|ts\s*/\s*sci")   # basic string, unescaped
        self.assertEqual(got["alerts"]["stretch"]["clearance"]["reason"], 'Needs "clearance".')
        self.assertIs(got["alerts"]["stretch"]["leadership"]["enabled"], False)
        try:
            import tomllib
        except ModuleNotFoundError:
            return
        self.assertEqual(tomllib.loads(text), got)

    def test_alert_pay_lines_in_pounds_and_euros(self):
        AL = __import__("alerts")
        text = """Your job alert for Full Stack Engineer in United Kingdom
Senior Full Stack Engineer
Acme Cloud
London, England, United Kingdom (Hybrid)
£70K/yr - £90K/yr
View job: https://www.linkedin.com/comm/jobs/view/9100000001/?trackingId=x
----------------------------------------
Lead Engineer
Globex AI
Berlin, Germany
€80,000 - €95,000
View job: https://www.linkedin.com/comm/jobs/view/9100000002/?trackingId=y
----------------------------------------
"""
        got = AL.parse_linkedin(text, "e-uk")
        self.assertEqual([(g["title"], g["company"], g["comp"]) for g in got],
                         [("Senior Full Stack Engineer", "Acme Cloud", "£70K/yr - £90K/yr"),
                          ("Lead Engineer", "Globex AI", "€80,000 - €95,000")])
        self.assertEqual(got[0]["location"], "London, England, United Kingdom (Hybrid)")

    def test_alert_same_title_different_postings_both_appear(self):
        AL = __import__("alerts")
        jobs = [{"ref": "J-900", "company": "Acme Cloud", "role": "Solutions Architect", "status": "Applied", "date_applied": "2026-11-20"},
                {"ref": "J-901", "company": "Curated Co", "role": "Field Engineer", "status": "To apply", "apply_url": "https://jobs.example.com/curated/1"},
                {"ref": "J-902", "company": "Roads Inc", "role": "Solutions Engineer", "status": "To apply", "linkedin_job_id": "111"}]
        items = [{"title": "Forward Deployed Engineer", "company": "Fonzi Test", "location": "New York", "job_id": "201"},
                 {"title": "Forward Deployed Engineer", "company": "Fonzi Test", "location": "Austin", "job_id": "202"},
                 {"title": "Solutions Architect", "company": "Acme Cloud", "location": "Remote", "job_id": "203"},     # already applied
                 {"title": "Field Engineer", "company": "Curated Co", "location": "Remote", "job_id": "204"},         # curated role, no LinkedIn id to compare
                 {"title": "Solutions Engineer", "company": "Roads Inc", "location": "Denver", "job_id": "112"}]      # another posting of an open alert role
        add, dups = AL.plan(items, jobs)
        self.assertEqual(sorted(a["linkedin_job_id"] for a in add), ["112", "201", "202"])
        self.assertEqual(sorted(d["tracked_as"] for d in dups), ["J-900", "J-901"])


    def test_builtin_digest_parser(self):
        AL = __import__("alerts")
        body = ("Job Preferences Technical Account Manager, Atlanta, Georgia, USA [](https://t.example/L0/https:%2F%2Fbuiltin.com%2Fprofile%2Fjob-preferences%3Fi=1/1/x)\n"
                "| Initech Technical Account Manager In Office Atlanta, GA [](https://t.example/L0/https:%2F%2Fbuiltin.com%2Fjob%2Ftechnical-account-manager%2F111%3Fi=1/1/x) |\n"
                "| Red Brick Co Staff Technical Account Manager Remote United States $116,960-$171,900 [](https://t.example/L0/https:%2F%2Fbuiltin.com%2Fjob%2Fstaff-technical-account-manager%2F222%3Fi=1/1/x) |\n"
                "| Get More Recommendations [](https://t.example/L0/https:%2F%2Fbuiltin.com%2Fjobs%3Fi=1/1/x) |\n")
        got = AL.parse_email(body, "b1")
        self.assertEqual([(g["company"], g["title"], g["location"], g["comp"]) for g in got],
                         [("Initech", "Technical Account Manager", "In Office Atlanta, GA", ""),
                          ("Red Brick Co", "Staff Technical Account Manager", "Remote United States", "$116,960-$171,900")])
        self.assertEqual(got[0]["url"], "https://builtin.com/job/technical-account-manager/111")
        add, _ = AL.plan(got, [])
        self.assertEqual([a["apply_url"] for a in add], [g["url"] for g in got])
        self.assertEqual({a["source"] for a in add}, {"Built In job alert"})


    def test_dice_alert_parser_and_two_postings_same_title(self):
        AL = __import__("alerts")
        body = """Forward Deployed Engineer at Globex Test

Hi, Alex.

New matches for your presales job alert:

 <https://www.dice.com/company/globex>

Forward Deployed Engineer
<https://www.dice.com/job-detail/8a16acd7-4429-44b7-87c2-5a3d335dcf31>

Globex Test

Arlington, Virginia, USA

Posted: 11-20-2026

Forward Deployed Engineer
<https://www.dice.com/job-detail/4cf1c085-95cf-4477-b3eb-fef3947e80bc>

Globex Test

Arlington, Virginia, USA

Posted: 10-27-2026

Hiring for Clinical Solutions Lead at Raritan, New Jersey -
Hybrid <https://www.dice.com/job-detail/3a86d685-f2ea-4a17-ac94-4f095841709e>

Staffing Co LLC.

Raritan, New Jersey, USA

Posted: 11-11-2026

Manage your daily job alert > <https://www.dice.com/dashboard/alerts>
"""
        got = AL.parse_email(body, "d1", "Results")
        self.assertEqual([(g["company"], g["title"], g["location"]) for g in got],
                         [("Globex Test", "Forward Deployed Engineer", "Arlington, Virginia, USA"),
                          ("Globex Test", "Forward Deployed Engineer", "Arlington, Virginia, USA"),
                          ("Staffing Co LLC.", "Hiring for Clinical Solutions Lead at Raritan, New Jersey - Hybrid", "Raritan, New Jersey, USA")])
        add, dups = AL.plan(got, [])
        self.assertEqual((len(add), len(dups)), (3, 0))                    # both same-title postings appear
        self.assertEqual(add[0]["ats"], "Dice")
        self.assertEqual(add[0]["source"], "Dice job alert")                 # not "LinkedIn job alert"
        self.assertEqual(AL.plan(got, [], "My feed")[0][0]["source"], "My feed")   # a caller's label still wins
        self.assertTrue(add[2]["stretch"])                                 # agency post goes to Stretch
        again, d2 = AL.plan(got, [dict(a, ref="J-%d" % i) for i, a in enumerate(add)])
        self.assertEqual((len(again), len(d2)), (0, 3))                    # same URLs are already tracked

    # Request guard: cross-site writes, DNS rebinding and unsafe refs are refused.
    def _raw(self, method, path, body=b"", headers=None):
        req = urllib.request.Request(self.base + path, method=method, data=body or None, headers=headers or {})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read() or b"{}")
        except urllib.error.HTTPError as e:
            with e:
                return e.code, json.loads(e.read() or b"{}")

    def test_cross_site_text_plain_post_is_refused(self):
        n_before = len(self.get("/api/jobs")[1])
        body = json.dumps({"company": "Evil", "role": "R"}).encode()
        status, data = self._raw("POST", "/api/jobs", body,
                                 {"Content-Type": "text/plain", "Origin": "https://evil.example"})
        self.assertEqual(status, 403)
        self.assertIn("cross-origin", data["error"])
        status, _ = self._raw("POST", "/api/settings", b'{"daily_goal":99}',
                              {"Content-Type": "text/plain", "Sec-Fetch-Site": "cross-site"})
        self.assertEqual(status, 403)
        status, _ = self._raw("DELETE", "/api/shots/abc", headers={"Origin": "null"})
        self.assertEqual(status, 403)
        self.assertEqual(len(self.get("/api/jobs")[1]), n_before)

    def test_same_origin_and_headerless_writes_still_work(self):
        host = "127.0.0.1:%d" % self.port
        status, _ = self._raw("POST", "/api/feedback", b'{"kind":"idea","text":"same origin"}',
                              {"Content-Type": "application/json", "Origin": "http://" + host})
        self.assertEqual(status, 201)
        status, _ = self._raw("POST", "/api/feedback", b'{"kind":"idea","text":"curl style"}')  # no Origin, like curl -d
        self.assertEqual(status, 201)
        status, _ = self._raw("POST", "/api/feedback", b'{"kind":"idea","text":"other port"}',
                              {"Origin": "http://127.0.0.1:1"})
        self.assertEqual(status, 403)

    def test_unknown_host_is_refused(self):
        status, data = self._raw("GET", "/api/settings", headers={"Host": "attacker.example:%d" % self.port})
        self.assertEqual(status, 403)
        self.assertIn("Host", data["error"])
        status, _ = self._raw("GET", "/api/health", headers={"Host": "localhost:%d" % self.port})
        self.assertEqual(status, 200)

    def test_dev_origins_only_accept_loopback(self):
        import config
        os.environ["NJC_DEV_ORIGINS"] = "http://localhost:3000/, https://evil.example, http://127.0.0.1:5173, http://localhost:3000/x"
        try:
            got = config.Config().dev_origins
        finally:
            del os.environ["NJC_DEV_ORIGINS"]
        self.assertEqual(got, ["http://localhost:3000", "http://127.0.0.1:5173"])

    def test_static_overlay_can_come_from_the_environment(self):
        import config
        os.environ["NJC_STATIC_OVERLAY"] = "/tmp/njc-web-out"
        try:
            self.assertEqual(config.Config().static_overlay, "/tmp/njc-web-out")
        finally:
            del os.environ["NJC_STATIC_OVERLAY"]

    def test_dev_origin_may_write_only_when_configured(self):
        cfg = self.server_mod.CFG
        body = b'{"kind":"idea","text":"from dev server"}'
        hdr = {"Content-Type": "application/json", "Origin": "http://localhost:3000"}
        self.assertEqual(self._raw("POST", "/api/feedback", body, hdr)[0], 403)
        saved = cfg.dev_origins
        cfg.dev_origins = ["http://localhost:3000"]
        try:
            self.assertEqual(self._raw("POST", "/api/feedback", body, hdr)[0], 201)
            self.assertEqual(self._raw("POST", "/api/feedback", body, dict(hdr, Origin="http://localhost:3001"))[0], 403)
        finally:
            cfg.dev_origins = saved

    def _fetch(self, path):
        try:
            with urllib.request.urlopen(self.base + path, timeout=5) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            with e:
                return e.code, e.read()

    def test_static_export_pages_resolve_by_path(self):
        cfg = self.server_mod.CFG
        with tempfile.TemporaryDirectory() as ov:
            Path(ov, "queue.html").write_text("<p>queue page {{app_name}}</p>")
            Path(ov, "jobs").mkdir()
            Path(ov, "jobs", "index.html").write_text("<p>jobs page</p>")
            Path(ov, "app.js").write_text("// overlay js")   # any file the build does not have
            Path(ov, "queue").mkdir(exist_ok=True)
            Path(ov, "queue", "__next._tree.txt").write_text("rsc")
            saved = cfg.static_overlay
            cfg.static_overlay = ov
            try:
                self.assertEqual(self._fetch("/queue"), (200, b"<p>queue page NixNet Job Command</p>"))
                self.assertEqual(self._fetch("/queue/?x=1")[1], b"<p>queue page NixNet Job Command</p>")
                self.assertEqual(self._fetch("/jobs")[1], b"<p>jobs page</p>")
                self.assertEqual(self._fetch("/app.js")[1], b"// overlay js")      # overlay shadows the app folder
                with urllib.request.urlopen(self.base + "/queue/__next._tree.txt", timeout=5) as r:   # router payloads
                    self.assertEqual((r.read(), r.headers["Content-Type"]), (b"rsc", "text/plain; charset=utf-8"))
                Path(ov, "404.html").write_text("<p>not found</p>")
                self.assertEqual(self._fetch("/nope"), (404, b"<p>not found</p>"))  # overlay 404 page wins
                status, body = self._fetch("/../../config.toml")                    # no escape from the folder
                self.assertEqual(status, 404)
                self.assertNotIn(b"port", body)
                self.assertEqual(self._fetch("/")[0], 200)                          # index still served
            finally:
                cfg.static_overlay = saved

    def test_static_folder_without_404_page_falls_back_to_index(self):
        # A single-page build (no 404.html) gets index.html for unknown paths, as the original UI did.
        mod, cfg = self.server_mod, self.server_mod.CFG
        with tempfile.TemporaryDirectory() as st:
            Path(st, "index.html").write_text("<p>shell {{app_name}}</p>")
            saved = (mod.STATIC, cfg.static_overlay)
            mod.STATIC, cfg.static_overlay = os.path.realpath(st), ""
            try:
                self.assertEqual(self._fetch("/nope"), (200, b"<p>shell NixNet Job Command</p>"))
            finally:
                mod.STATIC, cfg.static_overlay = saved

    def test_built_front_end_is_served(self):
        # app/static is the committed Next.js export (make web-build).
        for page in ("/", "/queue", "/stretch", "/jobs", "/job", "/answers", "/progress", "/limits", "/data"):
            status, body = self._fetch(page)
            self.assertEqual(status, 200, page)
            self.assertIn(b"<title>NixNet Job Command</title>", body, page)
        status, body = self._fetch("/no-such-page")
        self.assertEqual(status, 404)
        self.assertIn(b"Page not found", body)
        for asset in ("/logo.svg", "/favicon.svg", "/manifest.webmanifest"):
            self.assertEqual(self._fetch(asset)[0], 200, asset)

    def test_ui_version_matches_server_version(self):
        # The UI's build id is its package.json version; keep it in step with VERSION in app/config.py.
        import config
        pkg = json.loads((REPO / "web" / "package.json").read_text())
        self.assertEqual(pkg["version"], config.VERSION)

    def test_hashed_assets_are_cached_and_pages_are_not(self):
        chunks = Path(self.server_mod.STATIC, "_next", "static", "chunks")
        js = next(p for p in sorted(chunks.iterdir()) if p.suffix == ".js")
        with urllib.request.urlopen(self.base + "/_next/static/chunks/" + js.name, timeout=5) as r:
            self.assertIn("immutable", r.headers["Cache-Control"])
            self.assertEqual(r.headers["Content-Type"], "application/javascript; charset=utf-8")
        for path in ("/", "/api/health"):
            with urllib.request.urlopen(self.base + path, timeout=5) as r:
                self.assertEqual(r.headers["Cache-Control"], "no-store", path)

    def test_unsafe_refs_and_answer_ids_are_rejected(self):
        bad = 'x"><img src=x onerror=alert(1)>'
        status, _ = self._raw("POST", "/api/jobs", json.dumps({"ref": bad, "company": "A", "role": "B"}).encode())
        self.assertEqual(status, 400)
        status, data = self._raw("POST", "/api/import", json.dumps({"jobs": [{"ref": bad, "company": "A", "role": "B"}],
                                                                    "answers": [{"id": "a b", "question": "q"}]}).encode())
        self.assertEqual(status, 200)
        self.assertEqual(data["added"], 0)
        self.assertEqual(len(data["rejected"]), 2)
        status, _ = self._raw("POST", "/api/answers", json.dumps({"id": "<x>", "question": "q"}).encode())
        self.assertEqual(status, 400)
        self.assertNotIn(bad, {j["ref"] for j in self.get("/api/jobs")[1]})

    # ---- STAR: persisted flag, sort first, safe partial PATCH ----
    def call(self, method, path, body=None, actor=None):
        req = urllib.request.Request(self.base + path, method=method, data=json.dumps(body or {}).encode(),
                                     headers={"Content-Type": "application/json", **({"X-Actor": actor} if actor else {})})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_star_default_patch_and_filter(self):
        _, j = self.get("/api/jobs/J-003")
        self.assertIs(j["starred"], False)
        self.assertTrue(all(x["starred"] is False for x in self.get("/api/jobs")[1]))
        try:
            st, out = self.call("PATCH", "/api/jobs/J-003", {"starred": True, "notes": "STAR test"})
            self.assertEqual((st, out["starred"], out["notes"]), (200, True, "STAR test"))
            self.assertIs(self.get("/api/jobs/J-003")[1]["starred"], True)
            lst = self.get("/api/jobs")[1]
            self.assertEqual(lst[0]["ref"], "J-003")                       # starred sorts first
            only = self.get("/api/jobs?starred=1")[1]
            self.assertEqual([x["ref"] for x in only], ["J-003"])
            self.assertEqual(self.call("PATCH", "/api/jobs/J-003", {"starred": "false"})[1]["starred"], False)
            self.assertEqual(self.get("/api/jobs?starred=1")[1], [])
        finally:
            self.call("PATCH", "/api/jobs/J-003", {"starred": False})

    def test_star_beats_hot(self):
        try:
            self.call("PATCH", "/api/jobs/J-002", {"hot": True})
            self.call("PATCH", "/api/jobs/J-005", {"starred": True})
            refs = [x["ref"] for x in self.get("/api/jobs")[1]]
            self.assertEqual(refs[:2], ["J-005", "J-002"])                # star, then HOT
        finally:
            self.call("PATCH", "/api/jobs/J-002", {"hot": False})
            self.call("PATCH", "/api/jobs/J-005", {"starred": False})

    def test_partial_patch_cannot_wipe_company_pause(self):
        co = self.get("/api/jobs/J-001")[1]["company"]
        self.call("POST", "/api/company-skips", {"company": co, "until": "2099-01-01"})
        try:
            before = self.get("/api/jobs/J-001")[1]
            self.assertTrue(before["company_paused"])
            self.assertEqual((before["pause_until"], before["pause_reason"]), ("2099-01-01", "skip"))
            st, out = self.call("PATCH", "/api/jobs/J-001", {"notes": "partial", "starred": True})
            for k in ("company_paused", "pause_until", "pause_reason"):    # the PATCH answer and a fresh GET both keep them
                self.assertEqual(out[k], before[k], k)
                self.assertEqual(self.get("/api/jobs/J-001")[1][k], before[k], k)
            # A client cannot overwrite the computed fields either.
            out = self.call("PATCH", "/api/jobs/J-001", {"company_paused": False, "pause_until": None, "pause_reason": "x"})[1]
            self.assertEqual((out["company_paused"], out["pause_until"], out["pause_reason"]), (True, "2099-01-01", "skip"))
            self.assertTrue(next(x for x in self.get("/api/jobs")[1] if x["ref"] == "J-001")["company_paused"])
        finally:
            self.call("POST", "/api/company-skips/resume", {"company": co})
            self.call("PATCH", "/api/jobs/J-001", {"starred": False})

    def test_starred_role_is_not_auto_moved_to_stretch(self):
        was = bool(self.get("/api/jobs/J-004")[1].get("stretch"))
        ref = "J-004"
        if was:                      # pick a role that is in the main queue
            ref = next(x["ref"] for x in self.get("/api/jobs")[1] if not x.get("stretch"))
        try:
            self.call("PATCH", "/api/jobs/%s" % ref, {"starred": True})
            st, out = self.call("POST", "/api/jobs/%s/stretch" % ref, {"stretch": True, "stretch_reason": "auto"}, actor="job-hunter")
            self.assertEqual(st, 400)
            self.assertIn("starred", out["error"])
            self.assertFalse(self.get("/api/jobs/%s" % ref)[1].get("stretch"))
            st, out = self.call("POST", "/api/jobs/%s/stretch" % ref, {"stretch": True, "stretch_reason": "by hand"})  # the web app
            self.assertEqual(st, 200)
        finally:
            self.call("POST", "/api/jobs/%s/stretch" % ref, {"stretch": False})
            self.call("PATCH", "/api/jobs/%s" % ref, {"starred": False})


if __name__ == "__main__":
    unittest.main(verbosity=2)
