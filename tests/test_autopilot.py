"""Autopilot integration tests use fictional jobs and block all external transport."""
import json
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))

import autopilot as AP
import server as S

MASTER = (ROOT / "resumes" / "master.example.md").read_text(encoding="utf-8")
PROFILE = json.loads((ROOT / "profile.example.json").read_text(encoding="utf-8"))
URL = "https://job-boards.greenhouse.io/acme/jobs/12"
LISTING = {"title": "Senior Solutions Engineer", "id": 12, "location": {"name": "Remote US"}}
ROLE = {"role": LISTING["title"], "apply_url": URL, "company": "Acme Cloud", "location": "Remote US"}
LIVE = dict(title=ROLE["role"], supported=True, ats="Greenhouse", location=ROLE["location"],
            jd="Enterprise platform. Python and Kubernetes. Annual base salary $160,000 to $190,000.",
            live=True, questions=[])
CFG = dict(boards="Acme Cloud = greenhouse:acme", auto_boards=False, roles="SE", locations="Remote US",
           min_base=150000, min_score=60, daily_limit=1)


class AutopilotTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        tmp = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.multiple(S, DB=os.path.join(tmp, "fixture.db"), SEED="", RESUMES=tmp,
                                           SHOTS=os.path.join(tmp, "shots")))
        stack.enter_context(patch.multiple(S.CFG, profile=PROFILE, profile_path="fixture.json", llm={}))
        Path(tmp, "master.md").write_text(MASTER, encoding="utf-8")
        self.transport = stack.enter_context(patch.object(AP.ATS, "_http_request", side_effect=AssertionError("network")))
        self.feed = stack.enter_context(patch.object(AP.ATS, "_get_json", return_value=(200, {"jobs": [LISTING]})))
        self.live = stack.enter_context(patch.object(AP.ATS, "fetch_posting", return_value=LIVE))

        def render(html, pdf):
            Path(pdf).write_bytes(b"%PDF-1.4\n")
            return {"ok": True}

        self.pdf = stack.enter_context(patch.object(AP.RES, "render_pdf", side_effect=render))
        S.init()
        self.pilot = AP.Autopilot(S)

    def tearDown(self):
        self.transport.assert_not_called()

    def status(self):
        with self.pilot.locked() as c:
            return self.pilot.status(c)

    def command(self, action, cfg=None):
        with self.pilot.locked() as c:
            return self.pilot.command(c, dict(action=action, settings=cfg or {}))

    def jobs(self):
        with self.pilot.locked() as c:
            return S.all_jobs(c, light=False)

    def test_preview_is_non_mutating_and_checks_full_description(self):
        self.pilot.tick()
        self.assertEqual(self.status()["mode"], "paused")
        self.feed.assert_not_called()
        self.command("preview", CFG)
        self.pilot.tick()
        state = self.status()
        self.assertEqual(state["history"][0]["counts"]["matched"], 1)
        self.assertEqual(state["settings"]["boards"], "")
        self.assertEqual(state["used"], 0)
        self.assertFalse(self.jobs())
        self.pdf.assert_not_called()
        self.live.assert_called_once()

    def test_discovery_creates_tailored_review_once_with_daily_limit(self):
        self.feed.return_value = (200, {"jobs": [LISTING, dict(LISTING, id=13, title="Principal Solutions Architect")]})
        self.live.side_effect = lambda url, *a, **kw: LIVE if url == URL else dict(LIVE, title="Principal Solutions Architect")
        self.command("start", dict(CFG, roles="SE, SA", focus="Kubernetes, imaginary-secret-claim"))
        self.pilot.tick()
        state = self.status()
        self.assertEqual(state["mode"], "scheduled")
        self.assertEqual(state["used"], 1)
        self.assertEqual(state["history"][0]["counts"]["matched"], 2)
        self.assertEqual(state["history"][0]["counts"]["prepared"], 1)
        self.assertEqual(state["history"][0]["counts"]["ready"], 1)
        self.assertEqual(state["history"][0]["reasons"]["Daily limit reached"], 1)
        self.assertEqual(len(self.jobs()), 1)
        job = self.jobs()[0]
        self.assertEqual(job["status"], "To apply")
        self.assertEqual(job["jd"], LIVE["jd"])
        self.assertNotIn("date_applied", job)
        self.assertTrue(job["custom_answers"]["items"])
        bundle = AP.RES.load_tailored_bundle(S.RESUMES, job["ref"])
        self.assertNotIn("imaginary-secret-claim", bundle["markdown"])
        self.assertEqual(self.pdf.call_count, 2)
        self.pilot = AP.Autopilot(S)
        self.pilot.recover()
        self.pilot.tick()
        self.assertEqual(self.status()["next_run"], state["next_run"])
        self.command("run")
        self.pilot.tick()
        self.assertEqual(self.pdf.call_count, 2)
        self.assertEqual(self.feed.call_count, 1)
        with patch.object(S, "today_et", return_value=S.today_et().replace(year=2040)):
            self.assertEqual(self.status()["used"], 0)

    def test_paused_stopped_and_interrupted_work(self):
        self.command("start", CFG)
        self.command("pause")
        self.pilot.tick()
        self.feed.assert_not_called()
        self.command("start")

        def interrupt(*args, **kwargs):
            self.assertTrue(self.status()["active"])
            with self.assertRaisesRegex(ValueError, "in progress"):
                self.command("run")
            self.pilot.tick()
            self.command("stop")
            return LIVE

        self.live.side_effect = interrupt
        self.pilot.tick()
        state = self.status()
        self.assertEqual(state["mode"], "stopped")
        self.assertIsNone(state["next_run"])
        self.assertEqual(state["history"][0]["status"], "cancelled")
        self.assertFalse(self.jobs())
        self.assertEqual(self.feed.call_count, 1)
        with self.pilot.locked() as c:
            state = self.pilot.load(c)
            state.update(active=AP.start_report("run", S.now()), used=["J-002"])
            self.pilot.save(c, state)
        AP.Autopilot(S).recover()
        self.assertEqual(self.status()["history"][0]["status"], "interrupted")
        self.assertEqual(self.status()["used"], 1)

    def test_tracked_alert_resolves_only_to_same_role_and_reports_missing_fields(self):
        with self.pilot.locked() as c:
            S.seed_import(c, {"jobs": [dict(ROLE, apply_url="https://example.com/jobs/1", ref="J-710")]})
        self.command("run", dict(CFG, boards=""))
        self.live.return_value = dict(LIVE, questions=[{"label": "What is your new office passphrase?", "type": "text", "required": True}])
        with patch.object(AP.ATS, "discover_company_ats_job", return_value={"url": URL, "title": ROLE["role"]}):
            self.pilot.tick()
        self.assertEqual(len(self.jobs()), 1)
        job = self.jobs()[0]
        self.assertEqual(job["apply_url"], URL)
        self.assertEqual(job["posting_url"], "https://example.com/jobs/1")
        self.assertEqual(job["status"], "To apply")
        self.assertEqual(self.status()["history"][0]["counts"]["review"], 1)

    def test_unavailable_feeds_do_not_block_other_boards_or_reopen_roles(self):
        with self.pilot.locked() as c:
            S.seed_import(c, {"jobs": [dict(ROLE, status="Closed", ref="J-720")]})
        self.feed.side_effect = [(503, None), (200, {"jobs": [LISTING]})]
        self.command("run", dict(CFG, boards="lever:globex\n" + CFG["boards"]))
        self.pilot.tick()
        report = self.status()["history"][0]
        self.assertEqual(report["counts"]["errors"], 1)
        self.assertEqual(report["reasons"]["Already tracked"], 1)
        self.assertEqual(self.jobs()[0]["status"], "Closed")
        self.live.assert_not_called()
        self.pdf.assert_not_called()

    def test_protect_companies_and_recheck_before_writing(self):
        def pause_company(*args, **kwargs):
            with self.pilot.locked() as c:
                AP.CP.upsert_skip(c, ROLE["company"])
                c.commit()
            return LIVE

        self.live.side_effect = pause_company
        self.command("run", CFG)
        self.pilot.tick()
        self.assertEqual(self.status()["history"][0]["counts"]["skipped"], 1)
        self.assertFalse(self.jobs())
        self.pdf.assert_not_called()

    def test_require_verified_live_job_description_and_exact_title(self):
        for change in ({"live": False}, {"live": None}, {"title": "Account Executive"}, {"jd": ""}):
            with self.subTest(change=change):
                self.live.return_value = {**LIVE, **change}
                self.command("run", CFG)
                self.pilot.tick()
                self.assertEqual(self.status()["history"][0]["counts"]["skipped"], 1)
                self.assertFalse(self.jobs())
                self.pdf.assert_not_called()

    def test_filtering_and_pay_are_explicit(self):
        settings = AP.validate(AP.defaults(PROFILE), dict(CFG, remote_only=True, industries="platform"))
        master = AP.RES.parse_master_md(MASTER)
        job = dict(ROLE, jd=LIVE["jd"])
        self.assertEqual(AP.annual_max(job), 190000)
        self.assertGreater(AP.evaluate(job, settings, master, PROFILE)[0], 0)
        for changes in (dict(excluded="Acme"), dict(locations="Remote Canada"), dict(min_base=195000),
                        dict(roles="data scientist"), dict(industries="dairy")):
            with self.subTest(changes=changes):
                self.assertEqual(AP.evaluate(job, dict(settings, **changes), master, PROFILE)[0], 0)
        self.assertEqual(AP.evaluate(dict(job, remote="Hybrid"), settings, master, PROFILE)[0], 0)
        job.update(jd="Python for platform engineering", comp="USD 100/hr")
        self.assertEqual(AP.evaluate(job, settings, master, PROFILE)[0], 0)
        self.assertGreater(AP.evaluate(job, dict(settings, allow_unknown_pay=True), master, PROFILE)[0], 0)

    def test_allowlisted_boards_and_validation(self):
        for bad in [{"boards": "http://localhost"}, {"boards": "ashby:../acme"}, {"roles": ""},
                    {"daily_limit": True}, {"min_base": -1}, {"interval_hours": 0}, {"mode": "scheduled"}]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.command("start", dict(CFG, **bad))
        with self.assertRaises(ValueError):
            self.command("submit")
        with patch.object(S.CFG, "profile_path", "profile.example.json"), self.assertRaises(ValueError):
            self.command("start", CFG)
        self.assertIsNone(self.status()["pending"])
        self.assertEqual(self.status()["mode"], "paused")
        for key, payload, path in [
            ("ashby", {"jobs": [dict(LISTING, id="abc"), dict(LISTING, isListed=False)]}, "jobs.ashbyhq.com/acme/abc"),
            ("lever", [{"id": "abc", "text": "Engineer"}], "jobs.lever.co/acme/abc"),
            ("greenhouse", {"jobs": [LISTING]}, "job-boards.greenhouse.io/acme/jobs/12"),
        ]:
            self.feed.return_value = (200, payload)
            jobs = list(AP.board_jobs((key, "acme"), "Acme"))
            self.assertEqual([j["apply_url"] for j in jobs], ["https://" + path])
            self.assertEqual(AP.sources(AP.defaults(PROFILE), jobs), {(key, "acme"): "Acme"})

    def test_url_only_feed_and_unrelated_company_url(self):
        self.feed.return_value = (200, {"jobs": [
            {"title": "Engineer", "jobUrl": "https://jobs.ashbyhq.com/acme/job-id"},
            {"title": "Engineer", "jobUrl": "https://jobs.ashbyhq.com/another/job-id"},
            {"title": "Engineer", "jobUrl": "https://example.com/acme/job-id"},
        ]})
        records = list(AP.board_jobs(("ashby", "acme"), "Acme"))
        self.assertEqual([j["apply_url"] for j in records], ["https://jobs.ashbyhq.com/acme/job-id"])

    def test_schedule_fires_again_at_deadline_and_rotates(self):
        inputs = dict(CFG, boards="greenhouse:acme\ngreenhouse:globex", daily_limit=2)
        self.live.return_value = dict(LIVE, live=False)
        with patch.object(AP, "BOARDS_PER_RUN", 1), patch.object(AP.time, "time", return_value=1000):
            self.command("start", inputs)
            self.pilot.tick()
            self.pilot.tick()
            self.assertEqual(self.status()["next_run"], 8200)
            self.assertEqual(self.feed.call_count, 1)
            self.assertIn("/acme/", self.feed.call_args.args[0])
        with patch.object(AP, "BOARDS_PER_RUN", 1), patch.object(AP.time, "time", return_value=8200):
            AP.Autopilot(S).tick()
            self.assertEqual(self.feed.call_count, 2)
            self.assertIn("/globex/", self.feed.call_args.args[0])
            self.assertEqual(self.status()["next_run"], 15400)
            self.assertEqual(self.status()["used"], 0)

    def test_preview_does_not_change_active_schedule_or_consume_slots(self):
        self.command("start", CFG)
        self.pilot.tick()
        prior = self.status()
        self.command("preview", dict(CFG, boards="greenhouse:globex", daily_limit=10))
        self.pilot.tick()
        for key in ("next_run", "mode", "used", "settings", "board_cursor"):
            self.assertEqual(prior[key], self.status()[key])
        with patch.object(AP.time, "time", return_value=prior["next_run"]):
            self.pilot.tick()
        self.assertEqual(len(self.status()["history"]), 2)
        self.assertEqual(self.pdf.call_count, 2)

    def test_live_change_during_scan_preserves_manual_updates(self):
        with self.pilot.locked() as c:
            S.seed_import(c, {"jobs": [dict(ROLE, ref="J-701")]})

        def edits(*args, **kwargs):
            with self.pilot.locked() as c:
                S.patch_job(c, "J-701", {"jd": "Manual edit during scan."}, actor="tester")
            return LIVE

        self.live.side_effect = edits
        self.command("run", dict(CFG, boards=""))
        self.pilot.tick()
        self.assertEqual(self.jobs()[0]["jd"], "Manual edit during scan.")
        self.assertEqual(self.status()["used"], 0)
        self.pdf.assert_not_called()

    def test_custom_writing_preferences_are_not_candidate_evidence(self):
        tip = "Use the most relevant project first."
        with patch.object(S.CFG, "llm", {"url": "https://example.com", "model": "fixture"}), \
                patch.object(S.AIA, "_call_openai_compat", return_value=('{"q0":"I build Python services."}', "fixture")) as draft:
            self.command("run", dict(CFG, instructions=tip))
            self.pilot.tick()
            self.assertIn(tip, draft.call_args.args[2])
            self.assertNotIn(tip, draft.call_args.args[3])
        self.assertFalse(any(tip in str(f) for f in PROFILE.get("facts", [])))

    def test_latest_pay_range_takes_priority_over_old_alert(self):
        job, _ = AP.read_live(dict(ROLE, comp="$280,000", comp_max=280000))
        self.assertEqual(AP.annual_max(job), 190000)
        self.assertEqual(AP.evaluate(job, AP.validate(AP.defaults(PROFILE), dict(CFG, min_base=200000)),
                                     AP.RES.parse_master_md(MASTER), PROFILE)[1], "Pay below minimum")
