"""Scheduled public job discovery and local application preparation.

Only the tracker process owns the timer. HTTP requests update durable control state
under the server's database lock. No network or PDF work takes place under that lock.
"""
import json
import re
import threading
import time
import traceback
import uuid
from contextlib import closing, contextmanager
from urllib.parse import urlparse

import ats_fetch as ATS
import company_policy as CP
import duplicates as DUP
import resume as RES


# A board identifier is data, never a user-controlled URL to fetch.
BOARDS = {
    "greenhouse": ("Greenhouse", "job-boards.greenhouse.io", "boards-api.greenhouse.io/v1/boards/{}/jobs"),
    "greenhouse-eu": ("Greenhouse", "job-boards.eu.greenhouse.io", "boards-api.eu.greenhouse.io/v1/boards/{}/jobs"),
    "ashby": ("Ashby", "jobs.ashbyhq.com", "api.ashbyhq.com/posting-api/job-board/{}"),
    "lever": ("Lever", "jobs.lever.co", "api.lever.co/v0/postings/{}?mode=json"),
    "lever-eu": ("Lever", "jobs.eu.lever.co", "api.eu.lever.co/v0/postings/{}?mode=json"),
}
BOARD_HOSTS = {row[1]: key for key, row in BOARDS.items()}
BOARD_HOSTS["boards.greenhouse.io"] = "greenhouse"
BOARDS_PER_RUN = 8
CHECKS_PER_RUN = 24
ALIASES = {
    "se": ["solutions engineer", "solution engineer", "sales engineer"],
    "sa": ["solutions architect", "solution architect"],
    "fde": ["forward deployed engineer", "forward deployed software engineer"],
    "devrel": ["developer relations", "developer advocate"],
}
LIMITS = {"interval_hours": (1, 168), "daily_limit": (1, 50), "min_base": (0, 10000000), "min_score": (0, 100)}


def defaults(profile):
    fit = (profile or {}).get("fit") or {}

    def listed(key):
        field = fit.get(key) or []
        return " | ".join(str(v) for v in field) if isinstance(field, list) else str(field)

    pay = re.sub(r"[,$ ]", "", str(fit.get("min_base_pay") or 0))
    return {
        "roles": listed("kinds"), "locations": listed("locations"), "industries": "", "excluded": "",
        "boards": "", "auto_boards": True, "queue": True, "remote_only": False, "allow_unknown_pay": False,
        "min_base": int(pay) if re.fullmatch(r"\d{1,7}", pay) else 0, "min_score": 70,
        "daily_limit": 5, "interval_hours": 2, "focus": "", "instructions": "",
    }


def terms(text, commas=True):
    return [s.strip() for s in re.split(r"[,|\n;]" if commas else r"[|\n;]", text) if s.strip()]


def board_key(value):
    if value.startswith("https://"):
        u = urlparse(value)
        provider, slug = BOARD_HOSTS.get(u.hostname), u.path.strip("/").split("/")[0]
    else:
        provider, _, slug = value.partition(":")
    if provider not in BOARDS or not ATS.SAFE_SLUG.fullmatch(slug):
        raise ValueError("Use a Greenhouse, Ashby or Lever board, for example Acme = greenhouse:acme.")
    return provider, slug


def configured_boards(settings):
    boards = {}
    for line in terms(settings["boards"], commas=False):
        company, sep, value = line.partition("=") if not line.startswith("https://") else ("", "", line)
        provider, slug = board_key((value if sep else line).strip())
        name = company.strip() if sep else slug
        if not name or len(name) > 100:
            raise ValueError("Give each board a company name of 1 to 100 characters.")
        boards[provider, slug] = name
    if len(boards) > 80:
        raise ValueError("Enter up to 80 boards.")
    return boards


