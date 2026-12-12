#!/usr/bin/env python3
"""Cross-machine 1Password <-> NixNet Job Command sync CLI.

Works on ANY machine on your Tailscale network (macOS, Arch/Debian Linux) where `op`
(1Password CLI) is installed:
  - `pull` (default): reads non-secret Identity fields from your 1Password vault
    (e.g. "Job Hunter") via local `op` (biometric app unlock OR OP_SERVICE_ACCOUNT_TOKEN)
    and pushes them to JCC (`POST /api/onepassword/sync`), updating settings.identity & user.md.
  - `push`: creates or updates your Legal & Preferred Identity items in 1Password from JCC.
  - `check-login <ref>`: lists matching 1Password Login item TITLES (never passwords!) for a
    job's portal domain/company so you know which 1Password login to use on Workday/iCIMS/etc.

NEVER prints, logs, or sends passwords, tokens, TOTP codes, or concealed fields.
Standard library only (Python 3.9+).
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "app"))

import config as CFG_MOD  # noqa: E402
import onepassword as OP  # noqa: E402


def default_server_url():
    for k in ("NJC_URL", "JCC_URL"):
        v = os.environ.get(k)
        if v:
            return v.rstrip("/")
    cfg = CFG_MOD.Config()
    if cfg.public_url:
        return cfg.public_url.rstrip("/")
    return "http://127.0.0.1:%d" % cfg.port


def api_call(base, path, method="GET", body=None, actor="onepassword-sync", timeout=30):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"X-Actor": actor, "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base.rstrip("/") + path, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace") or "{}")
    except urllib.error.HTTPError as e:
        raise SystemExit("API %s %s failed (%d): %s" % (method, path, e.code, e.read().decode("utf-8", "replace")[:300]))
    except urllib.error.URLError as e:
        raise SystemExit("Could not reach JCC at %s (%s)" % (base, e.reason))


def cmd_pull(base, vault, item_ref=None):
    data, err = OP.read_identity_fields(vault, item_ref=item_ref)
    if err:
        raise SystemExit("1Password read failed: %s" % err)
    res = api_call(base, "/api/onepassword/sync", method="POST", body=data)
    print("Synced %d non-secret identity fields from 1Password vault '%s' (%s) -> %s" % (
        res.get("fields_count", 0), vault, data.get("item_title") or "Identity", base
    ))
    if res.get("user_md_warning"):
        print("WARNING: user.md refresh failed: %s" % res["user_md_warning"])


def cmd_push(base, vault):
    op_bin = OP.find_op_binary()
    if not op_bin:
        raise SystemExit("1Password CLI (`op`) not found on PATH.")
    settings = api_call(base, "/api/settings")
    idn = settings.get("identity") or {}
    if isinstance(idn, str):
        idn = json.loads(idn)
    fields_list = idn.get("fields") or []
    if not fields_list:
        raise SystemExit("JCC has no identity fields to push.")

    F = {f["label"]: (f.get("value") or "").strip() for f in fields_list if isinstance(f, dict) and f.get("label")}
    p = subprocess.run([op_bin, "vault", "list", "--format", "json"], capture_output=True, text=True, timeout=30)
    if p.returncode != 0:
        raise SystemExit("op vault list failed: %s" % (p.stderr or p.stdout).strip()[:240])
    vaults = {v["name"] for v in json.loads(p.stdout or "[]")}
    if vault not in vaults:
        c = subprocess.run([op_bin, "vault", "create", vault, "--description", "Identities for job applications (NixNet Job Command)"], capture_output=True, text=True, timeout=30)
        if c.returncode != 0:
            raise SystemExit("op vault create failed: %s" % (c.stderr or c.stdout).strip()[:240])
        print("Created 1Password vault: %s" % vault)

    items, err = OP.list_vault_identities(vault)
    if err:
        raise SystemExit("op item list failed: %s" % err)
    have = {i["title"] for i in items}
    tp = subprocess.run([op_bin, "item", "template", "get", "Identity", "--format", "json"], capture_output=True, text=True, timeout=30)
    if tp.returncode != 0:
        raise SystemExit("op item template get failed: %s" % tp.stderr.strip()[:200])
    base_tmpl = json.loads(tp.stdout)

    builtin = {"First name": "firstname", "Last name": "lastname", "Email": "email", "Phone": "defphone", "Job title": "jobtitle", "Website": "website"}
    targets = [(x["name"], F.get("Preferred name") if "preferred" in x["name"].lower() else F.get("First name")) for x in (idn.get("identities") or []) if x.get("name")]
    if not targets:
        legal = F.get("Full legal name") or ("%s %s" % (F.get("First name", ""), F.get("Last name", ""))).strip()
        if legal:
            targets = [(legal, F.get("First name") or legal.split()[0])]

    for title, first in targets:
        if title in have:
            print("Already exists in 1Password vault '%s': %s" % (vault, title))
            continue
        t = json.loads(json.dumps(base_tmpl))
        t["title"] = title
        vals = dict(F)
        if first:
            vals["First name"] = first
        for f in t.get("fields") or []:
            fid = f.get("id")
            for lab, key in builtin.items():
                if key == fid and vals.get(lab):
                    f["value"] = vals[lab]
            if fid == "address":
                f["value"] = ", ".join(p for p in (vals.get("Address"), vals.get("City"), vals.get("State"), vals.get("ZIP")) if p)
        t.setdefault("sections", []).append({"id": "jobs", "label": "Job applications"})
        skip = set(builtin) | {"First name", "Address", "City", "State", "ZIP", "Country"}
        n = 0
        for item in fields_list:
            lab, v = item.get("label") or "", (item.get("value") or "").strip()
            if not lab or not v or lab in skip or OP.SECRET_LABEL_RE.search(lab) or "eeo" in (item.get("section") or "").lower():
                continue
            t["fields"].append({"id": "njc_%d" % n, "label": lab, "type": "URL" if v.startswith("http") else "STRING", "value": v, "section": {"id": "jobs"}})
            n += 1
        fd, path = tempfile.mkstemp(suffix=".json")
        os.chmod(path, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(t, fh)
            cr = subprocess.run([op_bin, "item", "create", "--vault", vault, "--template", path, "--format", "json"], capture_output=True, text=True, timeout=30)
            if cr.returncode != 0:
                raise SystemExit("op item create failed for %s: %s" % (title, (cr.stderr or cr.stdout).strip()[:240]))
            print("Created 1Password Identity '%s' in vault '%s'" % (title, vault))
        finally:
            if os.path.exists(path):
                os.unlink(path)


def cmd_check_login(base, ref, vault=None):
    job = api_call(base, "/api/jobs/" + ref)
    url = job.get("apply_url") or job.get("posting_url") or ""
    company = job.get("company") or ""
    op_bin = OP.find_op_binary()
    if not op_bin:
        raise SystemExit("1Password CLI (`op`) not installed on this client.")
    args = [op_bin, "item", "list", "--categories", "Login", "--format", "json"]
    if vault:
        args += ["--vault", vault]
    p = subprocess.run(args, capture_output=True, text=True, timeout=30)
    if p.returncode != 0:
        raise SystemExit("op item list failed: %s" % (p.stderr or p.stdout).strip()[:240])
    rows = json.loads(p.stdout or "[]")
    co_low = company.split(" (")[0].strip().lower()
    matches = []
    for r in rows:
        title = str(r.get("title") or "")
        urls = [str(u.get("href") or "") for u in (r.get("urls") or []) if isinstance(u, dict)]
        if (co_low and co_low in title.lower()) or any(co_low and co_low.replace(" ", "") in u.lower() for u in urls):
            matches.append({"title": title, "vault": (r.get("vault") or {}).get("name"), "urls": urls[:2]})
    print(json.dumps({"ref": ref, "company": company, "apply_url": url, "matching_logins": matches[:10]}, indent=2))


def default_vault():
    return CFG_MOD.Config().identity_vault


def main():
    dv = default_vault()
    p = argparse.ArgumentParser(description="Sync non-secret Identity fields between 1Password and NixNet Job Command on any Tailscale machine.")
    p.add_argument("--url", default=default_server_url(), help="JCC server URL (default: NJC_URL / config public_url / localhost)")
    p.add_argument("--vault", default=dv, help="1Password vault name (default from config: %s)" % dv)
    sub = p.add_subparsers(dest="cmd")

    sp_pull = sub.add_parser("pull", help="Pull Identity fields from 1Password -> JCC (default)")
    sp_pull.add_argument("--item", default=None, help="Optional specific Identity item title or ID")
    sub.add_parser("push", help="Create missing Identity items in 1Password from JCC")
    sp_cl = sub.add_parser("check-login", help="List matching 1Password Login titles (never passwords) for a job ref")
    sp_cl.add_argument("ref")
    sp_cl.add_argument("--all-vaults", action="store_true")

    args = p.parse_args()
    cmd = args.cmd or "pull"
    if cmd == "pull":
        cmd_pull(args.url, args.vault, item_ref=getattr(args, "item", None))
    elif cmd == "push":
        cmd_push(args.url, args.vault)
    elif cmd == "check-login":
        cmd_check_login(args.url, args.ref, vault=None if args.all_vaults else args.vault)


if __name__ == "__main__":
    main()
