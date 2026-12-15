#!/usr/bin/env python3
"""Cross-machine 1Password CLI (`op`) helper for NixNet Job Command.

Works on any macOS or Linux host where `op` is installed:
  - Headless server mode: OP_SERVICE_ACCOUNT_TOKEN or OP_CONNECT_HOST + OP_CONNECT_TOKEN.
  - Desktop client mode:  1Password desktop app biometric / CLI integration (run locally via
    builder/onepassword_sync.py so biometric prompts stay on the client machine).

Security boundary:
  - NEVER returns, logs, or stores passwords, secret tokens, TOTP codes, or concealed fields.
  - Only syncs non-secret Identity contact fields (name, email, phone, address, links) and
    returns Login item metadata (title, vault, item id, portal URLs) so the candidate can
    sign in with 1Password on their own machine.

Stdlib only (Python 3.9+).
"""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
from urllib.parse import urlparse


SECRET_FIELD_TYPES = frozenset(("CONCEALED", "OTP", "SSHKEY", "CREDIT_CARD_NUMBER", "CREDIT_CARD_TYPE"))
SECRET_LABEL_RE = re.compile(
    r"password|passwd|\bpwd\b|passphrase|passcode|secret|token|\bpin\b|\bssn\b|social\s+security|"
    r"api[_\s-]?key|private\s+key|access\s+key|ssh\s+key|\btotp\b|\botp\b|\b2fa\b|\bmfa\b|"
    r"recovery|backup\s+code|security\s+(question|answer)|\bcvv\b|\bcvc\b|card\s+number|"
    r"bank\s+account|routing\s+number|passport\s+number|driver'?s?\s+licen[cs]e|tax\s+id|\bein\b|\btin\b|\bbearer\b",
    re.I,
)
SECRET_VALUE_RE = re.compile(
    r"-----BEGIN[A-Z ]*PRIVATE KEY-----|^(?:ops_|ghp_|gho_|github_pat_|sk-[A-Za-z0-9]{16,}|AKIA[0-9A-Z]{16})"
)
SHARED_ATS_HOST_TOKENS = frozenset((
    "www", "jobs", "careers", "apply", "boards", "job-boards", "com", "io", "net", "org", "co",
    "greenhouse", "ashbyhq", "lever", "workable", "icims", "linkedin", "smartrecruiters",
    "bamboohr", "myworkdayjobs", "myworkdaysite", "rippling", "taleo", "ultipro", "jobvite",
    "breezy", "dover", "recruitee", "pinpointhq", "applytojob", "paylocity", "dayforcehcm",
))


def is_secret_label(text):
    """Return True if a label/key/question looks like a password, token, PIN, SSN, or credential."""
    s = str(text or "").strip()
    return bool(s and SECRET_LABEL_RE.search(s))


def is_secret_value(text):
    """Return True if a value looks like a private key or API/service token."""
    s = str(text or "").strip()
    return bool(s and SECRET_VALUE_RE.search(s))


def is_secret_field(field):
    """Return True if an identity field dict has a concealed/secret type, purpose, label, section, or secret value."""
    if not isinstance(field, dict):
        return False
    ftype = str(field.get("type") or "").strip().upper()
    purpose = str(field.get("purpose") or "").strip().upper()
    if ftype in SECRET_FIELD_TYPES or purpose in ("NOTES", "PASSWORD"):
        return True
    for part in (field.get("label"), field.get("id")):
        if is_secret_label(part):
            return True
    sec = field.get("section")
    sec_label = sec.get("label") if isinstance(sec, dict) else sec
    if is_secret_label(sec_label):
        return True
    if is_secret_value(field.get("value")):
        return True
    return False

# Map 1Password Identity built-in field ids & labels to JCC settings.identity labels.
OP_FIELD_LABEL_MAP = {
    "firstname": "First name",
    "initial": "Middle name / initial",
    "lastname": "Last name",
    "email": "Email",
    "defphone": "Phone",
    "cellphone": "Phone",
    "homephone": "Phone",
    "jobtitle": "Job title",
    "website": "Website",
    "street": "Address",
    "city": "City",
    "state": "State",
    "zip": "ZIP",
    "country": "Country",
}


def find_op_binary():
    """Return path to `op` CLI binary, or None."""
    env_bin = os.environ.get("NJC_OP_BIN")
    if env_bin and os.path.isfile(env_bin) and os.access(env_bin, os.X_OK):
        return env_bin
    for cand in (shutil.which("op"), "/usr/bin/op", "/opt/homebrew/bin/op", "/usr/local/bin/op"):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def auth_mode():
    """Detect how 1Password CLI is configured in this process environment."""
    if os.environ.get("OP_SERVICE_ACCOUNT_TOKEN"):
        return "service_account"
    if os.environ.get("OP_CONNECT_HOST") and os.environ.get("OP_CONNECT_TOKEN"):
        return "connect"
    return "desktop_or_unconfigured"