def validate(current, changes):
    if not isinstance(changes, dict) or set(changes) - set(current):
        raise ValueError("Unknown Autopilot settings.")
    result = {**current, **changes}
    for k, v in result.items():
        if k in LIMITS:
            lo, hi = LIMITS[k]
            if type(v) is not int or not lo <= v <= hi:
                raise ValueError("%s must be a whole number from %d to %d." % (k.replace("_", " "), lo, hi))
        elif isinstance(current[k], bool):
            if type(v) is not bool:
                raise ValueError("Expected a checkbox value for " + k)
        elif not isinstance(v, str) or len(v) > (6000 if k == "boards" else 1200):
            raise ValueError("Invalid or oversized " + k)
        else:
            result[k] = v.strip()
    if not any(norm(t) for t in terms(result["roles"])):
        raise ValueError("Add at least one target role.")
    if not configured_boards(result) and not result["auto_boards"] and not result["queue"]:
        raise ValueError("Choose a source or add an employer board.")
    return result


def posting_key(job):
    for url in (job.get("apply_url"), job.get("posting_url")):
        if not url:
            continue
        try:
            info = ATS.parse_ats_url(url)
            if info and not info.get("guessed"):
                return (info["ats"].lower(), info["slugs"][0].lower(), info["job_id"].lower())
        except ValueError:
            continue
    return None


def sources(settings, jobs):
    found = configured_boards(settings)
    if settings["auto_boards"]:
        for j in jobs:
            for url in (j.get("apply_url"), j.get("posting_url")):
                try:
                    key = board_key(str(url or ""))
                except ValueError:
                    continue
                if j.get("company") and ATS.parse_ats_url(url):
                    found.setdefault(key, j["company"])
    return found


def board_jobs(key, company):
    provider, slug = key
    ats, host, endpoint = BOARDS[provider]
    code, data = ATS._get_json("https://" + endpoint.format(slug), timeout=10)
    rows = data.get("jobs") if isinstance(data, dict) else data
    if code != 200 or not isinstance(rows, list):
        raise ValueError("Board unavailable (HTTP %s)." % (code or "timeout"))
    for row in rows:
        if not isinstance(row, dict) or row.get("isListed") is False:
            continue
        title = str(row.get("title") or row.get("text") or "").strip()
        jid = str(row.get("id") or "")
        # Some feeds expose the identifier only in a hosted posting URL.
        if not jid:
            public_url = row.get("jobUrl") or row.get("hostedUrl") or row.get("absolute_url") or row.get("applyUrl")
            parsed = ATS.parse_ats_url(public_url)
            if not parsed or parsed.get("guessed") or parsed["ats"] != ats or parsed["slugs"][0].lower() != slug.lower():
                continue
            jid = parsed["job_id"]
        if not title or not ATS.SAFE_ID.fullmatch(jid) or (ats == "Greenhouse" and not jid.isdigit()):
            continue
        path = "%s/jobs/%s" if ats == "Greenhouse" else "%s/%s"
        url = "https://" + host + "/" + path % (slug, jid)
        loc = row.get("location") or (row.get("categories") or {}).get("location")
        if isinstance(loc, dict):
            loc = loc.get("name")
        yield {"company": company, "role": title, "ats": ats, "apply_url": url, "posting_url": url,
               "location": str(loc or ""), "remote": "Remote" if row.get("isRemote") else row.get("workplaceType") or ""}


def norm(value):
    value = str(value or "").lower()
    value = re.sub(r"\bu\.?s\.?a?\b|\bunited states(?: of america)?\b", "us", value)
    return " ".join(re.findall(r"[^\W_]+", value))


def contains(text, term):
    return bool(term and (" " + term + " ") in (" " + text + " "))


def excluded(company, cfg):
    return any(contains(norm(company), norm(x)) for x in terms(cfg["excluded"]))


def title_matches(role, cfg):
    title = norm(role)
    return any(contains(title, word) for x in terms(cfg["roles"]) for word in [norm(x)] + ALIASES.get(norm(x), []))


