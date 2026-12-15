#!/usr/bin/env python3
"""Official public ATS job-board API fetcher & pre-connect form probe for NixNet Job Command.

Reads live posting status, full job descriptions, and exact application form
question schemas from public endpoints for:
  - Greenhouse      (boards-api.greenhouse.io & EU boards-api.eu.greenhouse.io)
  - Ashby           (api.ashbyhq.com posting API + jobs.ashbyhq.com ApiJobPosting GraphQL form schema)
  - Lever           (api.lever.co & api.eu.lever.co + /apply HTML form inspection)
  - Workable        (apply.workable.com/api/v3/accounts/<slug>/jobs/<shortcode> + /form)
  - SmartRecruiters (api.smartrecruiters.com/v1/companies/<slug>/postings/<id>)

Also provides `probe_application_form(url, company=None)` to safely pre-connect to ANY
public http(s) posting URL (blocking SSRF to private/loopback/tailnet IPs), follow
aggregator redirects (LinkedIn/Built In/Lensa/company sites -> underlying ATS), detect
embedded ATS iframes, inspect static HTML form controls, detect login walls or bot gates,
and classify whether a role is auto-fillable or requires hand-filling.

Never solves or bypasses CAPTCHAs or login walls. Stdlib only (Python 3.9+).
"""
from __future__ import annotations

import html
from html.parser import HTMLParser
import http.client
import io
import ipaddress
import json
import os
import re
import shutil
import socket
import ssl
import subprocess
import tempfile
import urllib.error
import urllib.request
from urllib.parse import parse_qs, quote, urljoin, urlparse

USER_AGENT = "NixNetJobCommand/0.7 (+https://github.com/nixfred/nixnet-job-command)"
SAFE_SLUG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-]{0,96}$")
SAFE_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9\-]{0,96}$")
MAX_BODY_BYTES = 10 * 1024 * 1024

ALLOWED_ATS_API_HOSTS = frozenset((
    "boards-api.greenhouse.io",
    "boards-api.eu.greenhouse.io",
    "api.ashbyhq.com",
    "jobs.ashbyhq.com",
    "api.lever.co",
    "api.eu.lever.co",
    "jobs.lever.co",
    "jobs.eu.lever.co",
    "apply.workable.com",
    "api.smartrecruiters.com",
))

# ATS platforms where direct in-browser autofill + DataTransfer PDF attachment works reliably.
AUTOFILL_FRIENDLY_ATS = frozenset((
    "Greenhouse", "Ashby", "Lever", "Workable", "SmartRecruiters", "BambooHR", "JazzHR", "Rippling", "Breezy",
))
# ATS platforms that commonly require an employer portal login, multi-step wizard, or manual steps.
LOGIN_HEAVY_ATS = frozenset((
    "Workday", "Microsoft Careers", "Google Careers", "iCIMS", "Oracle ORC", "Taleo", "SuccessFactors",
))