def _run_op(args, timeout=12):
    op_bin = find_op_binary()
    if not op_bin:
        return None, "1Password CLI (`op`) is not installed on this host."
    env = dict(os.environ)
    env.setdefault("OP_BIOMETRIC_UNLOCK_ENABLED", "true")
    try:
        p = subprocess.run(
            [op_bin, *args],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )
    except subprocess.TimeoutExpired:
        return None, "1Password CLI timed out waiting for authentication."
    except Exception as e:
        return None, str(e)
    if p.returncode != 0:
        err = (p.stderr or p.stdout or "").strip().splitlines()
        msg = err[0][:240] if err else ("op exited %d" % p.returncode)
        return None, msg
    return p.stdout, None


def status(vault_name="Identity", probe_vault=False):
    """Non-blocking status of 1Password CLI on this host (never triggers GUI biometric prompts unless probe_vault=True)."""
    op_bin = find_op_binary()
    mode = auth_mode()
    version = None
    if op_bin:
        out, _ = _run_op(["--version"], timeout=5)
        if out:
            version = out.strip()
    out = {
        "installed": bool(op_bin),
        "binary": op_bin,
        "version": version,
        "mode": mode,
        "vault": vault_name,
        "headless_ready": bool(op_bin and mode in ("service_account", "connect")),
        "items": [],
        "error": None,
    }
    if probe_vault and op_bin:
        if mode == "desktop_or_unconfigured" and not (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY") or os.uname().sysname == "Darwin"):
            out["error"] = "Headless host has `op` installed; set OP_SERVICE_ACCOUNT_TOKEN (or run builder/onepassword_sync.py on any desktop client)."
            return out
        items, err = list_vault_identities(vault_name)
        if err:
            out["error"] = err
        else:
            out["items"] = items
    return out


def list_vault_identities(vault_name):
    """List Identity items in `vault_name` (metadata only, zero secrets)."""
    raw, err = _run_op(["item", "list", "--vault", vault_name, "--categories", "Identity", "--format", "json"], timeout=15)
    if err:
        return [], err
    try:
        rows = json.loads(raw or "[]")
    except Exception as e:
        return [], "Invalid JSON from op item list: %s" % e
    items = []
    for r in rows:
        if isinstance(r, dict):
            items.append({
                "id": r.get("id"),
                "title": r.get("title"),
                "category": r.get("category"),
                "updated_at": r.get("updated_at"),
                "vault": (r.get("vault") or {}).get("name") or vault_name,
            })
    return items, None


def read_identity_fields(vault_name, item_ref=None):
    """Read non-secret contact/job-application fields from a 1Password Identity item."""
    items, err = list_vault_identities(vault_name)
    if err:
        return None, err
    if not items:
        return None, "No Identity items found in 1Password vault %r." % vault_name

    target = None
    if item_ref:
        want = str(item_ref).strip().lower()
        for it in items:
            if (it.get("id") or "").lower() == want or (it.get("title") or "").lower() == want:
                target = it
                break
        if not target:
            avail = ", ".join(str(it.get("title") or it.get("id") or "?") for it in items[:5])
            return None, "1Password Identity item %r not found in vault %r (available: %s)." % (item_ref, vault_name, avail)
    if not target:
        target = items[0]

    raw, err = _run_op(["item", "get", target["id"], "--vault", vault_name, "--format", "json"], timeout=15)
    if err:
        return None, err
    try:
        obj = json.loads(raw or "{}")
    except Exception as e:
        return None, "Invalid JSON from op item get: %s" % e

    fields = []
    seen = set()
    for f in obj.get("fields") or []:
        if not isinstance(f, dict) or is_secret_field(f):
            continue
        fid = str(f.get("id") or "").strip().lower()
        raw_label = str(f.get("label") or fid).strip()
        val = str(f.get("value") or "").strip()
        if not raw_label or not val:
            continue
        label = OP_FIELD_LABEL_MAP.get(fid, raw_label)
        section = ""
        if isinstance(f.get("section"), dict):
            section = str(f["section"].get("label") or "").strip()
        if label.lower() in seen:
            continue
        seen.add(label.lower())
        fields.append({"label": label, "value": val, "section": section})

    identities = [
        {"name": it["title"], "use": "Synced from 1Password vault %s" % vault_name}
        for it in items if it.get("title")
    ]
    return {
        "vault": vault_name,
        "item_id": target["id"],
        "item_title": target["title"],
        "identities": identities,
        "fields": fields,
    }, None


def find_portal_logins(url, company="", vault_name=None, allow_desktop=False):
    """Find matching Login item TITLES (never passwords!) in 1Password for a job portal URL/company."""
    host = (urlparse(str(url or "")).hostname or "").lower()
    if not find_op_binary():
        return {"available": False, "portal_domain": host, "matches": [], "reason": "op not installed"}
    if not allow_desktop and auth_mode() == "desktop_or_unconfigured":
        return {"available": False, "portal_domain": host, "matches": [], "reason": "desktop_client_only"}
    args = ["item", "list", "--categories", "Login", "--format", "json"]
    if vault_name:
        args += ["--vault", vault_name]
    raw, err = _run_op(args, timeout=12)
    if err:
        return {"available": False, "portal_domain": host, "matches": [], "reason": err}
    try:
        rows = json.loads(raw or "[]")
    except Exception:
        return {"available": False, "portal_domain": host, "matches": [], "reason": "parse_error"}

    host_parts = [p for p in host.split(".") if p and p not in SHARED_ATS_HOST_TOKENS and len(p) >= 4]
    co_low = re.sub(r"[^a-z0-9]+", " ", str(company or "").split(" (")[0].lower()).strip()

    def _url_matches_host(raw_href, target_host):
        if not raw_href or not target_host:
            return False
        # Never match by bare shared ATS hostname (every company on boards.greenhouse.io shares the host!)
        if any(tok in target_host.split(".") for tok in ("greenhouse", "ashbyhq", "lever", "workable", "icims", "linkedin", "myworkdayjobs")):
            return False
        s = raw_href if "://" in raw_href else ("https://" + raw_href)
        uh = (urlparse(s).hostname or "").lower()
        if not uh:
            return False
        if uh == target_host:
            return True
        return uh.endswith("." + target_host) or target_host.endswith("." + uh)

    matches = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        title = str(r.get("title") or "").replace("\r", " ").replace("\n", " ").strip()
        t_low = title.lower()
        raw_urls = [str(u.get("href") or "").strip() for u in (r.get("urls") or []) if isinstance(u, dict) and u.get("href")]
        hit = False
        if host and any(_url_matches_host(u, host) for u in raw_urls):
            hit = True
        elif co_low and len(co_low) >= 3 and (
            re.search(r"\b" + re.escape(co_low) + r"\b", t_low)
            or any(co_low.replace(" ", "") in (urlparse(u if "://" in u else "https://" + u).hostname or "").lower() for u in raw_urls)
        ):
            hit = True
        elif host_parts and any(re.search(r"\b" + re.escape(hp) + r"\b", t_low) for hp in host_parts):
            hit = True
        if hit:
            mv = str((r.get("vault") or {}).get("name") or (vault_name or "")).replace("\r", " ").replace("\n", " ").strip()
            item_arg = str(r.get("id") or title).replace("\r", " ").replace("\n", " ").strip()
            # Safe non-secret hint strictly shell-quoted with shlex.quote + `--` (NEVER password or --reveal!)
            parts = ["op", "item", "get"]
            if mv:
                parts += ["--vault", mv]
            parts += ["--fields", "label=username", "--", item_arg]
            op_hint = " ".join(shlex.quote(x) for x in parts)
            matches.append({
                "id": r.get("id"),
                "title": title,
                "vault": mv,
                "urls": raw_urls[:3],
                "op_hint": op_hint,
            })
    return {"available": True, "portal_domain": host, "matches": matches[:5]}


def client_sync_command(server_url, vault_name="Identity"):
    """Copy-paste command any Tailscale desktop client with `op` can run to sync 1Password -> JCC."""
    clean_url = str(server_url or "").replace("\r", "").replace("\n", "").rstrip("/")
    clean_vault = str(vault_name or "Identity").replace("\r", "").replace("\n", "")
    return "python3 builder/onepassword_sync.py --url %s --vault %s" % (shlex.quote(clean_url), shlex.quote(clean_vault))


def check_login_command(server_url, ref, vault_name="Identity"):
    """Copy-paste CLI hint to list matching 1Password Login titles (never passwords!) on a desktop client."""
    clean_url = str(server_url or "").replace("\r", "").replace("\n", "").rstrip("/")
    clean_vault = str(vault_name or "Identity").replace("\r", "").replace("\n", "")
    clean_ref = str(ref or "").replace("\r", "").replace("\n", "")
    return "python3 builder/onepassword_sync.py --url %s --vault %s check-login %s" % (
        shlex.quote(clean_url), shlex.quote(clean_vault), shlex.quote(clean_ref)
    )
