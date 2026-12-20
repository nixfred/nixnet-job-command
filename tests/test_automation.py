#!/usr/bin/env python3
"""Tests for v0.6.0 plain-text automation: user.md, master.md CV tailoring, PDF render, ATS URL parsing, and autofill packets."""
from __future__ import annotations

import io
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
import zipfile
from http.server import ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "app"))

import ai_answers as AIA  # noqa: E402
import ats_fetch as ATS  # noqa: E402
import autofill as AF  # noqa: E402
import config  # noqa: E402
import custom_answers as CA  # noqa: E402
import onepassword as OP  # noqa: E402
import resume as RES  # noqa: E402
import server  # noqa: E402
import user_md as UMD  # noqa: E402


class AutomationUnitTests(unittest.TestCase):
    def test_navigation_disconnect_does_not_retry_writing_closed_socket(self):
        h = mock.Mock(headers={}, command="GET", close_connection=False)
        h.wfile.write.side_effect = BrokenPipeError
        server.H.send(h, 200, {"mode": "paused"})
        self.assertTrue(h.close_connection)
        h.wfile.write.assert_called_once()
        h.wfile.write.side_effect = OSError("other transport failure")
        with self.assertRaises(OSError):
            server.H.send(h, 200, {})

    def test_ref_inventory_counts_sparse_imports_without_enumerating_gaps(self):
        high = 10 ** 34
        jobs = [{"ref": "J-%s" % ref} for ref in (high, 1, 3, 3, 4)]
        # Fail fast if a regression ever tries to walk the whole ID space.
        with mock.patch.object(server, "range", create=True, side_effect=AssertionError("unbounded range")):
            inventory = server.ref_inventory(jobs)
        self.assertEqual(inventory["unused_count"], high - 4)
        self.assertEqual(inventory["unused_ranges"], ["J-002", "J-005 to J-%d" % (high - 1)])

    def test_readiness_requires_active_role_valid_documents_and_resolved_fields(self):
        job = dict(status="To apply", company="Acme", role="Engineer", ref="J-501",
                   jd="Build Python services.", apply_url="https://example.com/501")
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / "Acme_J-501.pdf"
            pdf.write_bytes(b"%PDF-1.4\n")
            cv = {"pdf_file": pdf.name, "pdf_path": str(pdf)}
            for changes, docs in [
                ({}, None),
                ({"status": "Applied"}, cv),
                ({"status": "Closed"}, cv),
                ({"company_paused": True}, cv),
                ({"form_probe": {"live": False}}, cv),
                ({"form_probe": {"needs_login": True}}, cv),
                ({"form_probe": {"has_bot_gate": True}}, cv),
                ({"jd": ""}, cv),
                ({"apply_url": "not a URL"}, cv),
                ({"questions": [{"type": "file", "label": "Cover Letter", "required": True}]}, cv),
                ({}, dict(cv, guard={"ok": False, "issues": ["Unsupported claim"]})),
                ({}, dict(cv, cover_letter={"rule_hits": [{"phrase": "unsupported"}]})),
            ]:
                with self.subTest(changes=changes, docs=docs):
                    packet = AF.build_packet(dict(job, **changes), resume_bundle=docs)
                    self.assertFalse(packet["readiness"]["ready_for_autofill"])
                    self.assertNotIn("ready", packet["blocker_tags"])
                    self.assertNotEqual(packet["fill_mode"], "auto_ready")
                    self.assertTrue(packet["stop_reasons"])
            packet = AF.build_packet(dict(job, questions=[
                {"label": "Cover letter", "type": "file", "required": False},
                {"label": "I consent to terms", "type": "checkbox", "required": True},
            ]), resume_bundle=cv)
            self.assertTrue(packet["readiness"]["ready_for_autofill"])
            self.assertEqual(packet["stop_reasons"], [])
            self.assertIn("consent_waiting", packet["blocker_tags"])
            self.assertEqual(packet["field_plan"][1]["action"], "human_consent")
            cleared = dict(job, hand_fill_cleared_at="2026-01-02",
                           form_probe={"probed_at": "2026-01-01", "needs_login": True},
                           last_fill_report={"at": "2026-01-01", "ok": False, "blockers": [{"kind": "captcha"}]})
            self.assertTrue(AF.build_packet(cleared, resume_bundle=cv)["readiness"]["ready_for_autofill"])
            cleared["form_probe"]["probed_at"] = "2026-01-03"
            self.assertFalse(AF.build_packet(cleared, resume_bundle=cv)["readiness"]["ready_for_autofill"])

    def test_specific_experience_and_source_must_have_evidence(self):
        questions = ["How many years of experience do you have with Rust?",
                     "How many years of Rust experience do you have?",
                     "Years of experience in Rust", "How did you hear about us?", "Passport country"]
        job = dict(company="Acme", role="Engineer", source="Added by hand",
                   custom_answers=[{"id": "experience", "q": "What experience?", "a": "General essay."}],
                   questions=[{"label": q, "type": "text", "required": True} for q in questions])
        facts = [{"q": "Years of relevant experience", "a": "10"}]
        pkt = AF.build_packet(job, facts=facts, identity_setting={"fields": [{"label": "Country", "value": "USA"}]})
        self.assertEqual([f["action"] for f in pkt["field_plan"]], ["ask_human"] * len(questions))
        self.assertFalse(AIA.is_draftable_question(questions[0], "textarea"))
        facts.append({"q": questions[0], "a": "2"})
        job["source"] = "Indeed search, read 2026-03-15"
        plan = AF.build_packet(job, facts=facts)["field_plan"]
        self.assertEqual(plan[0]["value"], "2")
        self.assertEqual(plan[3]["value"], "Indeed")
        job["questions"][3].update(type="select", options=["Company Website", "LinkedIn"])
        self.assertEqual(AF.build_packet(job, facts=facts)["field_plan"][3]["action"], "ask_human")

    def test_filler_checks_readiness_before_navigating(self):
        sys.path.insert(0, str(REPO / "builder"))
        import form_filler as FF
        import auto_prep as AP
        ctx = mock.Mock()
        packet = dict(status="To apply", can_prepare=True, apply_url="https://example.com/apply")
        with mock.patch.object(FF, "api_call", side_effect=[packet, {"ok": False, "live": False}]):
            self.assertFalse(FF.fill_one_job(ctx, "local", "J-001", "unused")["ok"])
        with mock.patch.object(FF, "api_call", return_value=dict(packet, status="Interview scheduled")) as api:
            self.assertFalse(FF.fill_one_job(ctx, "local", "J-001", "unused")["ok"])
            self.assertEqual(api.call_count, 1)
        ctx.new_page.assert_not_called()
        args = mock.Mock(refs=[], include_stretch=False, force_crawl=False, probe_only=False, starred=False, ats="", top=1)
        with mock.patch.object(AP, "api", return_value=[
            {"ref": "J-001", "can_prepare": False}, {"ref": "J-002", "company_paused": True},
            {"ref": "J-003", "stretch": "1"}, {"ref": "J-004", "can_prepare": True}
        ]):
            self.assertEqual([j["ref"] for j in AP.pick_targets("local", args)], ["J-004"])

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
        job_gh = {"ref": "J-1", "company": "Acme", "role": "SE", "source": "LinkedIn", "ats": "Greenhouse", "apply_url": "https://boards.greenhouse.io/acme/jobs/1", "questions": questions}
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

    def test_v070_cross_host_bundle_portability_and_appledouble_ignore(self):
        tmp_dir = tempfile.mkdtemp(prefix="njc-port-")
        try:
            tdir = os.path.join(tmp_dir, "tailored")
            os.makedirs(tdir, exist_ok=True)
            pdf_name = "J-801_Acme_Alex_Rivera.pdf"
            md_name = "J-801_Acme_Alex_Rivera.md"
            cl_pdf = "J-801_Acme_CoverLetter_Alex_Rivera.pdf"
            Path(tdir, pdf_name).write_bytes(b"%PDF-1.4\n")
            Path(tdir, md_name).write_text("# Alex Rivera\n", encoding="utf-8")
            Path(tdir, cl_pdf).write_bytes(b"%PDF-1.4\n")
            meta = {
                "ref": "J-801",
                "company": "Acme",
                "role": "SE",
                "pdf_file": pdf_name,
                "pdf_path": "/Users/otherhost/old/tailored/" + pdf_name,
                "md_file": md_name,
                "md_path": "/Users/otherhost/old/tailored/" + md_name,
                "cover_letter": {
                    "pdf_file": cl_pdf,
                    "pdf_path": "/Users/otherhost/old/tailored/" + cl_pdf,
                },
            }
            Path(tdir, "Alex_Rivera_Acme_J-801.meta.json").write_text(json.dumps(meta), encoding="utf-8")
            # macOS AppleDouble resource fork must never shadow or break parsing
            Path(tdir, "._Alex_Rivera_Acme_J-801.meta.json").write_bytes(b"\x00\x05\x16\x07junk")

            loaded = RES.load_tailored_bundle(tmp_dir, "J-801")
            self.assertIsNotNone(loaded)
            self.assertEqual(loaded["pdf_path"], os.path.join(tdir, pdf_name))
            self.assertEqual(loaded["md_path"], os.path.join(tdir, md_name))
            self.assertEqual(loaded["cover_letter"]["pdf_path"], os.path.join(tdir, cl_pdf))
            listed = RES.list_tailored(tmp_dir)
            self.assertEqual(len(listed), 1)
            self.assertEqual(listed[0]["ref"], "J-801")
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_v070_render_pdf_atomic_never_serves_stale(self):
        tmp_dir = tempfile.mkdtemp(prefix="njc-pdf-")
        try:
            html_p = os.path.join(tmp_dir, "cv.html")
            pdf_p = os.path.join(tmp_dir, "cv.pdf")
            Path(html_p).write_text("<html><body>CV</body></html>", encoding="utf-8")
            Path(pdf_p).write_bytes(b"%PDF-1.4\nSTALE\n")

            fake_fail = mock.Mock(returncode=1, stdout=b"", stderr=b"chromium crashed")
            with mock.patch.object(RES, "find_browser_binary", return_value="/usr/bin/chromium"), \
                 mock.patch.object(RES.subprocess, "run", return_value=fake_fail):
                res = RES.render_pdf(html_p, pdf_p)
            self.assertFalse(res["ok"])
            self.assertIn("crashed", res.get("error", ""))
            # Original stale PDF was not overwritten with corrupt bytes, and no temp file leaked
            leftovers = [f for f in os.listdir(tmp_dir) if f.endswith(".tmp.pdf") or ".tmp" in f]
            self.assertEqual(leftovers, [])
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def test_v070_ats_eu_ashby_graphql_lever_html_and_ssrf(self):
        eu_gh = ATS.parse_ats_url("https://job-boards.eu.greenhouse.io/euroco/jobs/445566")
        self.assertEqual(eu_gh["ats"], "Greenhouse")
        self.assertEqual(eu_gh.get("region"), "eu")

        eu_lev = ATS.parse_ats_url("https://jobs.eu.lever.co/eurolev/abc-999")
        self.assertEqual(eu_lev["ats"], "Lever")
        self.assertEqual(eu_lev.get("region"), "eu")

        wk = ATS.parse_ats_url("https://apply.workable.com/acmecorp/j/AB12CD34/")
        self.assertEqual(wk["ats"], "Workable")
        self.assertEqual(wk["job_id"], "AB12CD34")

        sr = ATS.parse_ats_url("https://jobs.smartrecruiters.com/AcmeCorp/743999123456-se")
        self.assertEqual(sr["ats"], "SmartRecruiters")
        self.assertEqual(sr["job_id"], "743999123456")

        # Guessed Greenhouse slug returning 404 must NOT falsely mark the job closed (live=None)
        with mock.patch.object(ATS, "_get_json", return_value=(404, None)):
            gh_res = ATS.fetch_greenhouse(["guessedco"], "12345", guessed=True)
        self.assertIsNone(gh_res["live"])

        # Ashby GraphQL applicationForm normalization
        ashby_form = {
            "sections": [{
                "title": "Application",
                "fieldEntries": [
                    {"isRequired": True, "field": {"path": "_systemfield_name", "title": "Full Name", "type": "String"}},
                    {"isRequired": True, "field": {"path": "_systemfield_resume", "title": "Resume", "type": "File"}},
                    {"isRequired": True, "field": {"path": "work_auth", "title": "Authorized in US?", "type": "Boolean"}},
                    {"isRequired": False, "field": {
                        "path": "source", "title": "How did you hear?", "type": "ValueSelect",
                        "selectableValues": [{"label": "LinkedIn", "value": "li"}],
                    }},
                ],
            }]
        }
        norm_q = ATS._normalize_ashby_form(ashby_form)
        self.assertEqual(len(norm_q), 4)
        by_name = {q["name"]: q for q in norm_q}
        self.assertEqual(by_name["_systemfield_resume"]["type"], "input_file")
        self.assertEqual(by_name["work_auth"]["type"], "boolean")
        self.assertEqual(by_name["source"]["options"][0]["label"], "LinkedIn")

        # Lever / universal HTML form parser
        sample_html = """
        <form>
          <label for="f1">Full Name *</label><input id="f1" name="name" type="text" required />
          <label for="f2">Resume</label><input id="f2" name="resume" type="file" required />
          <label for="f3">Work Auth</label>
          <select id="f3" name="auth"><option value="">Select</option><option value="yes">Yes</option></select>
        </form>
        """
        parsed_q, _iframes, forms_count = ATS._parse_html_form_questions(sample_html)
        self.assertEqual(forms_count, 1)
        labels = [q["label"] for q in parsed_q]
        self.assertTrue(any("Full Name" in l for l in labels), labels)
        self.assertTrue(any(q["type"] == "input_file" for q in parsed_q), parsed_q)

        # SSRF guard blocks loopback, tailnet, and cloud metadata IPs
        for bad in ("http://127.0.0.1:8742/api/health", "http://169.254.169.254/latest/meta-data/", "http://host.example.ts.net:8744/", "file:///etc/passwd"):
            ok, err = ATS._validate_public_url(bad)
            self.assertFalse(ok, f"Expected SSRF block for {bad}")
            self.assertTrue(err)

    def test_v070_option_matching_resume_url_and_cover_letter_paragraphs(self):
        # Must not pick "Georgia" the country for US state, or match "US" inside "Australia"
        m1 = AF._match_option("US", [{"label": "Australia", "value": "au"}, {"label": "United States", "value": "us"}])
        self.assertIsNotNone(m1)
        self.assertEqual(m1["value"], "us")

        # "Resume URL" text field is NOT a file upload
        job = {
            "ref": "J-802", "company": "Acme", "role": "SE", "ats": "Custom",
            "apply_url": "https://acme.example.com/apply",
            "questions": [
                {"label": "Link to Resume URL", "name": "resume_url", "type": "input_text", "required": False},
                {"label": "Upload Resume/CV", "name": "resume_file", "type": "input_file", "required": True},
                {"label": "Proof of address", "name": "proof", "type": "file", "required": True},
                {"label": "Attach", "name": "cover_letter", "type": "file", "required": False},
            ],
        }
        pkt = AF.build_packet(job, profile={"display_name": "Alex Rivera"}, facts=[], identity_setting={"fields": []})
        by_name = {f["name"]: f for f in pkt["field_plan"]}
        self.assertNotEqual(by_name["resume_url"]["action"], "upload")
        self.assertEqual(by_name["resume_file"]["action"], "upload")
        self.assertEqual(by_name["proof"]["action"], "ask_human")
        self.assertTrue(pkt["missing_facts"][0]["document"])
        self.assertEqual(by_name["cover_letter"]["action"], "skip_optional")

        # Custom cover_letter preserves double newlines between paragraphs
        cl = CA.cover_letter({"company": "Acme Cloud", "role": "Solutions Engineer", "jd": "Kubernetes and Python"})
        self.assertIn("\n\n", cl)

    def test_v071_field_fixes_and_ai_answer_guardrails(self):
        ident_setting = {
            "fields": [
                {"label": "First name", "value": "Alexander"},
                {"label": "Last name", "value": "Rivera"},
                {"label": "Preferred name", "value": "Alex"},
                {"label": "Email", "value": "alex@example.com"},
                {"label": "LinkedIn", "value": "https://www.linkedin.com/in/alexriveraalexrivera"},
                {"label": "Website", "value": "https://alexrivera.example.com/ai/"},
            ]
        }
        profile = {"display_name": "Alex Rivera", "legal_name": "Alexander Rivera"}
        facts = [{"q": "Requires visa or immigration sponsorship now or in the future", "a": "No"}]
        questions = [
            {"label": "LinkedIn Profile", "name": "q_li", "type": "input_text", "required": False},
            {"label": "Website", "name": "q_web", "type": "input_text", "required": False},
            {"label": "Legal Name (if different than above)", "name": "q_legal", "type": "input_text", "required": False},
            {"label": "Would you like to include your LinkedIn profile, personal website or blog?", "name": "q_combo", "type": "input_text", "required": False},
            {"label": "How did you hear about this job?", "name": "q_hear", "type": "input_text", "required": True},
            {"label": "Do you now or will you in the future require immigration sponsorship to work at Acme?", "name": "q_spon", "type": "multi_value_single_select", "required": True,
             "options": [{"label": "Yes", "value": "1"}, {"label": "No", "value": "0"}]},
            {"label": "Longitude", "name": "longitude", "type": "input_hidden", "required": True},
            {"label": "Latitude", "name": "latitude", "type": "input_hidden", "required": True},
        ]
        job = {"ref": "J-871", "company": "Acme", "role": "SA", "source": "LinkedIn", "ats": "Greenhouse", "apply_url": "https://boards.greenhouse.io/acme/jobs/1", "questions": questions}
        pkt = AF.build_packet(job, profile=profile, facts=facts, identity_setting=ident_setting)
        by_name = {f["name"]: f for f in pkt["field_plan"]}
        self.assertEqual(by_name["q_li"]["value"], "https://www.linkedin.com/in/alexrivera")
        self.assertEqual(by_name["q_web"]["value"], "https://alexrivera.example.com")
        self.assertEqual(by_name["q_legal"]["value"], "Alexander Rivera")
        self.assertEqual(by_name["q_combo"]["value"], "https://alexrivera.example.com")
        self.assertEqual(by_name["q_hear"]["value"], "LinkedIn")
        self.assertEqual(by_name["q_spon"]["value"], "No")
        # Hidden geolocation coords must NEVER pollute field_plan or missing_facts
        self.assertNotIn("longitude", by_name)
        self.assertNotIn("latitude", by_name)
        self.assertEqual(pkt["missing_facts"], [])

        # AI draftable filter: allow open-ended experience/motivation questions, refuse consent/EEO/sponsorship/identity
        self.assertTrue(AIA.is_draftable_question("Have you interacted directly with clients to understand their needs and propose solutions? Explain in 1-2 sentences.", "textarea"))
        self.assertTrue(AIA.is_draftable_question("Why do you want to work at Acme?", "input_text"))
        self.assertFalse(AIA.is_draftable_question("Please acknowledge the Candidate Privacy Notice", "textarea"))
        self.assertFalse(AIA.is_draftable_question("Gender", "input_text"))
        self.assertFalse(AIA.is_draftable_question("Do you require immigration sponsorship?", "input_text"))
        self.assertFalse(AIA.is_draftable_question("LinkedIn Profile", "input_text"))
        self.assertFalse(AIA.is_draftable_question("Longitude", "input_hidden"))

    def test_v072_board_discovery_region_guard_and_slugs(self):
        slugs = ATS._company_board_slugs("Together AI")
        self.assertIn("togetherai", slugs)
        self.assertIn("together", slugs)

        # High similarity matches same-region role
        sc_ok = ATS._score_board_match(
            "Forward Deployed Engineer, Applied AI", "Remote US",
            "Forward Deployed Engineer - Applied AI", "San Francisco, CA / Remote",
        )
        self.assertGreaterEqual(sc_ok, 0.8)

        # Strict region guard rejects EMEA posting when target role is US/Remote
        sc_emea = ATS._score_board_match(
            "Senior Solutions Engineer, Enterprise", "Remote US",
            "Senior Solutions Engineer, Enterprise - EMEA", "London, UK",
        )
        self.assertEqual(sc_emea, 0.0)

        # Mocked Greenhouse board discovery upgrades aggregator link
        fake_gh = (200, {"jobs": [
            {"title": "Forward Deployed Engineer, Applied AI", "location": {"name": "Remote US"}, "absolute_url": "https://job-boards.greenhouse.io/togetherai/jobs/5302781007"},
        ]})
        with mock.patch.object(ATS, "_get_json", return_value=fake_gh):
            hit = ATS.discover_company_ats_job("Together AI", "Forward Deployed Engineer, Applied AI", "Remote US")
        self.assertIsNotNone(hit)
        self.assertEqual(hit["ats"], "Greenhouse")
        self.assertIn("togetherai/jobs/5302781007", hit["url"])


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

    def test_autopilot_api_starts_paused_and_blocks_example_runs(self):
        code, info = self.req("GET", "/api/autopilot")
        self.assertEqual(code, 200)
        self.assertEqual(info["mode"], "paused")
        self.assertTrue(info["setup"])
        self.assertIsNone(info["active"])
        code, _ = self.req("POST", "/api/autopilot", {"action": "start"})
        self.assertEqual(code, 400)
        code, saved = self.req("POST", "/api/autopilot", {"action": "save", "settings": {"daily_limit": 3, "roles": "SE"}})
        self.assertEqual(code, 200)
        self.assertEqual(saved["settings"]["daily_limit"], 3)
        self.assertEqual(saved["mode"], "paused")

    def test_queue_packet_and_preparation_agree_after_rebuild_or_role_change(self):
        _, identity_packet = self.req("GET", "/api/jobs/J-002/packet")
        self.assertEqual(identity_packet["identity"]["first_name"], "Alex")
        self.assertEqual(identity_packet["identity"]["last_name"], "Rivera")

        def fake_pdf(html_path, pdf_path):
            Path(pdf_path).write_bytes(b"%PDF-1.4\n")
            return {"ok": True}

        def assert_ready(ref, expected):
            code, packet = self.req("GET", "/api/jobs/%s/packet" % ref)
            self.assertEqual(code, 200)
            _, jobs = self.req("GET", "/api/jobs")
            job = next(j for j in jobs if j["ref"] == ref)
            _, tri = self.req("GET", "/api/queue/triage")
            self.assertEqual(expected, packet["readiness"]["ready_for_autofill"], packet["stop_reasons"])
            self.assertEqual(expected, "ready" in job["blocker_tags"])
            self.assertEqual(expected, ref in [j["ref"] for j in tri["next_ready"]])
            self.assertEqual(job["fill_mode"], packet["fill_mode"])
            self.assertEqual(job["status"], "To apply")
            self.assertFalse(job.get("date_applied"))
            return job

        master = (REPO / "resumes" / "master.example.md").read_text()
        self.req("POST", "/api/resumes/master", {"markdown": master})
        ref = "J-" + "0" * 33 + "77"
        path = "/api/jobs/" + ref
        code, job = self.req("POST", "/api/jobs", {
            "ref": ref, "company": "Acme Fixture", "role": "Solutions Engineer",
            "apply_url": "https://example.com/jobs/test", "jd": "Build Python services",
            "questions": [{"label": "Cover Letter", "type": "file", "required": True}],
        })
        self.assertEqual(code, 201)
        self.assertFalse(assert_ready(ref, False)["can_prepare"])  # sample profile
        profile = mock.patch.object(server.CFG, "profile_path", "fixture.json")
        profile.start()
        self.addCleanup(profile.stop)
        self.assertTrue(assert_ready(ref, False)["can_prepare"])
        params = {"crawl": False, "ai_answers": False, "queue_only": True}
        with mock.patch.object(RES, "render_pdf", side_effect=fake_pdf):
            code, res = self.req("POST", path + "/prepare", params)
            self.assertEqual(code, 200)
            self.assertFalse(res["blocked"], res.get("errors"))
            self.assertFalse(assert_ready(ref, True)["can_prepare"])
            self.assertTrue(self.req("POST", path + "/prepare", params)[1]["skipped"])
            self.req("PATCH", path, {"jd": "Build Kubernetes services"})
            self.assertTrue(assert_ready(ref, False)["can_prepare"])
            self.req("POST", path + "/prepare", params)
            assert_ready(ref, True)
            self.req("POST", path + "/resume/tailor", {"cover_letter": False})
            self.assertTrue(assert_ready(ref, False)["can_prepare"])
            _, bundle = self.req("GET", path + "/resume")
            self.req("POST", path + "/resume/tailor", {"markdown": bundle["markdown"], "cover_letter": True})
            self.req("PATCH", path, {"role": "Platform Engineer"})
            self.assertFalse(assert_ready(ref, False)["can_prepare"])
            self.assertTrue(self.req("POST", path + "/prepare", params)[1]["skipped"])
            self.assertEqual(self.req("POST", path + "/prepare", {"crawl": False})[0], 400)
            self.req("POST", path + "/resume/tailor", {"markdown": bundle["markdown"]})
            self.assertFalse(assert_ready(ref, False)["has_cover_letter_pdf"])
        # A stale PDF still exists on disk after a text-only rebuild. It cannot authorize a fill.
        self.req("POST", path + "/resume/tailor", {"render_pdf": False})
        self.assertFalse(assert_ready(ref, False)["has_tailored_cv"])
        self.req("PATCH", path, {"status": "On hold"})
        with mock.patch.object(ATS, "probe_application_form") as probe:
            self.assertTrue(self.req("POST", path + "/prepare", {"queue_only": True})[1]["skipped"])
            probe.assert_not_called()

    def test_new_description_refreshes_only_untouched_answers(self):
        _, job = self.req("POST", "/api/jobs", {"company": "Acme Fixture", "role": "Solutions Engineer"})
        path = "/api/jobs/" + job["ref"]
        _, refreshed = self.req("PATCH", path, {"jd": "Kubernetes", "role": "Cloud Architect"})
        answers = refreshed["custom_answers"]
        self.assertIn("Cloud Architect", str(answers["items"]))
        answers["items"][0].update(a="A hand-written answer.", edited=True)
        self.req("PATCH", path, {"custom_answers": answers})
        _, edited = self.req("PATCH", path, {"jd": "Python"})
        self.assertEqual(edited["custom_answers"], answers)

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

        with mock.patch.object(server, "_has_local_desktop", return_value=True), \
                mock.patch.object(RES, "reveal_in_file_manager", side_effect=fake_reveal):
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

            # A desktop client can distinguish an untailored job from a missing file manager.
            code, _ = self.req("POST", "/api/jobs/J-002/resume/reveal", {})
            self.assertEqual(code, 404)

        with mock.patch.object(server, "_has_local_desktop", return_value=False), \
                mock.patch.object(RES, "reveal_in_file_manager") as reveal:
            code, remote = self.req("POST", "/api/jobs/J-001/resume/reveal", {})
            self.assertEqual(code, 200)
            self.assertTrue(remote["skipped"])
            self.assertTrue(remote["remote"])
            self.assertFalse(remote["ok"])
            reveal.assert_not_called()

    def test_new_skills_listed(self):
        code, sk = self.req("GET", "/api/skills")
        self.assertEqual(code, 200)
        names = {s["name"]: s["kind"] for s in sk["skills"]}
        self.assertEqual(names.get("job-tailor-resume-prepare"), "prepare")
        self.assertEqual(names.get("job-batch-prepare"), "prepare")
        self.assertEqual(names.get("job-sync-markdown"), "tool")

    def test_v070_fill_report_fail_loudly_and_recovery(self):
        code, fail_res = self.req("POST", "/api/jobs/J-001/fill-report", {
            "ok": False,
            "ats": "Workday",
            "actor": "njc-extension",
            "filled": [{"label": "Email", "value": "alex@example.com"}],
            "failed_fields": [{"label": "Workday Account", "error": "login wall required"}],
            "blockers": ["login_wall"],
        })
        self.assertEqual(code, 200)
        self.assertFalse(fail_res["ok"])
        self.assertTrue(fail_res["hand_fill_needed"])
        self.assertTrue(fail_res["job"]["hand_fill_needed"])
        self.assertIn("HAND FILL", fail_res["job"].get("next_action", ""))

        # Visible in /api/stats and /api/jobs?hand_fill=1
        code, st = self.req("GET", "/api/stats")
        self.assertEqual(code, 200)
        self.assertGreaterEqual(st.get("hand_fill_needed", 0), 1)
        code, hf_jobs = self.req("GET", "/api/jobs?hand_fill=1")
        self.assertEqual(code, 200)
        self.assertTrue(any(j["ref"] == "J-001" for j in hf_jobs))

        # Recovery clears hand_fill_needed when a clean fill succeeds
        code, ok_res = self.req("POST", "/api/jobs/J-001/fill-report", {
            "ok": True,
            "ats": "Workday",
            "actor": "njc-extension",
            "filled": [{"label": "Email", "value": "alex@example.com"}],
            "failed_fields": [],
            "blockers": [],
            "missing_required": [],
        })
        self.assertEqual(code, 200)
        self.assertTrue(ok_res["ok"])
        self.assertFalse(ok_res["hand_fill_needed"])
        self.assertFalse(ok_res["job"]["hand_fill_needed"])

    def test_v070_extension_bundle_cors_default_resume_and_onepassword(self):
        # Extension CORS preflight allowed
        req = urllib.request.Request(
            self.base + "/api/jobs/J-001/packet",
            method="OPTIONS",
            headers={"Origin": "chrome-extension://abcdefghijklmnop", "Access-Control-Request-Method": "GET"},
        )
        with urllib.request.urlopen(req, timeout=10) as resp:
            self.assertEqual(resp.status, 204)
            self.assertEqual(resp.headers.get("Access-Control-Allow-Origin"), "chrome-extension://abcdefghijklmnop")

        # Extension bundle zip includes stamped server origin
        code, zip_bytes = self.req("GET", "/api/extension/bundle.zip")
        self.assertEqual(code, 200)
        with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
            names = set(zf.namelist())
            self.assertIn("nixnet-autofill-extension/manifest.json", names)
            self.assertIn("nixnet-autofill-extension/content.js", names)
            self.assertIn("nixnet-autofill-extension/background.js", names)
            self.assertIn("nixnet-autofill-extension/config.json", names)
            cfg_json = json.loads(zf.read("nixnet-autofill-extension/config.json").decode("utf-8"))
            self.assertTrue(cfg_json["server_url"].startswith("http"))

        # Default resume download endpoint + ?download=1 header
        os.makedirs(server.RESUMES, exist_ok=True)
        Path(server.RESUMES, server.CFG.default_resume).write_bytes(b"%PDF-1.4\nDEFAULT\n")
        req_dl = urllib.request.Request(self.base + "/api/resumes/default?download=1", method="GET")
        with urllib.request.urlopen(req_dl, timeout=10) as resp:
            self.assertEqual(resp.status, 200)
            self.assertIn("attachment;", resp.headers.get("Content-Disposition") or "")
            self.assertTrue(resp.read().startswith(b"%PDF-"))

        # 1Password status & client-pushed sync
        code, op_st = self.req("GET", "/api/onepassword/status")
        self.assertEqual(code, 200)
        self.assertIn("vault", op_st)
        self.assertIn("client_sync_command", op_st)

        code, op_sync = self.req("POST", "/api/onepassword/sync", {
            "vault": "Job Hunter",
            "item_title": "Alex Rivera",
            "fields": [
                {"label": "Email", "value": "alex@example.com"},
                {"label": "Phone", "value": "+1-555-0100"},
                {"label": "Password", "value": "should-be-stripped"},
            ],
        })
        self.assertEqual(code, 200)
        self.assertTrue(op_sync["ok"])
        self.assertEqual(op_sync["fields_count"], 2)
        labels = [f["label"] for f in op_sync["identity"]["fields"]]
        self.assertNotIn("Password", labels)

        # Re-running server.init() on a populated DB must NEVER wipe or re-seed
        code, added = self.req("POST", "/api/jobs", {"company": "PersistCo", "role": "Staff SE", "status": "To apply"})
        self.assertEqual(code, 201)
        new_ref = added["ref"]
        server.init()
        code, fetched = self.req("GET", "/api/jobs/" + new_ref)
        self.assertEqual(code, 200)
        self.assertEqual(fetched["company"], "PersistCo")

    def test_v071_draft_answers_endpoint_with_mock_llm_and_fallback(self):
        fake_llm_reply = (
            "<think>checking dossier</think>\n"
            "```json\n"
            '{"q0": "I have led enterprise discovery engagements and built fixed-price proofs of concept.", '
            '"q1": "Acme Cloud builds private AI tooling that matches my Kubernetes and MCP systems work."}\n'
            "```"
        )
        orig_llm = dict(server.CFG.llm)
        try:
            server.CFG.llm.update({"url": "http://127.0.0.1:11434/v1", "model": "test-model", "effort": "none"})
            with mock.patch.object(AIA, "_call_openai_compat", return_value=(fake_llm_reply, "test-model")):
                code, res = self.req("POST", "/api/jobs/J-001/draft-answers", {
                    "force": True,
                    "include_why_company": True,
                    "questions": [
                        {"label": "Have you interacted directly with clients to understand their needs and propose solutions? Explain in 1-2 sentences.", "type": "textarea", "required": True},
                    ],
                })
            self.assertEqual(code, 200)
            self.assertTrue(res["ok"])
            self.assertTrue(res["used_llm"])
            self.assertEqual(res["model"], "test-model")
            self.assertGreaterEqual(res["count"], 2)
            # Persisted on job and visible in packet
            qs = [a["q"] for a in res["answers"]]
            self.assertTrue(any("interacted directly with clients" in q for q in qs), qs)
            self.assertTrue(any("Why do you want to work" in q for q in qs), qs)
            # Zero <think> tags leaked
            for a in res["drafted"]:
                self.assertNotIn("<think>", a["a"])
        finally:
            server.CFG.llm.clear()
            server.CFG.llm.update(orig_llm)

    def test_v073_grok_audit_security_and_correctness_regressions(self):
        # 1. SSRF: IPv4-mapped IPv6 Tailscale CGNAT & loopback must be blocked; headless probe disabled by default
        for bad_ip in ("::ffff:100.64.0.42", "::ffff:127.0.0.1", "::ffff:169.254.169.254", "2002:6440:0001::1", "100.100.100.100"):
            self.assertFalse(ATS._is_public_ip(bad_ip), f"Expected SSRF block for {bad_ip}")
        self.assertTrue(ATS._is_public_ip("1.1.1.1"))
        ok_mapped, err_mapped = ATS._validate_public_url("http://[::ffff:100.64.0.42]:8742/api/health")
        self.assertFalse(ok_mapped)
        self.assertTrue(err_mapped)
        # Headless Chromium probe must be OFF unless NJC_ENABLE_HEADLESS_PROBE=1
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("NJC_ENABLE_HEADLESS_PROBE", None)
            with mock.patch.object(ATS, "_find_headless_chromium", return_value="/usr/bin/chromium") as find_mock:
                self.assertIsNone(ATS.probe_dom_with_chromium("https://example.com/careers"))
                find_mock.assert_not_called()

        # 2. Short stored job_answers (e.g. "Visa") must NOT hijack longer questions via substring containment
        job = {
            "ref": "J-910",
            "company": "Acme Cloud",
            "role": "Solutions Engineer",
            "ats": "Greenhouse",
            "apply_url": "https://boards.greenhouse.io/acme/jobs/1",
            "answers": [{"q": "Visa", "a": "Yes"}],
            "questions": [
                {"label": "Will you now or in the future require immigration visa sponsorship?", "name": "q_spon", "type": "input_text", "required": True},
            ],
        }
        pkt = AF.build_packet(
            job,
            profile={"display_name": "Alex Rivera"},
            facts=[{"q": "Will you require visa sponsorship now or in the future?", "a": "No"}],
            identity_setting={"fields": []},
        )
        q_plan = {f["name"]: f for f in pkt["field_plan"]}["q_spon"]
        self.assertEqual(q_plan["value"], "No")
        self.assertTrue(q_plan["source"].startswith("fact:"), q_plan)

        # 3. 1Password read_identity_fields must fail loudly on unmatched item_ref instead of falling back to items[0]
        fake_items = [{"id": "id-1", "title": "Alex Rivera", "category": "IDENTITY", "vault": "Identity"}]
        with mock.patch.object(OP, "list_vault_identities", return_value=(fake_items, None)):
            res_op, err_op = OP.read_identity_fields("Identity", item_ref="NonExistent Item")
        self.assertIsNone(res_op)
        self.assertIn("not found", (err_op or "").lower())

        # 4. /api/settings rejects secret-looking identity fields with 400 and user_md export defensively strips them
        self.assertTrue(OP.is_secret_field({"label": "Portal password", "value": "x"}))
        self.assertTrue(OP.is_secret_field({"label": "Card PIN", "value": "1234"}))
        self.assertTrue(OP.is_secret_field({"label": "SSN", "value": "000-00-0000"}))
        self.assertFalse(OP.is_secret_field({"label": "Shipping address", "value": "123 Main St"}))
        code, bad_set = self.req("POST", "/api/settings", {
            "identity": {
                "fields": [
                    {"label": "Email", "value": "alex@example.com"},
                    {"label": "Portal password", "value": "super-secret"},
                ]
            }
        })
        self.assertEqual(code, 400)
        self.assertIn("secret", (bad_set.get("error") or "").lower())

        # Defensive user_md export filter even if a secret field were passed directly
        md_out = UMD.export_user_md(
            profile={"display_name": "Alex Rivera"},
            rules=[],
            facts=[],
            identity={"fields": [{"label": "Email", "value": "alex@example.com"}, {"label": "Portal password", "value": "do-not-export"}]},
        )
        self.assertNotIn("do-not-export", md_out)
        self.assertNotIn("Portal password", md_out)

        # 5. /api/profile/facts also rejects secret-looking questions
        code, bad_fact = self.req("POST", "/api/profile/facts", {"q": "Portal password", "a": "secret123"})
        self.assertEqual(code, 400)
        self.assertIn("secret", (bad_fact.get("error") or "").lower())

    def test_v080_part2_grounding_approval_learning_sync_triage_and_wizard(self):
        # 1. Feature 2.1: Wizard button allowlist/denylist & subframe URL guard in builder/form_filler.py
        sys.path.insert(0, str(REPO / "builder"))
        import form_filler as FF
        self.assertTrue(FF.is_safe_wizard_button("Next"))
        self.assertTrue(FF.is_safe_wizard_button("Save and Continue"))
        self.assertTrue(FF.is_safe_wizard_button("Review Application"))
        self.assertTrue(FF.is_safe_wizard_button("Continue", "bottom-navigation-next-button"))
        self.assertFalse(FF.is_safe_wizard_button("Submit"))
        self.assertFalse(FF.is_safe_wizard_button("Submit Application"))
        self.assertFalse(FF.is_safe_wizard_button("Apply Now"))
        self.assertFalse(FF.is_safe_wizard_button("Next", "submit-application-btn"))
        self.assertFalse(FF.is_safe_wizard_button("Next", "", input_type="submit"))
        self.assertFalse(FF.is_safe_wizard_button("Accept Terms"))
        self.assertTrue(FF.is_allowed_frame_url("https://boards.greenhouse.io/acme/jobs/1", "https://acme.example.com/careers"))
        self.assertTrue(FF.is_allowed_frame_url("https://apply.acme.example.com/form", "https://careers.acme.example.com/job"))
        self.assertFalse(FF.is_allowed_frame_url("https://widget.intercom.io/messenger", "https://acme.example.com/careers"))

        # 2. Feature 2.2: Dossier grounding checker flags hallucinated URL, year, %, $, employer, never_say
        master_md = (REPO / "resumes" / "master.example.md").read_text(encoding="utf-8")
        bad_draft = (
            "In 2013 I worked at FakeMegaCorp where I boosted speed by 87% and saved $99M. "
            "See my talk at https://evil-hallucinated.example.org/video as a total rockstar."
        )
        g_bad = AIA.verify_answer_grounding(
            bad_draft,
            master_md=master_md,
            profile={"display_name": "Alex Rivera"},
            facts=[],
            identity_setting={"fields": [{"label": "Website", "value": "https://alex.example.com"}]},
            job={"company": "Acme Cloud", "role": "Solutions Engineer", "jd": "Kubernetes"},
            rules=[{"rule": "No hype", "never_say": ["rockstar"]}],
        )
        self.assertFalse(g_bad["ok"])
        joined_g = " ".join(g_bad["issues"]).lower()
        self.assertIn("evil-hallucinated.example.org", joined_g)
        self.assertIn("2013", joined_g)
        self.assertIn("87%", joined_g)
        self.assertIn("$99m", joined_g)
        self.assertIn("fakemegacorp", joined_g)
        self.assertIn("rockstar", joined_g)

        clean_draft = "I build Kubernetes infrastructure and private AI deployments matching Acme Cloud's engineering focus."
        g_ok = AIA.verify_answer_grounding(
            clean_draft,
            master_md=master_md,
            profile={"display_name": "Alex Rivera"},
            facts=[],
            identity_setting={"fields": [{"label": "Website", "value": "https://alex.example.com"}]},
            job={"company": "Acme Cloud", "role": "Solutions Engineer", "jd": "Kubernetes"},
            rules=[{"rule": "No hype", "never_say": ["rockstar"]}],
        )
        self.assertTrue(g_ok["ok"], g_ok)

        # Accept-then-fill gate: flagged AI draft stays out of field_plan (action=review_ai_draft, value="") until approved!
        code, patched = self.req("PATCH", "/api/jobs/J-001", {
            "questions": [
                {"label": "Why do you want to work at Acme Cloud?", "name": "why_co", "type": "textarea", "required": True},
                {"label": "Do you agree to our privacy policy?", "name": "priv_ok", "type": "checkbox", "required": True},
                {"label": "What is your favorite programming paradigm?", "name": "fav_para", "type": "input_text", "required": True},
            ],
            "answers": [
                {
                    "q": "Why do you want to work at Acme Cloud?",
                    "a": "In 2013 I worked at FakeMegaCorp and I am a rockstar.",
                    "ai_drafted": True,
                    "needs_review": True,
                    "approved": False,
                    "grounding_issues": ["Unverified year in draft: 2013", "Profile rule violation: rockstar"],
                }
            ],
        })
        self.assertEqual(code, 200)
        code, pkt_before = self.req("GET", "/api/jobs/J-001/packet")
        self.assertEqual(code, 200)
        by_name = {f["name"]: f for f in pkt_before["field_plan"]}
        self.assertEqual(by_name["why_co"]["action"], "review_ai_draft")
        self.assertEqual(by_name["why_co"]["value"], "")
        self.assertGreaterEqual(len(pkt_before.get("pending_ai_reviews") or []), 1)

        # Approving while never_say rule is still violated must fail with 400
        code, _ = self.req("POST", "/api/profile/rules", {"rule": "No hype", "never_say": ["rockstar"]})
        self.assertEqual(code, 201)
        code, ap_bad = self.req("POST", "/api/jobs/J-001/answers/approve", {"index": 0})
        self.assertEqual(code, 400)
        self.assertIn("rule", (ap_bad.get("error") or "").lower())

        # Approving with clean edited text promotes answer into field_plan action=fill!
        code, ap_ok = self.req("POST", "/api/jobs/J-001/answers/approve", {
            "index": 0,
            "a": "Acme Cloud's infrastructure work aligns directly with my Kubernetes systems experience.",
        })
        self.assertEqual(code, 200)
        self.assertTrue(ap_ok["ok"])
        by_name_after = {f["name"]: f for f in ap_ok["packet"]["field_plan"]}
        self.assertEqual(by_name_after["why_co"]["action"], "fill")
        self.assertIn("Kubernetes", by_name_after["why_co"]["value"])
        self.assertEqual(len(ap_ok["packet"].get("pending_ai_reviews") or []), 0)

        # 3. Feature 2.3: Learn verified deterministic label mappings (never consent/EEO/AI/unverified!)
        code, _ = self.req("POST", "/api/profile/facts", {"q": "Authorized to work in the United States", "a": "Yes"})
        self.assertEqual(code, 201)
        code, rep = self.req("POST", "/api/jobs/J-001/fill-report", {
            "ok": True,
            "ats": "Greenhouse",
            "wizard_steps": 3,
            "filled": [
                {"label": "Primary US Work Eligibility Status", "source": "fact:Authorized to work in the United States", "verified": True},
                {"label": "I agree to privacy terms", "source": "fact:Authorized to work in the United States", "verified": True},
                {"label": "Gender identity", "source": "fact:Authorized to work in the United States", "verified": True},
                {"label": "Why do you want to work here?", "source": "ai_draft", "verified": True, "ai_drafted": True},
                {"label": "Reverted custom label", "source": "identity:email", "verified": False},
            ],
            "uploaded": [{"label": "Resume", "file": "J-001.pdf"}],
            "failed": [],
            "unmatched_required": [],
            "blockers": [],
        })
        self.assertEqual(code, 200)
        self.assertEqual(rep["learned_count"], 1)
        self.assertEqual(rep["report"]["wizard_steps"], 3)

        code, lm = self.req("GET", "/api/learned-mappings")
        self.assertEqual(code, 200)
        self.assertEqual(lm["count"], 1)
        self.assertEqual(lm["mappings"][0]["label"], "Primary US Work Eligibility Status")

        # Verify learned mapping resolves on a fresh question in packet!
        code, _ = self.req("PATCH", "/api/jobs/J-002", {
            "questions": [{"label": "Primary US Work Eligibility Status", "name": "elig_x", "type": "input_text", "required": True}]
        })
        self.assertEqual(code, 200)
        code, pkt2 = self.req("GET", "/api/jobs/J-002/packet")
        self.assertEqual(code, 200)
        f_elig = {f["name"]: f for f in pkt2["field_plan"]}["elig_x"]
        self.assertEqual(f_elig["value"], "Yes")
        self.assertTrue(f_elig["source"].startswith("learned:fact:"), f_elig)

        # Clear learned mappings endpoint works
        code, cl_res = self.req("POST", "/api/learned-mappings/clear", {"all": True})
        self.assertEqual(code, 200)
        self.assertEqual(cl_res["count"], 0)

        # 4. Feature 2.7: Live DOM question labels sync (labels only, strips typed values & secrets!)
        code, sync_res = self.req("POST", "/api/jobs/J-002/questions/sync", {
            "ats": "Workday",
            "url": "https://acme.myworkdayjobs.com/apply",
            "questions": [
                {"label": "Preferred Start Date", "name": "start_dt", "type": "input_text", "required": True, "value": "SHOULD_NEVER_STORE"},
                {"label": "Portal Password", "name": "pw", "type": "password", "required": True},
                {"label": "Security PIN", "name": "pin", "type": "input_text", "required": True},
                {"label": "How did you hear about us?", "name": "hear_src", "type": "select", "required": True, "options": ["LinkedIn", "Referral"]},
            ],
        })
        self.assertEqual(code, 200)
        self.assertEqual(sync_res["added"], 2)
        code, j2_full = self.req("GET", "/api/jobs/J-002")
        self.assertEqual(code, 200)
        q_labels = [q["label"] for q in j2_full["questions"]]
        self.assertIn("Preferred Start Date", q_labels)
        self.assertIn("How did you hear about us?", q_labels)
        self.assertNotIn("Portal Password", q_labels)
        self.assertNotIn("Security PIN", q_labels)
        for q in j2_full["questions"]:
            self.assertNotIn("value", q)

        # 5. Feature 2.4 & 2.5: Blocker-grouped queue triage + shared missing-fact rollup
        code, tri = self.req("GET", "/api/queue/triage")
        self.assertEqual(code, 200)
        self.assertIn("counts", tri)
        self.assertIn("shared_missing_facts", tri)
        self.assertIn("next_ready", tri)
        self.assertGreaterEqual(tri["counts"]["consent_waiting"], 1)
        self.assertTrue(any("favorite programming paradigm" in mf["label"].lower() for mf in tri["shared_missing_facts"]))
        # Answering shared fact once clears it across triage!
        code, _ = self.req("POST", "/api/profile/facts", {"q": "What is your favorite programming paradigm?", "a": "Pragmatic modular systems"})
        self.assertEqual(code, 201)
        code, tri2 = self.req("GET", "/api/queue/triage")
        self.assertEqual(code, 200)
        self.assertFalse(any("favorite programming paradigm" in mf["label"].lower() for mf in tri2["shared_missing_facts"]))

        # 6. Feature 2.6: Portal login card metadata with safe op hint (NEVER password or --reveal!)
        fake_logins = {
            "available": True,
            "portal_domain": "acme.myworkdayjobs.com",
            "matches": [{
                "id": "login-1",
                "title": "Acme Workday",
                "vault": "Personal",
                "urls": ["https://acme.myworkdayjobs.com"],
                "op_hint": 'op item get "Acme Workday" --vault "Personal" --fields label=username',
            }],
        }
        with mock.patch.object(OP, "find_portal_logins", return_value=fake_logins):
            code, op_job = self.req("GET", "/api/jobs/J-002/onepassword")
        self.assertEqual(code, 200)
        self.assertEqual(op_job["vault"], server.CFG.identity_vault)
        self.assertIn("check-login J-002", op_job.get("check_login_command") or "")
        m0 = op_job["portal_logins"]["matches"][0]
        self.assertIn("--fields label=username", m0["op_hint"])
        self.assertNotIn("password", m0["op_hint"].lower())
        self.assertNotIn("--reveal", m0["op_hint"].lower())

    def test_v080_second_bug_hunt_security_and_safety_regressions(self):
        """Regression suite for all P0/P1 findings from the 4-way v0.8.0 adversarial bug hunt."""
        import ats_fetch as ATSF
        import form_filler as FF
        import onepassword as OP
        import user_md as UMD

        # 1. Secret write bypasses blocked across /api/profile/facts (topic & value), /api/settings, and /api/onepassword/sync
        fake_gh_tok = "ghp_" + ("x" * 36)
        fake_sk_tok = "sk-" + ("test" * 6)
        code, r_topic = self.req("POST", "/api/profile/facts", {"topic": "Portal Password", "a": "hunter2"})
        self.assertEqual(code, 400, r_topic)
        code, r_val = self.req("POST", "/api/profile/facts", {"q": "Favorite key", "a": fake_gh_tok})
        self.assertEqual(code, 400, r_val)
        code, r_set_facts = self.req("POST", "/api/settings", {"profile_facts": [{"q": "Recovery token", "a": "secret"}]})
        self.assertEqual(code, 400, r_set_facts)
        code, r_set_bad_type = self.req("POST", "/api/settings", {AF.LEARNED_MAP_KEY: "not-a-dict"})
        self.assertEqual(code, 400, r_set_bad_type)
        code, r_op_sync = self.req("POST", "/api/onepassword/sync", {
            "vault": "Job Hunter",
            "fields": [
                {"label": "Email", "value": "alex@example.com"},
                {"label": "Custom Field", "type": "CONCEALED", "value": "topsecret123"},
                {"label": "Note", "purpose": "NOTES", "value": "private notes"},
                {"label": "API Secret", "value": fake_sk_tok},
            ],
        })
        self.assertEqual(code, 200, r_op_sync)
        self.assertEqual(r_op_sync["fields_count"], 1)

        # user_md strips secret facts on both export and parse
        exported_md = UMD.export_user_md(
            facts=[
                {"q": "Authorized to work", "a": "Yes"},
                {"q": "Portal Password", "a": "s3cr3t"},
                {"q": "Normal Fact", "a": fake_gh_tok},
            ]
        )
        self.assertIn("Authorized to work", exported_md)
        self.assertNotIn("Portal Password", exported_md)
        self.assertNotIn(fake_gh_tok, exported_md)
        parsed_md = UMD.parse_user_md(
            "## Confirmed Facts\n\n| Question | Answer | Confirmed | Note |\n| --- | --- | --- | --- |\n"
            "| Authorized to work | Yes | 2026-01-01 | |\n"
            "| Portal Password | s3cr3t | 2026-01-01 | |\n"
            "| Normal Fact | %s | 2026-01-01 | |\n" % fake_gh_tok
        )
        self.assertEqual(len(parsed_md["facts"]), 1)
        self.assertEqual(parsed_md["facts"][0]["q"], "Authorized to work")

        # 2. 1Password op_hint uses shlex.quote + `--` against shell injection & excludes shared ATS hosts
        with mock.patch.object(OP, "find_op_binary", return_value="/usr/bin/op"), mock.patch.object(OP, "auth_mode", return_value="service_account"):
            fake_rows = [
                {"id": "", "title": '$(touch /tmp/pwn) Acme', "vault": {"name": "Work's Vault"}, "urls": [{"href": "https://acme.example.com/login"}]},
                {"id": "2", "title": "Random Greenhouse Login", "vault": {"name": "Work"}, "urls": [{"href": "https://boards.greenhouse.io/otherco"}]},
            ]
            fake_proc = mock.Mock(returncode=0, stdout=json.dumps(fake_rows), stderr="")
            with mock.patch("subprocess.run", return_value=fake_proc):
                res_op = OP.find_portal_logins("https://boards.greenhouse.io/acme/jobs/1", company="Acme")
        self.assertEqual(len(res_op["matches"]), 1, res_op)
        hint = res_op["matches"][0]["op_hint"]
        self.assertIn("-- ", hint)
        self.assertIn("'$(touch /tmp/pwn) Acme'", hint)

        # 3. Sponsorship vs work-authorization inversion & tech-specific years non-fabrication
        facts_sw = [
            {"q": "Authorized to work in the United States", "a": "Yes"},
            {"q": "Require visa sponsorship", "a": "No"},
            {"q": "Years of relevant experience", "a": "15"},
        ]
        pkt_sw = AF.build_packet(
            {
                "ref": "J-SW", "company": "CloudCo", "role": "Staff Engineer", "status": "To apply",
                "questions": [
                    {"label": "Do you require work authorization sponsorship?", "name": "q_spon", "type": "select", "required": True, "options": [{"label": "Yes", "value": "yes"}, {"label": "No", "value": "no"}]},
                    {"label": "Are you authorized to work in the US without sponsorship?", "name": "q_auth", "type": "select", "required": True, "options": [{"label": "Yes", "value": "yes"}, {"label": "No", "value": "no"}]},
                    {"label": "How many years of Rust experience do you have?", "name": "q_rust", "type": "input_text", "required": True},
                    {"label": "How many years of professional experience do you have?", "name": "q_tot", "type": "input_text", "required": True},
                    {"label": "Upload Portfolio / Work Sample", "name": "q_port", "type": "input_file", "required": False},
                    {"label": "Tell us your preference", "name": "q_opt_eeo", "type": "select", "required": False, "options": [{"label": "Hispanic or Latino", "value": "h"}, {"label": "Decline to self-identify", "value": "d"}]},
                ],
            },
            profile={"display_name": "Alex Rivera"},
            facts=facts_sw,
        )
        fp_sw = {f["name"]: f for f in pkt_sw["field_plan"]}
        self.assertEqual(fp_sw["q_spon"]["value"], "No", fp_sw["q_spon"])
        self.assertEqual(fp_sw["q_auth"]["value"], "Yes", fp_sw["q_auth"])
        self.assertEqual(fp_sw["q_rust"]["action"], "ask_human", fp_sw["q_rust"])
        self.assertEqual(fp_sw["q_tot"]["value"], "15", fp_sw["q_tot"])
        self.assertEqual(fp_sw["q_port"]["action"], "skip_optional", fp_sw["q_port"])
        self.assertEqual(fp_sw["q_opt_eeo"]["action"], "skip_voluntary", fp_sw["q_opt_eeo"])

        # 4. Grounding URL query preservation & strict employer matching + deterministic fallback stays needs_review=True
        g_url = AIA.verify_answer_grounding(
            "Watch my demo at https://alex.example.com/fake-talk?v=999 where I worked at CloudScale Systems.",
            master_md="# Alex Rivera\nBuilt cloud systems at Acme Corp (2020-2025).\n",
            profile={"display_name": "Alex Rivera"},
            identity_setting={"fields": [{"label": "Website", "value": "https://alex.example.com"}]},
            job={"company": "TargetCo", "role": "Architect", "jd": "Kubernetes"},
        )
        self.assertFalse(g_url["ok"])
        joined_u = " ".join(g_url["issues"]).lower()
        self.assertIn("fake-talk", joined_u)
        self.assertIn("cloudscale systems", joined_u)

        # Deterministic fallback ALWAYS sets needs_review=True, approved=False
        fb_res = AIA.draft_answers(
            {"ref": "J-FB", "company": "TargetCo", "role": "Architect", "jd": "Kubernetes", "questions": [{"label": "Why do you want to work at TargetCo?", "type": "textarea", "required": True}]},
            master_md="# Alex Rivera\nKubernetes infrastructure engineer.\n",
            profile={"display_name": "Alex Rivera"},
            llm_cfg={},
        )
        self.assertTrue(fb_res["drafted"])
        self.assertTrue(fb_res["drafted"][0]["needs_review"])
        self.assertFalse(fb_res["drafted"][0]["approved"])

        # 5. Learned mappings reject flagged/substring/non-allowlisted identity keys & unverified fills
        self.assertFalse(AF.can_learn_label("Custom Field", "identity:password"))
        self.assertFalse(AF.can_learn_label("Custom Field", "identity:raw_fields"))
        self.assertTrue(AF.can_learn_label("Primary Work Phone", "identity:phone"))
        code, rep_sub = self.req("POST", "/api/jobs/J-001/fill-report", {
            "ok": True,
            "ats": "Ashby",
            "wizard_steps": "bad-int",
            "filled": [
                {"label": "Substring guessed field", "source": "identity:phone", "verified": True, "match_kind": "substring"},
                {"label": "Flagged field", "source": "identity:phone", "verified": True, "flagged": True},
                {"label": "Missing verified bool", "source": "identity:phone"},
            ],
            "uploaded": [{"label": "Resume", "file": "J-001.pdf"}],
            "failed": [],
            "unmatched_required": [],
            "blockers": [],
        })
        self.assertEqual(code, 200, rep_sub)
        self.assertEqual(rep_sub["learned_count"], 0)
        self.assertEqual(rep_sub["report"]["wizard_steps"], 1)

        # 6. SSRF checks block deprecated IPv6 site-local & malformed ports
        self.assertFalse(ATSF._is_public_ip("fec0::1"))
        ok_port, err_port, _ = ATSF._resolve_public_url("https://example.com:99999/apply")
        self.assertFalse(ok_port)
        self.assertTrue(err_port)

        # 7. Wizard button safety refuses <button type="submit">, Agree/Consent/Login, and about:blank frames
        self.assertFalse(FF.is_safe_wizard_button("Continue", "", input_type="submit", is_known_wizard_footer=False))
        self.assertTrue(FF.is_safe_wizard_button("Continue", "", input_type="submit", is_known_wizard_footer=True))
        self.assertFalse(FF.is_safe_wizard_button("Agree and Continue"))
        self.assertFalse(FF.is_safe_wizard_button("Sign In"))
        self.assertFalse(FF.is_safe_wizard_button("", "bottom-navigation-next-button"))
        self.assertFalse(FF.is_allowed_frame_url("about:blank", "https://acme.example.com/careers"))
        self.assertFalse(FF.is_allowed_frame_url("about:srcdoc", "https://acme.example.com/careers"))

        # 8. clear_hand_fill clears probe/report hand-fill flag cleanly & DERIVED_FIELDS aren't persisted
        code, _ = self.req("PATCH", "/api/jobs/J-002", {
            "form_probe": {"fill_mode": "hand_fill", "hand_fill_reasons": ["CAPTCHA"], "probed_at": "2026-01-01T00:00:00"},
            "hand_fill_needed": True,
            "hand_fill_reason": "CAPTCHA",
            "blocker_tags": ["should_not_persist"],
        })
        self.assertEqual(code, 200)
        code, _ = self.req("PATCH", "/api/jobs/J-002", {"hand_fill_needed": False, "hand_fill_reason": "", "clear_hand_fill": True})
        self.assertEqual(code, 200)
        code, pkt_clr = self.req("GET", "/api/jobs/J-002/packet")
        self.assertEqual(code, 200)
        self.assertFalse(pkt_clr["hand_fill_needed"])

        # 9. Extension must NEVER run passive /api/lookup on page loads or pop up unsolicited MATCHED HUDs
        bg_src = (REPO / "extension" / "background.js").read_text(encoding="utf-8")
        ct_src = (REPO / "extension" / "content.js").read_text(encoding="utf-8")
        self.assertIn("allowUrlLookup: Boolean(fromPopup)", bg_src)
        self.assertIn("NEVER_JOB_HOST_RE", bg_src)
        self.assertIn("MULTI_SERVICE_BASE_DOMAINS", bg_src)
        self.assertIn('resolved.source === "tab_handoff"', ct_src)


if __name__ == "__main__":
    unittest.main()