def strip_html(raw):
    """Turn ATS HTML descriptions into readable plain text."""
    if not raw:
        return ""
    s = html.unescape(str(raw))
    if "&lt;" in s and "&gt;" in s:
        s = html.unescape(s)
    s = re.sub(r"(?i)<br\s*/?>", "\n", s)
    s = re.sub(r"(?i)</(p|div|li|h[1-6]|tr)>", "\n", s)
    s = re.sub(r"(?i)<li[^>]*>", "- ", s)
    s = re.sub(r"(?s)<(script|style)[^>]*>.*?</\1>", "", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    s = html.unescape(s)
    lines = [re.sub(r"[ \t]+", " ", l).strip() for l in s.splitlines()]
    out = []
    for l in lines:
        if l:
            out.append(l)
        elif out and out[-1] != "":
            out.append("")
    return "\n".join(out).strip()


def _is_public_ip(ip_str):
    try:
        ip = ipaddress.ip_address(str(ip_str).split("%", 1)[0])
    except ValueError:
        return False
    # Unwrap IPv4-mapped (::ffff:100.64.x.x), 6to4, and Teredo IPv6 addresses so IPv4 rules
    # (especially Tailscale CGNAT 100.64.0.0/10, which IPv6Address.is_private does NOT flag!) apply!
    if isinstance(ip, ipaddress.IPv6Address):
        if ip.ipv4_mapped is not None:
            return _is_public_ip(str(ip.ipv4_mapped))
        if ip.sixtofour is not None and not _is_public_ip(str(ip.sixtofour)):
            return False
        if ip.teredo is not None:
            server_ip, client_ip = ip.teredo
            if not _is_public_ip(str(server_ip)) or not _is_public_ip(str(client_ip)):
                return False
    # Reject loopback, RFC1918, link-local, site-local (fec0::/10), non-global, Carrier-Grade NAT (100.64.0.0/10 = Tailscale!), multicast, reserved.
    if (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or getattr(ip, "is_site_local", False)
        or not getattr(ip, "is_global", True)
    ):
        return False
    if isinstance(ip, ipaddress.IPv4Address) and ip in ipaddress.IPv4Network("100.64.0.0/10"):
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip in ipaddress.IPv6Network("fd7a:115c:a1e0::/48"):
        return False
    return True


def _resolve_public_url(url, allowed_hosts=None):
    """Resolve and verify a public http(s) URL, returning (ok, err, validated_sockaddrs)."""
    try:
        u = urlparse(str(url or "").strip())
        port = u.port or (443 if u.scheme == "https" else 80)
    except ValueError as e:
        return False, "Malformed URL or port: %s" % e, []
    if u.scheme not in ("http", "https") or not u.hostname:
        return False, "Only public http(s) URLs are allowed", []
    host = u.hostname.lower()
    if allowed_hosts is not None and host not in allowed_hosts:
        return False, "Host %r is outside the allowed ATS API domains" % host, []
    if host in ("localhost",) or host.endswith((".local", ".internal", ".ts.net")):
        return False, "Local or tailnet host %r is not allowed" % host, []
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as e:
        return False, "DNS lookup failed for %s: %s" % (host, e), []
    if not infos:
        return False, "DNS returned no addresses for %s" % host, []
    validated = []
    for info in infos:
        addr = info[4][0]
        if not _is_public_ip(addr):
            return False, "Blocked non-public address %s for %s" % (addr, host), []
        validated.append((info[0], info[1], info[2], info[4]))
    return True, None, validated


def _validate_public_url(url, allowed_hosts=None):
    """Verify URL is public http(s) and does not resolve to loopback, RFC1918, metadata, or tailnet IPs."""
    ok, err, _addrs = _resolve_public_url(url, allowed_hosts=allowed_hosts)
    return ok, err


def _connect_pinned(host, port, timeout, source_address, pinned_map, allowed_hosts=None):
    """Open a TCP socket ONLY to pre-validated public IP(s), eliminating DNS-rebinding TOCTOU."""
    key = (str(host).lower(), int(port))
    addrs = pinned_map.get(key)
    if not addrs:
        ok, err, addrs = _resolve_public_url("https://%s:%d/" % (host, int(port)), allowed_hosts=allowed_hosts)
        if not ok:
            raise OSError("Blocked connection to %s: %s" % (host, err))
        pinned_map[key] = addrs
    last_err = None
    for family, socktype, proto, sockaddr in addrs:
        sock = None
        try:
            sock = socket.socket(family, socktype, proto)
            if timeout is not socket._GLOBAL_DEFAULT_TIMEOUT and timeout is not None:
                sock.settimeout(timeout)
            if source_address:
                sock.bind(source_address)
            sock.connect(sockaddr)
            return sock
        except OSError as e:
            last_err = e
            if sock is not None:
                try:
                    sock.close()
                except Exception:
                    pass
    raise last_err or OSError("Could not connect to validated public address for %s" % host)


class _PinnedHTTPHandler(urllib.request.HTTPHandler):
    def __init__(self, pinned_map, allowed_hosts=None):
        super().__init__()
        self._pinned_map = pinned_map
        self._allowed_hosts = allowed_hosts

    def http_open(self, req):
        pmap = self._pinned_map
        ahosts = self._allowed_hosts

        class _Conn(http.client.HTTPConnection):
            def connect(self):
                self.sock = _connect_pinned(self.host, self.port, self.timeout, self.source_address, pmap, ahosts)

        return self.do_open(_Conn, req)


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    def __init__(self, pinned_map, allowed_hosts=None, context=None):
        super().__init__(context=context)
        self._pinned_map = pinned_map
        self._allowed_hosts = allowed_hosts
        self._ssl_ctx = context or ssl.create_default_context()

    def https_open(self, req):
        pmap = self._pinned_map
        ahosts = self._allowed_hosts
        ctx = self._ssl_ctx

        class _Conn(http.client.HTTPSConnection):
            def connect(self):
                raw_sock = _connect_pinned(self.host, self.port, self.timeout, self.source_address, pmap, ahosts)
                try:
                    self.sock = ctx.wrap_socket(raw_sock, server_hostname=self.host)
                except Exception:
                    try:
                        raw_sock.close()
                    except Exception:
                        pass
                    raise

        return self.do_open(_Conn, req, context=ctx)


class _SafeRedirectHandler(urllib.request.HTTPRedirectHandler):
    def __init__(self, pinned_map=None, allowed_hosts=None):
        super().__init__()
        self.allowed_hosts = allowed_hosts
        self.pinned_map = pinned_map if pinned_map is not None else {}
        self.hops = []

    def http_error_302(self, req, fp, code, msg, headers):
        # Cap redirect body drain so hostile 3xx responses cannot OOM the server before redirect!
        if fp is not None:
            try:
                fp.read(65536)
            except Exception:
                pass
            try:
                fp.close()
            except Exception:
                pass
        return super().http_error_302(req, io.BytesIO(b""), code, msg, headers)

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if len(self.hops) >= 8:
            raise urllib.error.URLError("Too many redirects")
        full = urljoin(req.full_url, newurl)
        ok, err, addrs = _resolve_public_url(full, allowed_hosts=self.allowed_hosts)
        if not ok:
            raise urllib.error.URLError("Redirect blocked: " + str(err))
        pu = urlparse(full)
        if pu.hostname:
            self.pinned_map[(pu.hostname.lower(), pu.port or (443 if pu.scheme == "https" else 80))] = addrs
        self.hops.append(full)
        return super().redirect_request(req, fp, code, msg, headers, full)


def _http_request(url, method="GET", data=None, headers=None, timeout=15, allowed_hosts=None):
    ok, err, addrs = _resolve_public_url(url, allowed_hosts=allowed_hosts)
    if not ok:
        return 0, url, "", b"", err
    pu = urlparse(url)
    pinned_map = {}
    if pu.hostname:
        pinned_map[(pu.hostname.lower(), pu.port or (443 if pu.scheme == "https" else 80))] = addrs
    hdrs = {"User-Agent": USER_AGENT}
    if headers:
        hdrs.update(headers)
    req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    redir = _SafeRedirectHandler(pinned_map=pinned_map, allowed_hosts=allowed_hosts)
    opener = urllib.request.build_opener(
        urllib.request.ProxyHandler({}),
        _PinnedHTTPHandler(pinned_map, allowed_hosts=allowed_hosts),
        _PinnedHTTPSHandler(pinned_map, allowed_hosts=allowed_hosts),
        redir,
    )
    try:
        with opener.open(req, timeout=timeout) as r:
            body = r.read(MAX_BODY_BYTES + 1)
            if len(body) > MAX_BODY_BYTES:
                return r.status, r.geturl(), r.headers.get("Content-Type") or "", body[:MAX_BODY_BYTES], "Response exceeded 10MB cap"
            return r.status, r.geturl(), r.headers.get("Content-Type") or "", body, None
    except urllib.error.HTTPError as e:
        try:
            err_body = e.read(65536)
        except Exception:
            err_body = b""
        return e.code, getattr(e, "url", url), (e.headers.get("Content-Type") if e.headers else "") or "", err_body, "HTTP %d" % e.code
    except Exception as e:
        return 0, url, "", b"", str(e)


def _get_json(api_url, timeout=15, allowed_hosts=ALLOWED_ATS_API_HOSTS):
    code, _, _, body, err = _http_request(
        api_url,
        headers={"Accept": "application/json"},
        timeout=timeout,
        allowed_hosts=allowed_hosts,
    )
    if code == 200:
        try:
            return code, json.loads(body.decode("utf-8", "replace") or "{}")
        except Exception as e:
            return 0, {"error": "Invalid JSON: %s" % e}
    if code:
        return code, None
    return 0, {"error": err or "Request failed"}


def _post_json(api_url, payload, timeout=15, allowed_hosts=ALLOWED_ATS_API_HOSTS):
    raw = json.dumps(payload).encode("utf-8")
    code, _, _, body, err = _http_request(
        api_url,
        method="POST",
        data=raw,
        headers={"Accept": "application/json", "Content-Type": "application/json"},
        timeout=timeout,
        allowed_hosts=allowed_hosts,
    )
    if code == 200:
        try:
            return code, json.loads(body.decode("utf-8", "replace") or "{}")
        except Exception as e:
            return 0, {"error": "Invalid JSON: %s" % e}
    if code:
        return code, None
    return 0, {"error": err or "Request failed"}


def _slug_candidates(host, company=None):
    """Guess Greenhouse board token candidates from a custom careers domain or company name."""
    cands = []
    parts = [p for p in (host or "").lower().split(".") if p and p not in ("www", "careers", "jobs", "apply", "com", "io", "ai", "dev", "co", "org", "net")]
    for p in parts:
        cleaned = re.sub(r"[^a-z0-9]", "", p)
        if cleaned and cleaned not in cands:
            cands.append(cleaned)
    if company:
        base = company.split(" (")[0].strip().lower()
        for v in (re.sub(r"[^a-z0-9]", "", base), re.sub(r"[^a-z0-9]+", "-", base).strip("-")):
            if v and v not in cands:
                cands.append(v)
    return [c for c in cands if SAFE_SLUG.match(c)]


def detect_ats_name(url, html_text=""):
    """Classify the ATS platform from URL hostname/path or HTML signatures."""
    u = urlparse(str(url or "").strip())
    host = (u.hostname or "").lower()
    path = (u.path or "").lower()
    qs = parse_qs(u.query)
    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io") or qs.get("gh_jid"):
        return "Greenhouse"
    if host == "jobs.ashbyhq.com" or "ashbyhq.com" in host:
        return "Ashby"
    if host in ("jobs.lever.co", "jobs.eu.lever.co") or host.endswith(".lever.co"):
        return "Lever"
    if "myworkdayjobs.com" in host or "myworkdaysite.com" in host or "workday.com" in host:
        return "Workday"
    if "smartrecruiters.com" in host:
        return "SmartRecruiters"
    if "workable.com" in host:
        return "Workable"
    if "icims.com" in host:
        return "iCIMS"
    if "bamboohr.com" in host:
        return "BambooHR"
    if "rippling.com" in host:
        return "Rippling"
    if "applytojob.com" in host or "jazzhr.com" in host:
        return "JazzHR"
    if "breezy.hr" in host:
        return "Breezy"
    if "dover.com" in host:
        return "Dover"
    if "linkedin.com" in host:
        return "LinkedIn"
    if "lensa.com" in host:
        return "Lensa"
    if "builtin.com" in host or host.startswith("builtin"):
        return "Built In"
    if "dice.com" in host:
        return "Dice"
    if "careers.microsoft.com" in host or "jobs.careers.microsoft.com" in host:
        return "Microsoft Careers"
    if "google.com" in host and ("careers" in host or "/careers" in path):
        return "Google Careers"
    if "oraclecloud.com" in host:
        return "Oracle ORC"
    if "taleo.net" in host:
        return "Taleo"
    if "successfactors" in host:
        return "SuccessFactors"
    if html_text:
        low = html_text[:60000].lower()
        if "boards.greenhouse.io" in low or "job-boards.greenhouse.io" in low or "grnhse_iframe" in low:
            return "Greenhouse"
        if "jobs.ashbyhq.com" in low or "ashby-application-form" in low:
            return "Ashby"
        if "jobs.lever.co" in low:
            return "Lever"
        if "myworkdayjobs.com" in low or "data-automation-id=\"apply" in low:
            return "Workday"
        if "icims_content_iframe" in low:
            return "iCIMS"
        if "apply.workable.com" in low:
            return "Workable"
        if "smartrecruiters.com" in low:
            return "SmartRecruiters"
    return None


def parse_ats_url(url, company=None):
    """Identify supported public-API ATS and extract metadata, or None."""
    u = urlparse(str(url or "").strip())
    host = (u.hostname or "").lower()
    path = u.path.strip("/")
    qs = parse_qs(u.query)

    # Greenhouse hosted boards (US and EU)
    if host in ("boards.greenhouse.io", "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io"):
        extra = {"region": "eu"} if ".eu." in host else {}
        m = re.match(r"^([^/]+)/jobs/(\d+)", path)
        if m and SAFE_SLUG.match(m.group(1)):
            return dict({"ats": "Greenhouse", "slugs": [m.group(1)], "job_id": m.group(2)}, **extra)
        if qs.get("for") and qs.get("token"):
            slug, jid = qs["for"][0], qs["token"][0]
            if SAFE_SLUG.match(slug) and jid.isdigit():
                return dict({"ats": "Greenhouse", "slugs": [slug], "job_id": jid}, **extra)

    # Custom company career site embedding Greenhouse (?gh_jid=...)
    if qs.get("gh_jid") and qs["gh_jid"][0].isdigit():
        cands = _slug_candidates(host, company)
        if cands:
            return {"ats": "Greenhouse", "slugs": cands, "job_id": qs["gh_jid"][0], "guessed": True}

    # Ashby hosted boards: https://jobs.ashbyhq.com/<board>/<uuid>[/application]
    if host == "jobs.ashbyhq.com":
        segs = [s for s in path.split("/") if s]
        if len(segs) >= 2 and SAFE_SLUG.match(segs[0]) and SAFE_ID.match(segs[1]):
            return {"ats": "Ashby", "slugs": [segs[0]], "job_id": segs[1]}

    # Lever hosted boards (US and EU): https://jobs[.eu].lever.co/<board>/<uuid>[/apply]
    if host in ("jobs.lever.co", "jobs.eu.lever.co"):
        segs = [s for s in path.split("/") if s]
        if len(segs) >= 2 and SAFE_SLUG.match(segs[0]) and SAFE_ID.match(segs[1]):
            extra = {"region": "eu"} if ".eu." in host else {}
            return dict({"ats": "Lever", "slugs": [segs[0]], "job_id": segs[1]}, **extra)

    # Workable hosted boards: https://apply.workable.com/<slug>/j/<shortcode>/
    if host == "apply.workable.com":
        m = re.match(r"^([^/]+)/j/([A-Za-z0-9]+)", path)
        if m and SAFE_SLUG.match(m.group(1)):
            return {"ats": "Workable", "slugs": [m.group(1)], "job_id": m.group(2)}

    # SmartRecruiters: https://jobs.smartrecruiters.com/<company>/<posting_id>[-slug]
    if host in ("jobs.smartrecruiters.com", "careers.smartrecruiters.com"):
        segs = [s for s in path.split("/") if s]
        if len(segs) >= 2 and SAFE_SLUG.match(segs[0]):
            jid = segs[1].split("-", 1)[0]
            if SAFE_ID.match(jid):
                return {"ats": "SmartRecruiters", "slugs": [segs[0]], "job_id": jid}

    return None


def _normalize_gh_questions(raw_qs):
    """Turn Greenhouse's questions[] array into JCC's form question schema."""
    out = []
    for q in raw_qs or []:
        if not isinstance(q, dict):
            continue
        label = re.sub(r"\s+", " ", str(q.get("label") or "")).strip()
        required = bool(q.get("required"))
        fields = [f for f in (q.get("fields") or []) if isinstance(f, dict)]
        if not fields:
            if label:
                out.append({"label": label, "name": "", "type": "text", "required": required, "options": []})
            continue
        primary = fields[0]
        for f in fields:
            if f.get("type") == "input_file":
                primary = f
                break
        ftype = str(primary.get("type") or "text")
        opts = []
        for v in primary.get("values") or []:
            if isinstance(v, dict) and v.get("label") is not None:
                opts.append({"label": str(v["label"]).strip(), "value": str(v.get("value") if v.get("value") is not None else v["label"])})
        out.append({
            "label": label or str(primary.get("name") or ""),
            "name": str(primary.get("name") or ""),
            "type": ftype,
            "required": required,
            "options": opts,
            "all_fields": [{"name": f.get("name"), "type": f.get("type")} for f in fields],
        })
    return out


def fetch_greenhouse(slugs, job_id, timeout=15, region="us", guessed=False):
    saw_404 = False
    had_network_error = False
    last_err = ""
    api_hosts = ["boards-api.eu.greenhouse.io", "boards-api.greenhouse.io"] if region == "eu" else ["boards-api.greenhouse.io"]
    for slug in slugs:
        for api_host in api_hosts:
            api_url = "https://%s/v1/boards/%s/jobs/%s?questions=true" % (api_host, quote(slug, safe=""), quote(str(job_id), safe=""))
            code, data = _get_json(api_url, timeout=timeout)
            if code == 200 and isinstance(data, dict) and data.get("id"):
                loc = data.get("location")
                loc_name = loc.get("name") if isinstance(loc, dict) else (str(loc) if loc else "")
                jd = strip_html(data.get("content") or "")
                raw_qs = list(data.get("questions") or [])
                raw_qs.extend(data.get("location_questions") or [])
                questions = _normalize_gh_questions(raw_qs)
                return {
                    "supported": True,
                    "ats": "Greenhouse",
                    "board": slug,
                    "live": True,
                    "title": str(data.get("title") or "").strip(),
                    "location": str(loc_name or "").strip(),
                    "updated_at": str(data.get("updated_at") or "")[:10],
                    "apply_url": str(data.get("absolute_url") or "").strip(),
                    "jd": jd,
                    "questions": questions,
                    "api_url": api_url,
                }
            if code == 404:
                saw_404 = True
            else:
                had_network_error = True
                if isinstance(data, dict) and data.get("error"):
                    last_err = data["error"]
    # Never declare a guessed custom-domain Greenhouse board dead on 404: the real token may differ!
    if saw_404 and not guessed and not had_network_error:
        return {
            "supported": True,
            "ats": "Greenhouse",
            "live": False,
            "closed_reason": "Posting returned 404 on Greenhouse public job board API",
        }
    return {
        "supported": True,
        "ats": "Greenhouse",
        "live": None,
        "error": last_err or ("Could not confirm Greenhouse board token from embedded URL" if guessed else "Greenhouse API request failed"),
    }


def _normalize_ashby_form(app_form):
    """Normalize Ashby's ApiJobPosting.applicationForm.sections into JCC questions[]."""
    if not isinstance(app_form, dict):
        return []
    type_map = {
        "String": "input_text",
        "Email": "input_text",
        "Phone": "input_text",
        "Number": "input_text",
        "Date": "input_text",
        "Location": "input_text",
        "LongText": "textarea",
        "File": "input_file",
        "Boolean": "boolean",
        "ValueSelect": "multi_value_single_select",
        "MultiValueSelect": "multi_value_multi_select",
    }
    out = []
    for sec in app_form.get("sections") or []:
        if not isinstance(sec, dict):
            continue
        sec_title = str(sec.get("title") or "").strip()
        for entry in sec.get("fieldEntries") or []:
            if not isinstance(entry, dict):
                continue
            f = entry.get("field")
            if not isinstance(f, dict) or f.get("isDeactivated"):
                continue
            label = re.sub(r"\s+", " ", str(f.get("title") or f.get("humanReadablePath") or f.get("path") or "")).strip()
            path = str(f.get("path") or f.get("id") or "").strip()
            raw_type = str(f.get("type") or "String")
            ftype = type_map.get(raw_type, "input_text")
            opts = []
            for sv in f.get("selectableValues") or []:
                if isinstance(sv, dict) and sv.get("label") is not None:
                    opts.append({"label": str(sv["label"]).strip(), "value": str(sv.get("value") if sv.get("value") is not None else sv["label"])})
            if raw_type == "Boolean" and not opts:
                opts = [{"label": "Yes", "value": "true"}, {"label": "No", "value": "false"}]
            if label or path:
                out.append({
                    "label": label or path,
                    "name": path,
                    "type": ftype,
                    "required": bool(entry.get("isRequired")),
                    "options": opts,
                    "section": sec_title,
                    "ashby_type": raw_type,
                })
    return out


def fetch_ashby_form_graphql(slug, job_id, timeout=15):
    """Fetch live Ashby posting details + full applicationForm schema via Ashby's public non-user GraphQL."""
    gql_url = "https://jobs.ashbyhq.com/api/non-user-graphql?op=ApiJobPosting"
    payload = {
        "operationName": "ApiJobPosting",
        "variables": {
            "organizationHostedJobsPageName": slug,
            "jobPostingId": str(job_id),
        },
        "query": (
            "query ApiJobPosting($organizationHostedJobsPageName: String!, $jobPostingId: String!) { "
            "jobPosting(organizationHostedJobsPageName: $organizationHostedJobsPageName, jobPostingId: $jobPostingId) { "
            "id title locationName workplaceType employmentType descriptionHtml "
            "compensationTierSummary applicationForm { sections { title fieldEntries { isRequired field } } } "
            "} }"
        ),
    }
    code, data = _post_json(gql_url, payload, timeout=timeout)
    if code != 200 or not isinstance(data, dict):
        return None
    jp = (data.get("data") or {}).get("jobPosting")
    if not isinstance(jp, dict):
        return None
    return {
        "title": str(jp.get("title") or "").strip(),
        "location": str(jp.get("locationName") or "").strip(),
        "remote": str(jp.get("workplaceType") or "").strip(),
        "employment_type": str(jp.get("employmentType") or "").strip(),
        "comp": str(jp.get("compensationTierSummary") or "").strip(),
        "jd": str(jp.get("descriptionPlain") or "").strip() or strip_html(jp.get("descriptionHtml") or ""),
        "questions": _normalize_ashby_form(jp.get("applicationForm")),
    }


def fetch_ashby(slug, job_id, timeout=15):
    api_url = "https://api.ashbyhq.com/posting-api/job-board/%s?includeCompensation=true" % quote(slug, safe="")
    gql = fetch_ashby_form_graphql(slug, job_id, timeout=timeout)
    code, data = _get_json(api_url, timeout=timeout)
    match = None
    if code == 200 and isinstance(data, dict):
        for j in data.get("jobs") or []:
            if isinstance(j, dict) and (str(j.get("id") or "") == str(job_id) or str(job_id) in str(j.get("jobUrl") or "")):
                match = j
                break
    # Direct-link unlisted Ashby postings exist in GraphQL even if hidden from the public job-board list.
    if not match and not gql:
        if code == 404:
            return {"supported": True, "ats": "Ashby", "board": slug, "live": False, "closed_reason": "Job board returned 404 on Ashby public API"}
        if code == 200 and isinstance(data, dict):
            jobs = data.get("jobs") or []
            return {
                "supported": True,
                "ats": "Ashby",
                "board": slug,
                "live": False,
                "closed_reason": "Posting is no longer listed on Ashby job board or GraphQL (%d active roles checked)" % len(jobs),
            }
        err = data.get("error") if isinstance(data, dict) else ("HTTP %s" % code)
        return {"supported": True, "ats": "Ashby", "board": slug, "live": None, "error": str(err)}

    comp = ""
    if match and isinstance(match.get("compensation"), dict):
        cobj = match["compensation"]
        comp = str(cobj.get("compensationTierSummary") or cobj.get("scrapeableCompensationSalarySummary") or "").strip()
    if not comp and gql:
        comp = gql.get("comp") or ""
    remote = ("Remote" if (match and match.get("isRemote")) else str((match or {}).get("workplaceType") or (gql or {}).get("remote") or "")).strip()
    jd = (
        str((match or {}).get("descriptionPlain") or "").strip()
        or strip_html((match or {}).get("descriptionHtml") or "")
        or (gql or {}).get("jd")
        or ""
    )
    apply_url = str((match or {}).get("applyUrl") or "").strip() or ("https://jobs.ashbyhq.com/%s/%s/application" % (slug, job_id))
    return {
        "supported": True,
        "ats": "Ashby",
        "board": slug,
        "live": True,
        "title": str((match or {}).get("title") or (gql or {}).get("title") or "").strip(),
        "location": str((match or {}).get("location") or (gql or {}).get("location") or "").strip(),
        "remote": remote,
        "employment_type": str((match or {}).get("employmentType") or (gql or {}).get("employment_type") or "").strip(),
        "comp": comp,
        "posted": str((match or {}).get("publishedAt") or "")[:10],
        "apply_url": apply_url,
        "jd": jd,
        "questions": (gql or {}).get("questions") or [],
        "api_url": api_url,
    }


class _HtmlFormInspector(HTMLParser):
    """Lightweight stdlib HTML form & iframe extractor for Lever /apply and universal pre-connect probes."""
    def __init__(self):
        super().__init__()
        self.labels_by_for = {}
        self.fields = []
        self.iframes = []
        self.forms_count = 0
        self._cur_label_for = None
        self._cur_label_buf = []
        self._in_label = False
        self._cur_select = None
        self._cur_opt = None
        self._cur_opt_buf = []
        self._cur_heading_buf = []
        self._in_heading = False
        self._last_text = ""

    def handle_starttag(self, tag, attrs):
        t = tag.lower()
        ad = {k.lower(): (v or "") for k, v in attrs}
        if t == "form":
            self.forms_count += 1
        elif t == "iframe":
            src = ad.get("src") or ""
            if src:
                self.iframes.append({"src": src, "id": ad.get("id") or "", "title": ad.get("title") or ""})
        elif t == "label":
            self._in_label = True
            self._cur_label_for = ad.get("for") or None
            self._cur_label_buf = []
        elif t in ("h3", "h4", "legend"):
            self._in_heading = True
            self._cur_heading_buf = []
        elif t == "input":
            itype = (ad.get("type") or "text").lower()
            if itype in ("hidden", "submit", "button", "reset", "image", "password", "search"):
                return
            ftype = "input_file" if itype == "file" else ("boolean" if itype in ("checkbox", "radio") else "input_text")
            name = ad.get("name") or ad.get("id") or ""
            label = ad.get("aria-label") or ad.get("placeholder") or ""
            if not label and self._in_label:
                label = " ".join(self._cur_label_buf).strip()
            self.fields.append({
                "id": ad.get("id") or "",
                "name": name,
                "label": re.sub(r"\s+", " ", label).strip(),
                "type": ftype,
                "input_type": itype,
                "required": ("required" in ad) or ad.get("aria-required") == "true",
                "options": [],
            })
        elif t == "textarea":
            name = ad.get("name") or ad.get("id") or ""
            label = ad.get("aria-label") or ad.get("placeholder") or ""
            self.fields.append({
                "id": ad.get("id") or "",
                "name": name,
                "label": re.sub(r"\s+", " ", label).strip(),
                "type": "textarea",
                "required": ("required" in ad) or ad.get("aria-required") == "true",
                "options": [],
            })
        elif t == "select":
            name = ad.get("name") or ad.get("id") or ""
            label = ad.get("aria-label") or ""
            self._cur_select = {
                "id": ad.get("id") or "",
                "name": name,
                "label": re.sub(r"\s+", " ", label).strip(),
                "type": "multi_value_single_select",
                "required": ("required" in ad) or ad.get("aria-required") == "true",
                "options": [],
            }
            self.fields.append(self._cur_select)
        elif t == "option" and self._cur_select is not None:
            self._cur_opt = {"value": ad.get("value") or "", "label": ""}
            self._cur_opt_buf = []

    def handle_endtag(self, tag):
        t = tag.lower()
        if t == "label" and self._in_label:
            txt = re.sub(r"\s+", " ", " ".join(self._cur_label_buf)).strip()
            if self._cur_label_for and txt:
                self.labels_by_for[self._cur_label_for] = txt
            elif txt and self.fields and not self.fields[-1].get("label"):
                self.fields[-1]["label"] = txt
            self._in_label = False
            self._cur_label_for = None
            self._cur_label_buf = []
        elif t in ("h3", "h4", "legend") and self._in_heading:
            self._last_text = re.sub(r"\s+", " ", " ".join(self._cur_heading_buf)).strip()
            self._in_heading = False
            self._cur_heading_buf = []
        elif t == "option" and self._cur_opt is not None and self._cur_select is not None:
            lab = re.sub(r"\s+", " ", " ".join(self._cur_opt_buf)).strip()
            if lab and lab.lower() not in ("select...", "select", "-- select --", "choose..."):
                self._cur_opt["label"] = lab
                if not self._cur_opt["value"]:
                    self._cur_opt["value"] = lab
                self._cur_select["options"].append(self._cur_opt)
            self._cur_opt = None
            self._cur_opt_buf = []
        elif t == "select":
            self._cur_select = None

    def handle_data(self, data):
        s = (data or "").strip()
        if not s:
            return
        if self._in_label:
            self._cur_label_buf.append(s)
        if self._in_heading:
            self._cur_heading_buf.append(s)
        if self._cur_opt is not None:
            self._cur_opt_buf.append(s)

    def finalized_questions(self):
        out, seen = [], set()
        for f in self.fields:
            fid = f.get("id") or ""
            label = f.get("label") or self.labels_by_for.get(fid) or f.get("name") or ""
            label = re.sub(r"\s*\*+\s*$", "", label).strip()
            name = f.get("name") or fid
            key = (label.lower(), name.lower(), f.get("type"))
            if not label or key in seen:
                continue
            seen.add(key)
            out.append({
                "label": label,
                "name": name,
                "type": f.get("type") or "input_text",
                "required": bool(f.get("required")),
                "options": f.get("options") or [],
            })
        return out


def _parse_html_form_questions(html_text):
    insp = _HtmlFormInspector()
    try:
        insp.feed(html_text or "")
    except Exception:
        pass
    return insp.finalized_questions(), insp.iframes, insp.forms_count


def fetch_lever(slug, job_id, timeout=15, region="us"):
    api_host = "api.eu.lever.co" if region == "eu" else "api.lever.co"
    web_host = "jobs.eu.lever.co" if region == "eu" else "jobs.lever.co"
    api_url = "https://%s/v0/postings/%s/%s" % (api_host, quote(slug, safe=""), quote(str(job_id), safe=""))
    code, data = _get_json(api_url, timeout=timeout)
    if code == 404:
        return {"supported": True, "ats": "Lever", "board": slug, "live": False, "closed_reason": "Posting returned 404 on Lever public API"}
    if code != 200 or not isinstance(data, dict):
        err = data.get("error") if isinstance(data, dict) else ("HTTP %s" % code)
        return {"supported": True, "ats": "Lever", "board": slug, "live": None, "error": str(err)}
    cats = data.get("categories") or {}
    parts = [str(data.get("descriptionPlain") or "").strip()]
    for lst in data.get("lists") or []:
        if isinstance(lst, dict):
            if lst.get("text"):
                parts.append("\n" + str(lst["text"]).strip())
            if lst.get("content"):
                parts.append(strip_html(lst["content"]))
    if data.get("additionalPlain"):
        parts.append("\n" + str(data["additionalPlain"]).strip())
    jd = "\n\n".join(p for p in parts if p).strip()
    apply_url = str(data.get("applyUrl") or "").strip() or ("https://%s/%s/%s/apply" % (web_host, slug, job_id))
    questions = []
    if apply_url.startswith("https://%s/" % web_host):
        qcode, _, _, qbody, _ = _http_request(apply_url, timeout=timeout, allowed_hosts=ALLOWED_ATS_API_HOSTS)
        if qcode == 200 and qbody:
            questions, _, _ = _parse_html_form_questions(qbody.decode("utf-8", "replace"))
    return {
        "supported": True,
        "ats": "Lever",
        "board": slug,
        "live": True,
        "title": str(data.get("text") or "").strip(),
        "location": str(cats.get("location") or "").strip(),
        "remote": str(data.get("workplaceType") or "").strip(),
        "employment_type": str(cats.get("commitment") or "").strip(),
        "apply_url": apply_url,
        "jd": jd,
        "questions": questions,
        "api_url": api_url,
    }


def fetch_workable(slug, shortcode, timeout=15):
    base = "https://apply.workable.com/api/v2/accounts/%s/jobs/%s" % (quote(slug, safe=""), quote(str(shortcode), safe=""))
    code, data = _get_json(base, timeout=timeout)
    if code == 404:
        return {"supported": True, "ats": "Workable", "board": slug, "live": False, "closed_reason": "Posting returned 404 on Workable public API"}
    if code != 200 or not isinstance(data, dict):
        return {"supported": True, "ats": "Workable", "board": slug, "live": None, "error": "Workable API HTTP %s" % code}
    parts = [strip_html(data.get("description") or ""), strip_html(data.get("requirements") or ""), strip_html(data.get("benefits") or "")]
    jd = "\n\n".join(p for p in parts if p).strip()
    questions = []
    fcode, fdata = _get_json(base + "/form", timeout=timeout)
    if fcode == 200 and isinstance(fdata, dict):
        for ff in fdata.get("form_fields") or []:
            if isinstance(ff, dict):
                key = str(ff.get("key") or "")
                ftype = "input_file" if key in ("resume", "cover_letter") or ff.get("type") == "file" else "input_text"
                questions.append({"label": str(ff.get("label") or key), "name": key, "type": ftype, "required": bool(ff.get("required")), "options": []})
        for qq in fdata.get("questions") or []:
            if isinstance(qq, dict):
                opts = [{"label": str(c.get("body") or ""), "value": str(c.get("id") or c.get("body") or "")} for c in (qq.get("choices") or []) if isinstance(c, dict)]
                qtype = str(qq.get("type") or "free_text")
                ftype = "input_file" if qtype == "file" else ("boolean" if qtype == "boolean" else ("multi_value_single_select" if opts else ("textarea" if qtype == "free_text" else "input_text")))
                questions.append({"label": str(qq.get("body") or ""), "name": str(qq.get("id") or ""), "type": ftype, "required": bool(qq.get("required")), "options": opts})
    loc = data.get("location") if isinstance(data.get("location"), dict) else {}
    loc_str = ", ".join(p for p in (loc.get("city"), loc.get("region"), loc.get("country")) if p)
    return {
        "supported": True,
        "ats": "Workable",
        "board": slug,
        "live": True,
        "title": str(data.get("title") or "").strip(),
        "location": loc_str,
        "remote": "Remote" if data.get("remote") else "",
        "employment_type": str(data.get("type") or "").strip(),
        "apply_url": "https://apply.workable.com/%s/j/%s/apply/" % (slug, shortcode),
        "jd": jd,
        "questions": questions,
        "api_url": base,
    }


def fetch_smartrecruiters(slug, job_id, timeout=15):
    api_url = "https://api.smartrecruiters.com/v1/companies/%s/postings/%s" % (quote(slug, safe=""), quote(str(job_id), safe=""))
    code, data = _get_json(api_url, timeout=timeout)
    if code == 404:
        return {"supported": True, "ats": "SmartRecruiters", "board": slug, "live": False, "closed_reason": "Posting returned 404 on SmartRecruiters public API"}
    if code != 200 or not isinstance(data, dict):
        return {"supported": True, "ats": "SmartRecruiters", "board": slug, "live": None, "error": "SmartRecruiters API HTTP %s" % code}
    sections = ((data.get("jobAd") or {}).get("sections") or {})
    parts = [strip_html((sections.get(k) or {}).get("text") or "") for k in ("companyDescription", "jobDescription", "qualifications", "additionalInformation")]
    jd = "\n\n".join(p for p in parts if p).strip()
    loc = data.get("location") if isinstance(data.get("location"), dict) else {}
    loc_str = str(loc.get("fullLocation") or ", ".join(p for p in (loc.get("city"), loc.get("region"), loc.get("country")) if p))
    return {
        "supported": True,
        "ats": "SmartRecruiters",
        "board": slug,
        "live": True,
        "title": str(data.get("name") or "").strip(),
        "location": loc_str,
        "remote": "Remote" if loc.get("remote") else "",
        "employment_type": str((data.get("typeOfEmployment") or {}).get("label") or "").strip(),
        "apply_url": str(data.get("applyUrl") or ("https://jobs.smartrecruiters.com/%s/%s" % (slug, job_id))).strip(),
        "jd": jd,
        "questions": [],
        "api_url": api_url,
    }


def fetch_posting(url, company=None, timeout=15):
    """Fetch live posting data from official public ATS APIs (Greenhouse, Ashby, Lever, Workable, SmartRecruiters)."""
    info = parse_ats_url(url, company=company)
    if not info:
        return {
            "supported": False,
            "ats": detect_ats_name(url),
            "live": None,
            "reason": "URL does not match a direct Greenhouse, Ashby, Lever, Workable, or SmartRecruiters API pattern; use pre-connect form probe or browser autofill.",
        }
    if info["ats"] == "Greenhouse":
        return fetch_greenhouse(info["slugs"], info["job_id"], timeout=timeout, region=info.get("region", "us"), guessed=bool(info.get("guessed")))
    if info["ats"] == "Ashby":
        return fetch_ashby(info["slugs"][0], info["job_id"], timeout=timeout)
    if info["ats"] == "Lever":
        return fetch_lever(info["slugs"][0], info["job_id"], timeout=timeout, region=info.get("region", "us"))
    if info["ats"] == "Workable":
        return fetch_workable(info["slugs"][0], info["job_id"], timeout=timeout)
    if info["ats"] == "SmartRecruiters":
        return fetch_smartrecruiters(info["slugs"][0], info["job_id"], timeout=timeout)
    return {"supported": False, "ats": None, "live": None, "reason": "Unsupported ATS"}


CLOSED_TEXT_RE = re.compile(
    r"no longer accepting applications|this (job|position|role) (is|has) (no longer|expired|closed|been filled)|"
    r"position has been filled|sorry,?\s+we couldn't find that (job|page)|job posting has expired",
    re.I,
)
LOGIN_WALL_RE = re.compile(
    r"sign in to (apply|continue)|log in to apply|create an? account to apply|myworkdayjobs\.com/.*/login|"
    r"sign in with your .* account|already have an account\?.*sign in",
    re.I,
)
ACTIVE_BOT_GATE_RE = re.compile(
    r"attention required!\s*\|\s*cloudflare|just a moment\.\.\.|verify you are human|"
    r"additional verification required|enable javascript and cookies to continue|px-captcha|perimeterx",
    re.I,
)
FOREIGN_REGION_RE = re.compile(
    r"\b(emea|europe|uk|united\s+kingdom|london|paris|france|germany|munich|berlin|dublin|ireland|"
    r"netherlands|amsterdam|spain|madrid|italy|sweden|poland|apac|singapore|tokyo|japan|korea|"
    r"australia|sydney|melbourne|india|bengaluru|bangalore|hyderabad|brazil|latam|mexico|canada|"
    r"toronto|vancouver|montreal|israel|tel\s+aviv|anz|dach|nordics)\b",
    re.I,
)
TITLE_STOPWORDS = frozenset((
    "the", "and", "for", "of", "at", "in", "a", "an", "to", "with", "on", "us", "usa", "remote", "hybrid",
))


def _company_board_slugs(company):
    """Derive clean candidate slugs for public Greenhouse/Ashby/Lever boards from a company name."""
    raw = str(company or "").strip()
    if not raw:
        return []
    # Strip trailing parentheticals like "IPEX (Aliaxis)"
    base = re.sub(r"\([^)]*\)", " ", raw).strip()
    cands = []
    def add(s):
        s = re.sub(r"[^a-z0-9\-]+", "", s.lower()).strip("-")
        if s and len(s) >= 2 and SAFE_SLUG.match(s) and s not in cands:
            cands.append(s)

    joined = re.sub(r"[^a-z0-9]+", "", base.lower())
    hyphen = re.sub(r"[^a-z0-9]+", "-", base.lower()).strip("-")
    add(joined)
    if hyphen != joined:
        add(hyphen)
    stripped = re.sub(r"\b(inc|llc|ltd|corp|corporation|co|company|technologies|technology|systems|software|labs|data|ai|cloud|hq|group|networks|security)\b", " ", base, flags=re.I)
    s_joined = re.sub(r"[^a-z0-9]+", "", stripped.lower())
    if s_joined and len(s_joined) >= 3:
        add(s_joined)
    words = [w.lower() for w in re.findall(r"[A-Za-z0-9]+", base)]
    if len(words) >= 2 and len(words[0]) >= 4:
        add(words[0])
    return cands[:4]


def _title_tokens(s):
    return {w for w in re.findall(r"[a-z0-9]+", str(s or "").lower()) if len(w) > 1 and w not in TITLE_STOPWORDS}


def _score_board_match(target_role, target_location, cand_title, cand_location):
    """Return similarity score in [0, 1], or 0.0 if region/role mismatch."""
    t_toks = _title_tokens(target_role)
    c_toks = _title_tokens(cand_title)
    if not t_toks or not c_toks:
        return 0.0
    # Strict region guard: never match an EMEA/APAC/foreign posting to a US/unspecified target role.
    target_ctx = "%s %s" % (target_role or "", target_location or "")
    cand_ctx = "%s %s" % (cand_title or "", cand_location or "")
    cand_regs = {m.group(1).lower() for m in FOREIGN_REGION_RE.finditer(cand_ctx)}
    if cand_regs:
        target_regs = {m.group(1).lower() for m in FOREIGN_REGION_RE.finditer(target_ctx)}
        if not (cand_regs & target_regs):
            return 0.0
    inter = len(t_toks & c_toks)
    if inter == 0:
        return 0.0
    prec = inter / float(len(c_toks))
    rec = inter / float(len(t_toks))
    f1 = (2.0 * prec * rec) / (prec + rec)
    tn = " ".join(sorted(t_toks))
    cn = " ".join(sorted(c_toks))
    if tn == cn or str(target_role or "").strip().lower() == str(cand_title or "").strip().lower():
        return 1.0
    return f1


def discover_company_ats_job(company, role, location="", timeout=8):
    """For LinkedIn/Built In/Lensa/Dice aggregator links, query official public Greenhouse/Ashby/Lever boards
    to discover the employer's direct official ATS posting URL and exact form schema.
    """
    if not company or not role:
        return None
    slugs = _company_board_slugs(company)
    if not slugs:
        return None
    best = None
    for slug in slugs:
        # 1. Greenhouse public board list
        code, data = _get_json("https://boards-api.greenhouse.io/v1/boards/%s/jobs" % quote(slug, safe=""), timeout=timeout)
        if code == 200 and isinstance(data, dict) and data.get("jobs"):
            for it in data["jobs"]:
                if not isinstance(it, dict):
                    continue
                loc = (it.get("location") or {}).get("name") if isinstance(it.get("location"), dict) else ""
                sc = _score_board_match(role, location, it.get("title"), loc)
                if sc >= 0.62 and (not best or sc > best["score"]):
                    u = str(it.get("absolute_url") or "").strip()
                    if u:
                        best = {"score": sc, "ats": "Greenhouse", "slug": slug, "url": u, "title": it.get("title")}
            if best and best["score"] >= 0.8:
                return best

        # 2. Ashby public board list
        code, data = _get_json("https://api.ashbyhq.com/posting-api/job-board/%s" % quote(slug, safe=""), timeout=timeout)
        if code == 200 and isinstance(data, dict) and data.get("jobs"):
            for it in data["jobs"]:
                if not isinstance(it, dict):
                    continue
                loc = str(it.get("location") or "")
                sc = _score_board_match(role, location, it.get("title"), loc)
                if sc >= 0.62 and (not best or sc > best["score"]):
                    u = str(it.get("applyUrl") or it.get("jobUrl") or "").strip()
                    if u:
                        best = {"score": sc, "ats": "Ashby", "slug": slug, "url": u, "title": it.get("title")}
            if best and best["score"] >= 0.8:
                return best

        # 3. Lever public board list
        code, data = _get_json("https://api.lever.co/v0/postings/%s?mode=json" % quote(slug, safe=""), timeout=timeout)
        if code == 200 and isinstance(data, list) and data:
            for it in data:
                if not isinstance(it, dict):
                    continue
                loc = str((it.get("categories") or {}).get("location") or "")
                sc = _score_board_match(role, location, it.get("text"), loc)
                if sc >= 0.62 and (not best or sc > best["score"]):
                    u = str(it.get("applyUrl") or it.get("hostedUrl") or "").strip()
                    if u:
                        best = {"score": sc, "ats": "Lever", "slug": slug, "url": u, "title": it.get("text")}
            if best and best["score"] >= 0.8:
                return best
    return best


def fetch_linkedin_guest(url, timeout=12):
    """Fetch public unauthenticated LinkedIn guest job-view snippet for JD, live/closed status, and Easy Apply hint."""
    m = re.search(r"/jobs/view/(?:[^/]*-)?(\d+)", str(url or ""))
    if not m:
        return None
    jid = m.group(1)
    guest_url = "https://www.linkedin.com/jobs-guest/jobs/api/jobPosting/%s" % jid
    code, _final, _ct, body, err = _http_request(
        guest_url,
        headers={
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36",
            "Accept": "text/html,application/xhtml+xml,*/*;q=0.8",
        },
        timeout=timeout,
        allowed_hosts=frozenset(("www.linkedin.com", "linkedin.com")),
    )
    if code != 200 or not body:
        return {"ok": False, "http_status": code, "error": err or ("HTTP %d" % code), "live": None}
    html_text = body.decode("utf-8", "replace")
    closed = bool(re.search(r"no longer accepting applications", html_text, re.I))
    easy_apply = bool(re.search(r"apply-button--easy|easy\s+apply", html_text, re.I)) and not bool(
        re.search(r"apply-link-offsite|offsite-apply-icon", html_text, re.I)
    )
    jd = ""
    dm = re.search(r'class="show-more-less-html__markup[^"]*"[^>]*>([\s\S]*?)</div>', html_text, re.I)
    if dm:
        jd = strip_html(dm.group(1))
    return {
        "ok": True,
        "http_status": 200,
        "live": (not closed),
        "closed_reason": "LinkedIn guest page says no longer accepting applications" if closed else None,
        "easy_apply": easy_apply,
        "jd": jd,
    }


def _find_headless_chromium():
    for name in ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable", "brave-browser", "brave"):
        p = shutil.which(name)
        if p:
            return p
    return None


def probe_dom_with_chromium(url, timeout=16):
    """Render a public JS-heavy job page in headless Chromium (--disable-gpu, CPU-only).

    Disabled by default for SSRF defense-in-depth: headless Chromium resolves DNS and follows
    JS/HTTP redirects independently of `_PinnedHTTPHandler`. Set `NJC_ENABLE_HEADLESS_PROBE=1`
    only in an isolated network namespace if you explicitly want headless Chromium rendering.
    """
    if os.environ.get("NJC_ENABLE_HEADLESS_PROBE") != "1" or os.environ.get("NJC_NO_HEADLESS_PROBE") == "1":
        return None
    ok, _err = _validate_public_url(url)
    if not ok:
        return None
    chrome = _find_headless_chromium()
    if not chrome:
        return None
    try:
        with tempfile.TemporaryDirectory(prefix="njc-probe-") as tmpdir:
            cmd = [
                chrome,
                "--headless=new",
                "--disable-gpu",
                "--no-sandbox",
                "--disable-dev-shm-usage",
                "--disable-extensions",
                "--user-data-dir=" + tmpdir,
                "--virtual-time-budget=4500",
                "--dump-dom",
                url,
            ]
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            if proc.returncode == 0 and proc.stdout and len(proc.stdout) > 200:
                return proc.stdout[:2 * 1024 * 1024]
    except Exception:
        return None
    return None


def probe_application_form(url, company=None, role=None, location="", timeout=15):
    """Deep pre-connect form probe for ANY public job URL.

    1. Runs direct public ATS API fetch when URL matches Greenhouse/Ashby/Lever/Workable/SmartRecruiters.
    2. For LinkedIn/Built In/Lensa/Dice aggregator URLs, checks official public Greenhouse/Ashby/Lever
       boards for an exact title+region match to upgrade straight to the employer's live ATS form!
    3. For LinkedIn links without a discovered public board, checks LinkedIn's public guest snippet for
       JD, live/closed status, and Easy Apply vs Offsite classification.
    4. Otherwise safely fetches the public URL (blocking SSRF), follows redirects & embedded ATS iframes,
       optionally renders JS-only career pages with local headless Chromium (--disable-gpu), extracts form
       fields, detects login walls/bot gates/closed postings, and classifies `fill_mode`.
    """
    raw_url = str(url or "").strip()
    if not raw_url:
        return {"ok": False, "error": "No URL to probe", "fill_mode": "hand_fill", "hand_fill_reasons": ["No application URL stored on this role."]}

    # Step 1: Fast path via official ATS API
    direct = fetch_posting(raw_url, company=company, timeout=timeout)
    if direct.get("supported"):
        qs = direct.get("questions") or []
        reasons = []
        if direct.get("live") is False:
            reasons.append(direct.get("closed_reason") or "Posting appears closed")
        elif direct.get("error"):
            reasons.append(direct["error"])
        return {
            "ok": direct.get("live") is not False and not direct.get("error"),
            "method": "ats_api",
            "ats": direct.get("ats"),
            "live": direct.get("live"),
            "closed_reason": direct.get("closed_reason"),
            "final_url": direct.get("apply_url") or raw_url,
            "jd": direct.get("jd") or "",
            "questions": qs,
            "questions_count": len(qs),
            "has_resume_upload": any(q.get("type") == "input_file" and "cover" not in (q.get("label") or "").lower() for q in qs),
            "has_cover_upload": any("cover" in (q.get("label") or "").lower() for q in qs),
            "needs_login": False,
            "has_bot_gate": False,
            "multi_step": False,
            "can_autofill": direct.get("live") is True and direct.get("ats") in AUTOFILL_FRIENDLY_ATS,
            "fill_mode": "hand_fill" if reasons else "auto_ready",
            "hand_fill_reasons": reasons,
            "crawl": direct,
        }

    initial_ats = detect_ats_name(raw_url)

    # Step 1B: Aggregator unwrap via official public Greenhouse / Ashby / Lever boards!
    if initial_ats in ("LinkedIn", "Built In", "Lensa", "Dice") and company and role:
        disc = discover_company_ats_job(company, role, location=location, timeout=min(timeout, 8))
        if disc and disc.get("url"):
            nested = fetch_posting(disc["url"], company=company, timeout=timeout)
            if nested.get("supported") and nested.get("live") is True:
                nqs = nested.get("questions") or []
                return {
                    "ok": True,
                    "method": "board_discovery_ats_api",
                    "ats": nested.get("ats"),
                    "live": True,
                    "final_url": nested.get("apply_url") or disc["url"],
                    "discovered_apply_url": nested.get("apply_url") or disc["url"],
                    "discovered_title": disc.get("title"),
                    "jd": nested.get("jd") or "",
                    "questions": nqs,
                    "questions_count": len(nqs),
                    "has_resume_upload": any(q.get("type") == "input_file" and "cover" not in (q.get("label") or "").lower() for q in nqs),
                    "has_cover_upload": any("cover" in (q.get("label") or "").lower() for q in nqs),
                    "needs_login": False,
                    "has_bot_gate": False,
                    "multi_step": False,
                    "can_autofill": True,
                    "fill_mode": "auto_ready",
                    "hand_fill_reasons": [],
                    "crawl": nested,
                }

    # Step 1C: LinkedIn public guest jobPosting endpoint (pulls JD + live/closed + Easy Apply hint!)
    if initial_ats == "LinkedIn":
        li = fetch_linkedin_guest(raw_url, timeout=min(timeout, 12))
        if li and li.get("ok"):
            is_closed = li.get("live") is False
            easy = bool(li.get("easy_apply"))
            reasons = []
            if is_closed:
                reasons.append(li.get("closed_reason") or "LinkedIn posting is closed.")
            elif easy:
                reasons.append("LinkedIn Easy Apply: open in your signed-in browser and click Autofill in the JCC Extension.")
            else:
                reasons.append("LinkedIn offsite apply (no public Greenhouse/Ashby/Lever match found): open in your signed-in browser to reach the company portal.")
            return {
                "ok": not is_closed,
                "method": "linkedin_guest",
                "ats": "LinkedIn Easy Apply" if easy else "LinkedIn",
                "live": li.get("live"),
                "closed_reason": li.get("closed_reason"),
                "final_url": raw_url,
                "jd": li.get("jd") or "",
                "questions": [],
                "questions_count": 0,
                "has_resume_upload": False,
                "has_cover_upload": False,
                "needs_login": True,
                "has_bot_gate": False,
                "multi_step": True,
                "can_autofill": not is_closed,
                "fill_mode": "hand_fill" if is_closed else "needs_browser_probe",
                "hand_fill_reasons": reasons,
            }
        # Never fall through to scrape LinkedIn's unauthenticated sign-in modal / search bar on 429 or guest failure
        return {
            "ok": True,
            "method": "linkedin_needs_browser",
            "ats": "LinkedIn",
            "live": None,
            "final_url": raw_url,
            "questions": [],
            "questions_count": 0,
            "needs_login": True,
            "has_bot_gate": bool(li and li.get("http_status") == 429),
            "multi_step": True,
            "can_autofill": True,
            "fill_mode": "needs_browser_probe",
            "hand_fill_reasons": ["LinkedIn requires your signed-in browser session (use the JCC Extension on the LinkedIn tab)."],
        }

    # Step 2: Safe public HTTP pre-connect + redirect & DOM inspection
    code, final_url, ctype, body, err = _http_request(
        raw_url,
        headers={"Accept": "text/html,application/xhtml+xml,application/json;q=0.9,*/*;q=0.8"},
        timeout=timeout,
        allowed_hosts=None,
    )
    if err and code == 0:
        return {
            "ok": False,
            "method": "http_probe",
            "ats": initial_ats,
            "live": None,
            "final_url": raw_url,
            "error": err,
            "questions": [],
            "questions_count": 0,
            "can_autofill": False,
            "fill_mode": "hand_fill",
            "hand_fill_reasons": ["Pre-connect failed: %s" % err],
        }

    html_text = body.decode("utf-8", "replace") if body else ""
    ats = detect_ats_name(final_url, html_text) or initial_ats
    questions, iframes, forms_count = _parse_html_form_questions(html_text)
    used_headless = False

    # Step 2B: Headless Chromium DOM pre-crawler for JS-rendered direct career pages with 0 static form inputs
    if code == 200 and not questions and ats not in ("LinkedIn", "Lensa", "Built In", "Dice") and not ACTIVE_BOT_GATE_RE.search(html_text[:25000]):
        dom = probe_dom_with_chromium(final_url, timeout=min(timeout, 16))
        if dom:
            used_headless = True
            html_text = dom
            ats = detect_ats_name(final_url, html_text) or ats
            questions, iframes, forms_count = _parse_html_form_questions(html_text)

    # Did redirect or embedded iframe land on a direct-API ATS (Greenhouse/Ashby/Lever/Workable/SmartRecruiters)?
    embed_urls = [final_url] + [urljoin(final_url, fr["src"]) for fr in iframes if fr.get("src")]
    for m in re.finditer(r"https?://(?:boards|job-boards(?:\.eu)?)\.greenhouse\.io/[A-Za-z0-9._\-]+/jobs/\d+", html_text):
        embed_urls.append(m.group(0))
    for m in re.finditer(r"https?://jobs\.ashbyhq\.com/[A-Za-z0-9._\-]+/[A-Za-z0-9\-]+", html_text):
        embed_urls.append(m.group(0))
    for m in re.finditer(r"https?://jobs(?:\.eu)?\.lever\.co/[A-Za-z0-9._\-]+/[A-Za-z0-9\-]+", html_text):
        embed_urls.append(m.group(0))

    seen_embeds = set()
    uniq_embeds = []
    for cand in embed_urls:
        if cand and cand != raw_url and cand not in seen_embeds:
            seen_embeds.add(cand)
            uniq_embeds.append(cand)
            if len(uniq_embeds) >= 5:
                break

    for cand in uniq_embeds:
        if parse_ats_url(cand, company=company):
            nested = fetch_posting(cand, company=company, timeout=timeout)
            if nested.get("supported") and nested.get("live") is True:
                nqs = nested.get("questions") or []
                return {
                    "ok": True,
                    "method": "headless_to_ats_api" if used_headless else "redirect_to_ats_api",
                    "ats": nested.get("ats"),
                    "live": True,
                    "final_url": nested.get("apply_url") or cand,
                    "discovered_apply_url": nested.get("apply_url") or cand,
                    "jd": nested.get("jd") or "",
                    "questions": nqs,
                    "questions_count": len(nqs),
                    "has_resume_upload": any(q.get("type") == "input_file" and "cover" not in (q.get("label") or "").lower() for q in nqs),
                    "has_cover_upload": any("cover" in (q.get("label") or "").lower() for q in nqs),
                    "needs_login": False,
                    "has_bot_gate": False,
                    "multi_step": False,
                    "can_autofill": True,
                    "fill_mode": "auto_ready",
                    "hand_fill_reasons": [],
                    "crawl": nested,
                }

    plain = strip_html(html_text[:120000])
    is_closed = code in (404, 410) or bool(CLOSED_TEXT_RE.search(plain[:12000]))
    has_bot_gate = code in (403, 429) or bool(ACTIVE_BOT_GATE_RE.search(html_text[:25000]))
    needs_login = bool(LOGIN_WALL_RE.search(plain[:15000])) or (ats in LOGIN_HEAVY_ATS)
    multi_step = ats in ("Workday", "LinkedIn", "iCIMS", "Oracle ORC", "Taleo", "SuccessFactors")

    reasons = []
    if is_closed:
        reasons.append("Posting appears closed or returned HTTP %d." % code if code in (404, 410) else "Page says posting is closed or expired.")
    if has_bot_gate:
        reasons.append("Site returned anti-bot verification / HTTP %d; open in your signed-in browser." % code)
    if ats in ("Lensa", "Built In", "Dice"):
        reasons.append("Aggregator link (%s): open in browser to reach the employer's direct ATS form." % ats)
    if ats == "LinkedIn":
        reasons.append("LinkedIn requires your signed-in browser session (use the JCC Extension on the LinkedIn tab).")
    if needs_login and ats in LOGIN_HEAVY_ATS:
        reasons.append("%s typically requires an employer portal login (use 1Password to sign in, then click Autofill in the JCC Extension)." % ats)
    if not questions and not reasons and ats not in AUTOFILL_FRIENDLY_ATS:
        reasons.append("Form is JavaScript-rendered (%s); the JCC Extension will inspect and fill the live DOM when opened." % (ats or "custom site"))

    can_autofill = (not is_closed) and (not has_bot_gate) and (
        ats in AUTOFILL_FRIENDLY_ATS or ats in ("Workday", "LinkedIn", "iCIMS", "Dover") or bool(questions)
    )
    fill_mode = "hand_fill" if (is_closed or has_bot_gate or ats in ("Lensa", "Built In", "Dice", "Taleo", "Oracle ORC", "SuccessFactors")) else (
        "auto_ready" if (questions or ats in AUTOFILL_FRIENDLY_ATS) else "needs_browser_probe"
    )
    return {
        "ok": not is_closed and not has_bot_gate,
        "method": "headless_dom_probe" if used_headless else "http_probe",
        "http_status": code,
        "ats": ats,
        "live": False if is_closed else (True if code == 200 and not has_bot_gate else None),
        "closed_reason": reasons[0] if is_closed and reasons else None,
        "final_url": final_url,
        "questions": questions,
        "questions_count": len(questions),
        "forms_count": forms_count,
        "iframes": [fr["src"] for fr in iframes[:5]],
        "has_resume_upload": any(q.get("type") == "input_file" and "cover" not in (q.get("label") or "").lower() for q in questions),
        "has_cover_upload": any("cover" in (q.get("label") or "").lower() for q in questions),
        "needs_login": needs_login,
        "has_bot_gate": has_bot_gate,
        "multi_step": multi_step,
        "can_autofill": can_autofill,
        "fill_mode": fill_mode,
        "hand_fill_reasons": reasons,
    }