def annual_max(job):
    """Use structured annual pay or explicitly labelled dollar base ranges only."""
    comp = str(job.get("comp") or "")
    if re.search(r"\b(EUR|GBP|CAD|AUD|hour|hourly|daily|per day|monthly|OTE)\b|/hr|[£€]", comp, re.I):
        return None
    amount = str(job.get("comp_max") or "")
    if re.fullmatch(r"\d{5,7}(?:\.0+)?", amount):
        return int(float(amount))
    for line in [comp] + str(job.get("jd") or "").splitlines():
        if not line:
            continue
        if line != comp:
            base = re.search(r"\b(base (?:pay|salary)|annual salary)\b", line, re.I)
            if not base:
                continue
            line = line[base.start():base.end() + 90]
        if re.search(r"\b(CAD|AUD|EUR|GBP|hourly|per hour|OTE|monthly|daily)\b|/hr|[£€]", line, re.I):
            continue
        match = re.search(r"(?:\$|USD\s*)(\d{2,3}(?:,\d{3}|[kK])|\d{5,7})(?:\s*(?:-|to|–|—)\s*(?:USD\s*)?\$?(\d{2,3}(?:,\d{3}|[kK])|\d{5,7}))?", line)
        if match:
            return max(int(v.lower().replace(",", "").replace("k", "000")) for v in match.groups() if v)
    return None


def evaluate(job, cfg, master, profile):
    """Return the match score and a plain reason for decisions made from live evidence."""
    if not (job.get("jd") or "").strip():
        return 0, "Missing job description"
    if excluded(job["company"], cfg) or not title_matches(job["role"], cfg):
        return 0, "Outside target roles or companies"
    loc = norm(job.get("location"))
    remote = norm(job.get("remote"))
    remote_ok = contains(remote or loc, "remote") and not any(
        contains(remote + " " + loc, x) for x in ("not remote", "no remote", "hybrid", "on site", "onsite"))
    if cfg["remote_only"] and not remote_ok:
        return 0, "Remote work not confirmed"
    places = terms(cfg["locations"], commas=False)
    if places and not any(all(contains(loc + (" remote" if remote_ok else ""), word) for word in norm(place).split())
                          and norm(place) and ("remote" not in norm(place).split() or remote_ok) for place in places):
        return 0, "Location outside target"
    industries = terms(cfg["industries"])
    if industries and not any(contains(norm(job["jd"] + " " + job["role"]), norm(t)) for t in industries):
        return 0, "Industry keywords missing"
    pay = annual_max(job)
    if cfg["min_base"] and pay is None and not cfg["allow_unknown_pay"]:
        return 0, "Base pay not disclosed"
    if pay is not None and pay < cfg["min_base"]:
        return 0, "Pay below minimum"
    analysis = RES.extract_jd_keywords(job, master, profile=profile)
    score = 60 + round(analysis["coverage_pct"] * .4)
    if score < cfg["min_score"]:
        return score, "Below minimum match"
    reason = "Matched " + ", ".join(analysis["matched"][:4]) if analysis["matched"] else "Target role"
    if pay is None:
        reason += ". Pay unverified"
    return score, reason


