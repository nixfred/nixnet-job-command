#!/usr/bin/env python3
"""Tests for v0.6.0 plain-text automation: user.md, master.md CV tailoring, PDF render, ATS URL parsing, and autofill packets."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
from unittest import mock
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "app"))

import ats_fetch as ATS  # noqa: E402
import autofill as AF  # noqa: E402
import config  # noqa: E402
import resume as RES  # noqa: E402
import server  # noqa: E402
import user_md as UMD  # noqa: E402


class AutomationUnitTests(unittest.TestCase):
    def test_user_md_export_and_parse_roundtrip(self):
        profile = {
            "display_name": "Alex Rivera",
            "legal_name": "Alex Rivera",
            "location": "Portland, OR",
            "headline": "Solutions Engineer",
            "proofs": {"harborcli": "Built HarborCLI."},
        }
        rules = [{"rule": "Keep claims plain.", "never_say": ["rockstar", "guru"], "added": "2026-01-05"}]
        facts = [
            {"q": "Authorized to work in the United States", "a": "Yes", "confirmed": "2026-01-05", "note": ""},
            {"q": "Notice period", "a": "Two weeks", "confirmed": "2026-01-05", "note": "Flexible"},
        ]
        ident = {"fields": [{"label": "Email", "value": "alex@example.com"}, {"label": "Phone", "value": "+1-555-0100"}]}
        fit = {"min_base_pay": 150000, "locations": ["Remote US", "Portland, OR"], "kinds": ["SE", "FDE"], "notes": "Remote first."}

        md = UMD.export_user_md(profile=profile, rules=rules, facts=facts, identity=ident, fit=fit, updated_at="2026-02-01")
        parsed = UMD.parse_user_md(md)
        self.assertEqual(parsed["identity"]["email"], "alex@example.com")
        self.assertEqual(parsed["fit"]["min_base_pay"], 150000)
        self.assertEqual(parsed["fit"]["kinds"], ["SE", "FDE"])
        self.assertEqual(len(parsed["rules"]), 1)
        self.assertEqual(parsed["rules"][0]["never_say"], ["rockstar", "guru"])
        self.assertEqual(len(parsed["facts"]), 2)
        self.assertEqual(parsed["facts"][1]["a"], "Two weeks")

    def test_master_md_tailor_and_truth_guard(self):
        master_md = (REPO / "resumes" / "master.example.md").read_text(encoding="utf-8")
        job = {
            "ref": "J-901",
            "company": "Acme Cloud",
            "role": "Forward Deployed Engineer - AI Infrastructure",
            "jd": "We need a Forward Deployed Engineer who knows Kubernetes, private LLMs, MCP, GPU inference, Python, and Rust.",
        }
        rules = [{"rule": "No hype.", "never_say": ["rockstar", "ninja"]}]
        res = RES.tailor_resume(master_md, job, rules=rules)
        self.assertEqual(res["analysis"]["archetype"], "fde")
        self.assertIn("Kubernetes", res["analysis"]["matched"])
        self.assertIn("rust", [m.lower() for m in res["analysis"]["missing"]])
        self.assertTrue(res["guard"]["ok"], res["guard"])
        self.assertIn("# Alex Rivera", res["markdown"])
        self.assertNotIn("[tags:", res["markdown"])

        # Verify guard catches never_say phrases and invented employers/years
        bad_md = res["markdown"].replace("## Experience\n", "## Experience\n\n### CTO | FakeCorp | 2099 - Present\n- Total rockstar engineer.\n", 1)
        bad_guard = RES.verify_tailored_cv(bad_md, master_md, rules=rules)
        self.assertFalse(bad_guard["ok"])
        joined = " ".join(bad_guard["issues"]).lower()
        self.assertIn("rockstar", joined)
        self.assertIn("2099", joined)
        self.assertIn("fakecorp", joined)

    def test_resume_html_and_txt_render(self):
        master_md = (REPO / "resumes" / "master.example.md").read_text(encoding="utf-8")
        job = {"ref": "J-902", "company": "Globex AI", "role": "Developer Relations Engineer", "jd": "DevRel field guides open source MCP."}
        res = RES.tailor_resume(master_md, job)
        html_doc = RES.render_resume_html(res["markdown"], style="cyber-cyan")
        txt_doc = RES.render_resume_txt(res["markdown"])
        self.assertIn("<!DOCTYPE html>", html_doc)
        self.assertIn("Alex Rivera", html_doc)
        self.assertIn("ALEX RIVERA", txt_doc)
        self.assertIn("EXPERIENCE", txt_doc)

    def test_ats_url_parsing(self):
        gh1 = ATS.parse_ats_url("https://job-boards.greenhouse.io/acmecloud/jobs/123456")
        self.assertEqual(gh1, {"ats": "Greenhouse", "slugs": ["acmecloud"], "job_id": "123456"})
        gh2 = ATS.parse_ats_url("https://acmecloud.com/careers/open-positions/job?gh_jid=998877", company="Acme Cloud")
        self.assertEqual(gh2["ats"], "Greenhouse")
        self.assertEqual(gh2["job_id"], "998877")
        self.assertIn("acmecloud", gh2["slugs"])
        ash = ATS.parse_ats_url("https://jobs.ashbyhq.com/globex-ai/4dee14d2-a346-470a-b0c8-5dd29466ba6e/application")
        self.assertEqual(ash, {"ats": "Ashby", "slugs": ["globex-ai"], "job_id": "4dee14d2-a346-470a-b0c8-5dd29466ba6e"})
        lev = ATS.parse_ats_url("https://jobs.lever.co/northwind/abc-123-def")
        self.assertEqual(lev, {"ats": "Lever", "slugs": ["northwind"], "job_id": "abc-123-def"})
        self.assertIsNone(ATS.parse_ats_url("https://www.linkedin.com/jobs/view/12345/"))

    def test_autofill_packet_safety_and_name_mode(self):
        ident_setting = {
            "fields": [
                {"label": "First name", "value": "Alexander"},
                {"label": "Last name", "value": "Rivera"},
                {"label": "Preferred name", "value": "Alex"},
                {"label": "Email", "value": "alex@example.com"},
                {"label": "Phone", "value": "+1-555-0100"},
            ]
        }
        profile = {"display_name": "Alex Rivera", "legal_name": "Alexander Rivera"}
        facts = [
            {"q": "Authorized to work in the United States", "a": "Yes"},
            {"q": "Requires visa sponsorship", "a": "No"},
        ]
        questions = [
            {"label": "First Name", "name": "first_name", "type": "input_text", "required": True},
            {"label": "Email", "name": "email", "type": "input_text", "required": True},
            {"label": "Resume/CV", "name": "resume", "type": "input_file", "required": True},
            {"label": "Are you legally authorized to work in the US?", "name": "q1", "type": "multi_value_single_select", "required": True,
             "options": [{"label": "Yes", "value": "1"}, {"label": "No", "value": "0"}]},
            {"label": "Are you currently eligible to work in your country of residence?", "name": "q1b", "type": "multi_value_single_select", "required": True,
             "options": [{"label": "Yes", "value": "1"}, {"label": "No", "value": "0"}]},
            {"label": "Do you now or in the future require visa sponsorship to continue working in your country of residence?", "name": "q2", "type": "multi_value_single_select", "required": True,
             "options": [{"label": "Yes", "value": "1"}, {"label": "No", "value": "0"}]},
            {"label": "Which of the following best describes you?", "name": "q_human", "type": "multi_value_single_select", "required": True,
             "options": [{"label": "I am an AI or automated program", "value": "ai"}, {"label": "I am a human being", "value": "h"}]},
            {"label": "How did you hear about this opportunity?", "name": "q_src", "type": "multi_value_single_select", "required": True,
             "options": [{"label": "Company Website", "value": "web"}, {"label": "LinkedIn", "value": "li"}]},
            {"label": "Gender", "name": "gender", "type": "multi_value_single_select", "required": False},
            {"label": "I certify and agree to the privacy notice", "name": "consent", "type": "checkbox", "required": True},
            {"label": "Favorite obscure benchmark?", "name": "q99", "type": "input_text", "required": True},
        ]
        job_gh = {"ref": "J-1", "company": "Acme", "role": "SE", "ats": "Greenhouse", "apply_url": "https://boards.greenhouse.io/acme/jobs/1", "questions": questions}
        pkt_gh = AF.build_packet(job_gh, profile=profile, facts=facts, identity_setting=ident_setting)
        self.assertEqual(pkt_gh["identity"]["name_mode"], "preferred")
        self.assertEqual(pkt_gh["identity"]["first_name"], "Alex")

        by_name = {f["name"]: f for f in pkt_gh["field_plan"]}
        self.assertEqual(by_name["first_name"]["value"], "Alex")
        self.assertEqual(by_name["email"]["value"], "alex@example.com")
        self.assertEqual(by_name["resume"]["action"], "upload")
        self.assertEqual(by_name["q1"]["action"], "select")
        self.assertEqual(by_name["q1"]["value"], "Yes")
        self.assertEqual(by_name["q1b"]["action"], "select")
        self.assertEqual(by_name["q1b"]["value"], "Yes")
        self.assertEqual(by_name["q2"]["action"], "select")
        self.assertEqual(by_name["q2"]["value"], "No")
        self.assertEqual(by_name["q_human"]["action"], "human_consent")
        self.assertEqual(by_name["q_src"]["action"], "select")
        self.assertEqual(by_name["gender"]["action"], "skip_voluntary")
        self.assertEqual(by_name["consent"]["action"], "human_consent")
        self.assertEqual(by_name["q99"]["action"], "ask_human")
        self.assertEqual(len(pkt_gh["missing_facts"]), 1)

        job_wd = dict(job_gh, ats="Workday", apply_url="https://acme.wd5.myworkdayjobs.com/en-US/jobs/1")
        pkt_wd = AF.build_packet(job_wd, profile=profile, facts=facts, identity_setting=ident_setting)
        self.assertEqual(pkt_wd["identity"]["name_mode"], "legal")
        self.assertEqual(pkt_wd["identity"]["first_name"], "Alexander")

    def test_reveal_in_file_manager_helpers(self):
        self.assertEqual(RES.reveal_label("darwin"), "Show in Finder")
        self.assertEqual(RES.reveal_label("win32"), "Show in Explorer")
        self.assertEqual(RES.reveal_label("linux"), "Show in folder")

        # Missing file fails loudly
        miss = RES.reveal_in_file_manager("/nonexistent/path/resume.pdf", platform="darwin")
        self.assertFalse(miss["ok"])

        with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as tf:
            tf.write(b"%PDF-1.4\n")
            tmp_pdf = tf.name
        try:
            with mock.patch.dict(os.environ, {"NJC_NO_REVEAL": "1"}):
                skipped = RES.reveal_in_file_manager(tmp_pdf, platform="darwin")
                self.assertFalse(skipped["ok"])
                self.assertTrue(skipped.get("skipped"))

            env_clean = dict(os.environ)
            env_clean.pop("NJC_NO_REVEAL", None)
            fake_proc = mock.Mock(returncode=0, stdout=b"", stderr=b"")
            with mock.patch.dict(os.environ, env_clean, clear=True), \
                 mock.patch.object(RES.shutil, "which", return_value="/usr/bin/open"), \
                 mock.patch.object(RES.os.path, "isfile", side_effect=lambda p: True), \
                 mock.patch.object(RES.subprocess, "run", return_value=fake_proc) as run_mock:
                ok = RES.reveal_in_file_manager(tmp_pdf, platform="darwin")
                self.assertTrue(ok["ok"])
                self.assertEqual(ok["engine"], "Finder")
                called_cmd = run_mock.call_args[0][0]
                self.assertEqual(called_cmd[0], "/usr/bin/open")
                self.assertEqual(called_cmd[1], "-R")
                self.assertEqual(called_cmd[2], os.path.realpath(tmp_pdf))
        finally:
            os.unlink(tmp_pdf)


class AutomationApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="njc-auto-test-")
        cls.env_backup = {k: os.environ.get(k) for k in ("NJC_DATA", "NJC_PROFILE", "NJC_SEED", "NJC_PORT", "NJC_RESUMES_DIR", "NJC_USER_MD")}
        os.environ["NJC_DATA"] = cls.tmp
        os.environ["NJC_PROFILE"] = str(REPO / "profile.example.json")
        os.environ["NJC_SEED"] = str(REPO / "seed" / "example_seed.json")
        os.environ["NJC_RESUMES_DIR"] = os.path.join(cls.tmp, "resumes")
        os.environ["NJC_USER_MD"] = os.path.join(cls.tmp, "user.md")
        os.environ["NJC_PORT"] = "0"
        server.apply_runtime()
        server.init()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.H)
        cls.port = cls.httpd.server_address[1]
        cls.base = "http://127.0.0.1:%d" % cls.port
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        for k, v in cls.env_backup.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def req(self, method, path, body=None):
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"X-Actor": "test-suite"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        r = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with urllib.request.urlopen(r, timeout=30) as resp:
                raw = resp.read()
                ct = resp.headers.get("Content-Type") or ""
                return resp.status, (json.loads(raw) if "json" in ct else raw)
        except urllib.error.HTTPError as e:
            raw = e.read()
            try:
                return e.code, json.loads(raw)
            except Exception:
                return e.code, raw

    def test_user_md_endpoints_and_auto_refresh(self):
        code, exp = self.req("POST", "/api/user.md/export", {})
        self.assertEqual(code, 200)
        self.assertTrue(os.path.isfile(exp["path"]))

        code, raw = self.req("GET", "/api/user.md")
        self.assertEqual(code, 200)
        self.assertIn(b"# Candidate Dossier:", raw)

        # Adding a confirmed fact automatically updates user.md on disk
        code, _ = self.req("POST", "/api/profile/facts", {"q": "Willing to travel up to 40%", "a": "Yes, up to 40%."})
        self.assertEqual(code, 201)
        disk = Path(exp["path"]).read_text(encoding="utf-8")
        self.assertIn("Willing to travel up to 40%", disk)

        # Sync edited user.md back into settings
        edited = disk.replace("| Notice period | Two weeks |", "| Notice period | Immediate |")
        code, syn = self.req("POST", "/api/user.md/sync", {"text": edited})
        self.assertEqual(code, 200)
        self.assertTrue(syn["ok"])
        code, prof = self.req("GET", "/api/profile")
        facts_by_q = {f["q"]: f["a"] for f in prof["facts"]}
        self.assertEqual(facts_by_q.get("Notice period"), "Immediate")

    def test_master_tailor_pdf_and_packet_endpoints(self):
        # Save a custom master.md
        master_md = (REPO / "resumes" / "master.example.md").read_text(encoding="utf-8")
        code, ov = self.req("POST", "/api/resumes/master", {"markdown": master_md})
        self.assertEqual(code, 200)
        self.assertTrue(ov["master_exists"])

        # Tailor CV + cover letter for J-001
        code, tailored = self.req("POST", "/api/jobs/J-001/resume/tailor", {"style": "clean-blue", "cover_letter": True, "render_pdf": True})
        self.assertEqual(code, 200)
        self.assertTrue(tailored["tailored"])
        self.assertTrue(tailored["guard"]["ok"])
        self.assertTrue(tailored["md_file"].endswith(".md"))
        self.assertTrue(tailored["cover_letter"]["text"])

        if RES.find_browser_binary():
            self.assertTrue(tailored["pdf_file"].endswith(".pdf"))
            code, pdf_bytes = self.req("GET", tailored["pdf_url"])
            self.assertEqual(code, 200)
            self.assertTrue(pdf_bytes.startswith(b"%PDF-"))

        # Path traversal on /api/resumes/file/ is refused
        code, _ = self.req("GET", "/api/resumes/file/..%2Fmaster.md")
        self.assertEqual(code, 404)

        # Rebuild from edited markdown
        edited_md = tailored["markdown"] + "\n"
        code, rebuilt = self.req("POST", "/api/jobs/J-001/resume/tailor", {"markdown": edited_md, "render_pdf": False})
        self.assertEqual(code, 200)
        self.assertTrue(rebuilt["guard"]["ok"])

        # Packet & one-call prepare (crawl disabled for offline unit test)
        code, prep = self.req("POST", "/api/jobs/J-001/prepare", {"crawl": False, "tailor": True, "render_pdf": False})
        self.assertEqual(code, 200)
        self.assertTrue(prep["live"])
        self.assertIn("readiness", prep["packet"])
        self.assertTrue(prep["packet"]["safety_policy"]["never_submit"])

        # Reveal endpoint + reveal=True on tailor (mocked so tests never pop a file manager)
        code, job_res = self.req("GET", "/api/jobs/J-001/resume")
        self.assertEqual(code, 200)
        self.assertTrue(job_res.get("reveal_label"))

        seen_paths = []
        def fake_reveal(p):
            seen_paths.append(p)
            return {"ok": True, "path": p, "file": os.path.basename(p), "engine": "Finder", "label": "Show in Finder"}

        with mock.patch.object(RES, "reveal_in_file_manager", side_effect=fake_reveal):
            code, rev_tailor = self.req("POST", "/api/jobs/J-001/resume/tailor", {"cover_letter": True, "render_pdf": False, "reveal": True})
            self.assertEqual(code, 200)
            self.assertTrue(rev_tailor["revealed"]["ok"])
            self.assertEqual(len(seen_paths), 1)
            self.assertIn(os.path.join("resumes", "tailored"), seen_paths[0])

            code, rev = self.req("POST", "/api/jobs/J-001/resume/reveal", {})
            self.assertEqual(code, 200)
            self.assertTrue(rev["ok"])
            self.assertEqual(len(seen_paths), 2)

            code, rev_cl = self.req("POST", "/api/jobs/J-001/resume/reveal", {"target": "cover_letter"})
            self.assertEqual(code, 200)
            self.assertTrue(rev_cl["ok"])
            self.assertIn("CoverLetter", seen_paths[2])

        # Reveal on an untailored job returns 404
        code, _ = self.req("POST", "/api/jobs/J-002/resume/reveal", {})
        self.assertEqual(code, 404)

    def test_new_skills_listed(self):
        code, sk = self.req("GET", "/api/skills")
        self.assertEqual(code, 200)
        names = {s["name"]: s["kind"] for s in sk["skills"]}
        self.assertEqual(names.get("job-tailor-resume-prepare"), "prepare")
        self.assertEqual(names.get("job-batch-prepare"), "prepare")
        self.assertEqual(names.get("job-sync-markdown"), "tool")


if __name__ == "__main__":
    unittest.main()