def read_live(job):
    """Resolve board alerts to an exact employer posting, never a logged-in job search."""
    url = job.get("apply_url") or job.get("posting_url") or ""
    for link in (url, job.get("posting_url")):
        if link and ATS.parse_ats_url(link, job["company"]):
            url = link
            break
    else:
        found = ATS.discover_company_ats_job(job["company"], job["role"], job.get("location") or "", timeout=5)
        if not found or norm(found.get("title")) != norm(job["role"]) or not posting_key({"apply_url": found["url"]}):
            return None, "No exact employer posting found"
        url = found["url"]
    data = ATS.fetch_posting(url, job["company"], timeout=10)
    if data.get("live") is False:
        return None, "Posting closed"
    if data.get("live") is not True:
        return None, "Could not verify the posting"
    if norm(data.get("title")) != norm(job["role"]):
        return None, "Posting title changed"
    if not str(data.get("jd") or "").strip():
        return None, "Missing job description"
    if not posting_key(job) and job.get("location") and sorted(norm(job["location"]).split()) != sorted(norm(data.get("location")).split()):
        # A different location for the same title can be a different opening.
        return None, "Confirm the employer location"
    result = dict(job, apply_url=url, jd=data["jd"], questions=data.get("questions") or [])
    if data.get("comp") or annual_max({"jd": data["jd"]}):
        result.pop("comp_max", None)  # An older alert may list a different range.
        result.pop("comp", None)
    if job.get("ref"):
        result["_prior"] = {k: job.get(k) for k in ("company", "role", "apply_url", "posting_url", "jd", "updated_at")}
    for field in ("remote", "location", "comp", "employment_type", "ats"):
        if data.get(field):
            result[field] = data[field]
    result["form_probe"] = {"method": "ats_api", "live": True, "ok": True, "ats": data.get("ats"),
                            "questions_count": len(result["questions"])}
    return result, ""


def duplicate(job, existing):
    key = posting_key(job)
    company = norm(job["company"])
    title = DUP.norm_role(job["role"])
    for j in existing:
        if job.get("ref") and job["ref"] == j.get("ref"):
            continue
        if (key and key == posting_key(j)) or (
            norm(j.get("company")) == company and DUP.role_near(title, DUP.norm_role(j.get("role")))
        ):
            return True
    return False


def ring(items, start, size):
    if not items:
        return [], 0
    n = start % len(items)
    return (items[n:] + items[:n])[:size], (n + min(size, len(items))) % len(items)


def start_report(kind, now):
    return {"id": uuid.uuid4().hex, "kind": kind, "started": now, "finished": None, "status": "running", "stage": "Checking sources",
            "counts": dict(found=0, checked=0, matched=0, added=0, prepared=0, ready=0, review=0,
                           skipped=0, errors=0), "reasons": {}, "results": []}


def record(report, outcome, reason, job=None, score=None):
    job = job or {}
    if outcome in ("skipped", "errors"):
        reasons = report["reasons"]
        reasons[reason] = reasons.get(reason, 0) + 1
    report["counts"][outcome] += 1
    if outcome != "skipped" or len(report["results"]) < 30:
        report["results"].append({"outcome": outcome, "reason": reason, "ref": job.get("ref"),
                                  "role": job.get("role", ""), "company": job.get("company", ""), "score": score,
                                  "posting": job.get("apply_url") if outcome == "matched" and not job.get("ref") else None,
                                  "location": job.get("location") or "",
                                  "pay_max": annual_max(job) if outcome in ("matched", "ready", "review") else None})


class Autopilot:
    """One in-process worker shared by all HTTP listeners, with persistent controls."""
    KEY = "autopilot.v1"

    def __init__(self, server):
        self.app = server
        self.wakeup = threading.Event()

    @contextmanager
    def locked(self):
        with self.app._lock, closing(self.app.db()) as c:
            yield c

    def load(self, c):
        row = c.execute("SELECT v FROM meta WHERE k=?", (self.KEY,)).fetchone()
        state = json.loads(row[0]) if row else {
            "settings": defaults(self.app.CFG.profile), "mode": "paused", "next_run": None,
            "pending": None, "active": None, "cancel": False, "history": [], "board_cursor": 0, "queue_cursor": 0,
        }
        state.setdefault("new_cursor", 0)
        today = self.app.today_et().isoformat()
        if state.get("day") != today:
            state.update(day=today, used=[])
        return state

    def save(self, c, state):
        c.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                  (self.KEY, json.dumps(state)))
        c.commit()

    def setup(self, c):
        text, _, exists, example = self.app.load_master_resume()
        setup = []
        if self.app.profile_out(c)["example_profile"]:
            setup.append("Replace the example profile.")
        if not exists or example or not text.strip():
            setup.append("Save your master resume.")
        return setup

    def status(self, c):
        state = self.load(c)
        state.pop("preview_settings", None)
        cfg = state["settings"]
        jobs = self.app.all_jobs(c, light=False)
        cfg_app = self.app.CFG
        return {**state, "used": len(state["used"]), "setup": self.setup(c),
                "ai": bool(cfg_app.llm.get("url") and cfg_app.llm.get("model")),
                "board_count": len(sources(cfg, jobs)), "board_batch": BOARDS_PER_RUN,
                "queue_count": sum(1 for j in jobs if j.get("status") == "To apply" and not self.app.is_stretch(j))}

    def command(self, c, body):
        if not isinstance(body, dict):
            raise ValueError("Expected an action.")
        state = self.load(c)
        action = body.get("action")
        busy = state["active"] or state["pending"]
        if action in ("pause", "stop"):
            state["mode"] = "paused" if action == "pause" else "stopped"
            state["cancel"] = bool(state["active"])
            state["pending"] = None
            state.pop("preview_settings", None)
            if action == "stop":
                state["next_run"] = None
        elif action in ("save", "preview", "start", "run"):
            if busy:
                raise ValueError("A run is already in progress.")
            old = state["settings"]
            cfg = validate(old, body.get("settings", {}))
            if action == "preview":
                state["preview_settings"] = cfg
            elif cfg != old:
                state.update(settings=cfg, board_cursor=0, queue_cursor=0, new_cursor=0)
                if state["mode"] == "scheduled":
                    state["next_run"] = int(time.time()) + cfg["interval_hours"] * 3600
            if action != "save":
                problems = self.setup(c)
                if problems:
                    raise ValueError(" ".join(problems))
                if action == "start":
                    if state["mode"] == "scheduled":
                        raise ValueError("Autopilot is already scheduled.")
                    state.update(mode="scheduled", next_run=state["next_run"] or int(time.time()))
                else:
                    state["pending"] = action
        else:
            raise ValueError("Unknown Autopilot action.")
        self.save(c, state)
        self.wakeup.set()
        return self.status(c)

    def finish(self, c, state, report, status):
        report.update(status=status, stage="", finished=self.app.now())
        state.update(active=None, cancel=False, history=[report] + state["history"][:5])
        self.save(c, state)

    def recover(self):
        with self.locked() as c:
            state = self.load(c)
            if state["active"]:
                self.finish(c, state, state["active"], "interrupted")

    def serve(self):
        self.recover()
        while True:
            self.wakeup.clear()
            try:
                self.tick()
            except Exception:
                traceback.print_exc()
            self.wakeup.wait(30)

    def tick(self):
        with self.locked() as c:
            state = self.load(c)
            if state["active"]:
                return
            due = state["mode"] == "scheduled" and (state["next_run"] or 0) <= time.time()
            kind = state["pending"] or ("scheduled" if due else None)
            if not kind:
                return
            # A capped schedule must not push real results out of the activity history.
            if kind == "scheduled" and len(state["used"]) >= state["settings"]["daily_limit"]:
                state["next_run"] = int(time.time()) + state["settings"]["interval_hours"] * 3600
                self.save(c, state)
                return
            report = start_report(kind, self.app.now())
            state.update(active=report, pending=None, cancel=False)
            if kind == "scheduled":
                state["next_run"] = int(time.time()) + state["settings"]["interval_hours"] * 3600
            preview_settings = state.pop("preview_settings", None)
            self.save(c, state)
            if kind == "preview" and preview_settings:
                state["settings"] = preview_settings
        status = "complete"
        try:
            self.run(state, report)
        except Exception:
            traceback.print_exc()
            record(report, "errors", "Run interrupted by a tracker error. Check the service log.")
            status = "failed"
        finally:
            with self.locked() as c:
                current = self.load(c)
                if current["cancel"]:
                    status = "cancelled"
                elif kind != "preview" and status == "complete":
                    current.update(board_cursor=state["board_cursor"], queue_cursor=state["queue_cursor"], new_cursor=state["new_cursor"])
                self.finish(c, current, report, status)

    def progress(self, report, stage):
        with self.locked() as c:
            state = self.load(c)
            if state["cancel"]:
                return False
            report["stage"] = stage
            state["active"] = report
            self.save(c, state)
            return True

    def run(self, state, report):
        app, cfg = self.app, state["settings"]
        preview = report["kind"] == "preview"
        counts = report["counts"]
        with self.locked() as c:
            problems = self.setup(c)
            if problems:
                record(report, "errors", " ".join(problems))
                return
            if not preview and len(state["used"]) >= cfg["daily_limit"]:
                record(report, "skipped", "Daily limit reached")
                return
            jobs = app.all_jobs(c, light=False)
            policy = CP.company_policy(c, jobs, today=app.today_et())
            CP.annotate_jobs(jobs, policy)
            queue = []
            if cfg["queue"]:
                context = app._packet_context(c)
                bundles = RES.bundle_index(app.RESUMES)
                for j in jobs:
                    if j.get("status") != "To apply" or app.is_stretch(j) or j.get("company_paused"):
                        continue
                    if app._application_packet(j, bundles.get(j["ref"]), context, summary=True)["can_prepare"]:
                        queue.append(j)
        master = RES.parse_master_md(app.load_master_resume()[0])
        boards = list(sources(cfg, jobs).items())
        boards, state["board_cursor"] = ring(boards, state["board_cursor"], BOARDS_PER_RUN)
        new = []
        seen = {posting_key(j) for j in jobs}
        for key, company in boards:
            if excluded(company, cfg) or policy["companies"].get(CP.co_key(company), {}).get("paused"):
                record(report, "skipped", "Employer paused or excluded", {"company": company})
                continue
            if not self.progress(report, "Scanning " + company):
                return
            try:
                for item in board_jobs(key, company):
                    counts["found"] += 1
                    if not title_matches(item["role"], cfg):
                        report["reasons"]["Other job titles"] = report["reasons"].get("Other job titles", 0) + 1
                        counts["skipped"] += 1
                        continue
                    if posting_key(item) in seen or duplicate(item, jobs + new):
                        record(report, "skipped", "Already tracked", item)
                        continue
                    new.append(item)
                    seen.add(posting_key(item))
            except Exception:
                record(report, "errors", "Could not read employer board", {"company": company})
        queue.sort(key=lambda j: (not app.is_starred(j), not bool(posting_key(j)), j["ref"]))
        filtered = []
        counts["found"] += len(queue)
        for item in queue:
            if not title_matches(item["role"], cfg) or excluded(item["company"], cfg):
                record(report, "skipped", "Outside target roles or companies", item)
            else:
                filtered.append(item)
        # Rotate both sources. A stream of new roles must never starve the existing queue.
        slots = max(CHECKS_PER_RUN // 2, CHECKS_PER_RUN - len(new))
        if not boards and not filtered:
            record(report, "skipped", "No matching queue roles or active boards")
        queued, state["queue_cursor"] = ring(filtered, state["queue_cursor"], slots)
        fresh, state["new_cursor"] = ring(new, state["new_cursor"], CHECKS_PER_RUN - len(queued))
        targets = queued + fresh
        counts["deferred"] = len(new) + len(filtered) - len(targets)
        qualified = []
        for job in targets:
            if not self.progress(report, "Verifying " + job["company"]):
                return
            counts["checked"] += 1
            try:
                live, reason = read_live(job)
                if not live:
                    record(report, "skipped", reason, job)
                    continue
                score, why = evaluate(live, cfg, master, app.CFG.profile)
                if not score or score < cfg["min_score"]:
                    record(report, "skipped", why, job, score)
                    continue
                if duplicate(live, jobs) or duplicate(live, [x[1] for x in qualified]):
                    record(report, "skipped", "Already tracked", job)
                    continue
                qualified.append((score, live, why))
            except Exception:
                record(report, "errors", "Could not verify the vacancy", job)
        for score, job, reason in sorted(qualified, key=lambda x: -x[0]):
            if preview:
                record(report, "matched", reason, job, score)
                continue
            counts["matched"] += 1
            if not self.progress(report, "Preparing " + job["company"]):
                return
            try:
                self.prepare(job, score, reason, cfg, report)
            except Exception:
                traceback.print_exc()
                record(report, "errors", "Preparation failed. Check the role and service log.", job, score)

    def prepare(self, job, score, reason, cfg, report):
        """Reserve before expensive work. Only the shared preparation pipeline may write files."""
        app = self.app
        actor = "autopilot"
        ref = job.get("ref")
        with self.locked() as c:
            state = self.load(c)
            if state["cancel"]:
                return
            if len(state["used"]) >= cfg["daily_limit"]:
                return record(report, "skipped", "Daily limit reached", job, score)
            if ref and ref in state["used"]:
                return record(report, "skipped", "Already attempted today", job, score)
            jobs = app.all_jobs(c, light=False)
            policy = CP.company_policy(c, jobs, today=app.today_et())
            if policy["companies"].get(CP.co_key(job["company"]), {}).get("paused") or duplicate(job, jobs):
                return record(report, "skipped", "Employer paused or duplicate", job, score)
            now = app.now()
            job["form_probe"]["probed_at"] = now
            patch = {k: job[k] for k in ("jd", "ats", "apply_url", "form_probe", "remote", "location",
                                          "comp", "employment_type", "questions") if job.get(k)}
            patch["crawled_at"] = now
            if ref:
                current = app.job_out(c, ref, full=False)
                changed = not current or any(current.get(k) != v for k, v in job["_prior"].items())
                if changed or app.is_stretch(current) or not app.job_packet_out(c, ref)["can_prepare"]:
                    return record(report, "skipped", "Role changed during scan", job, score)
                if current.get("triage") == "auto-title" and current.get("fit_score") == 65:
                    patch.update(fit_score=score, tier="A" if score >= 90 else "B" if score >= 70 else "C",
                                 triage="autopilot")
                    if "triaged by title only" in str(current.get("fit_notes") or ""):
                        patch["fit_notes"] = reason
                if current.get("apply_url") and not current.get("posting_url"):
                    patch["posting_url"] = current["apply_url"]
                app.patch_job(c, ref, patch, actor)
            else:
                item = {**patch, "company": job["company"], "role": job["role"], "posting_url": job["posting_url"],
                        "fit_score": score, "fit_notes": reason, "tier": "A" if score >= 90 else "B" if score >= 70 else "C",
                        "source": "Autopilot / %s / %s" % (job["ats"], app.today_et()),
                        "next_action": "Review tailored documents and verify the employer form."}
                app.seed_import(c, {"jobs": [item]}, actor=actor)
                ref = job["ref"] = item["ref"]
                report["counts"]["added"] += 1
            app.add_activity(c, ref, "Autopilot verified the %s posting. %s. No form submitted." % (
                job.get("ats") or "employer", reason), actor=actor)
            state["used"].append(ref)
            self.save(c, state)

        result = app.prepare_job_full_unlocked(ref, {
            "queue_only": True, "crawl": False, "cover_letter": True, "render_pdf": True,
            "focus": terms(cfg["focus"]), "instructions": cfg["instructions"], "include_why_company": True,
        }, actor=actor)
        if result and result.get("skipped"):
            return record(report, "skipped", "Role no longer eligible", job, score)
        if not result or not result.get("ok"):
            return record(report, "errors", "Could not prepare both documents", job, score)
        report["counts"]["prepared"] += 1
        packet = result.get("packet") or {}
        if packet.get("readiness", {}).get("ready_for_autofill"):
            record(report, "ready", reason, job, score)
        else:
            record(report, "review", " ".join(packet.get("stop_reasons") or []) or "Check the application", job, score)
