#!/usr/bin/env python3
"""Roles as Markdown files, from the command line.

  python3 builder/markdown_tool.py export
  python3 builder/markdown_tool.py import <folder> [--dry-run] [--overwrite]

`export` asks the running app to write one .md file per role into its Markdown
folder (markdown_dir in config.toml, by default data/markdown) and prints
where they went.

`import` reads every .md file under a folder and hands them to the running
app. Each file is one role: frontmatter with at least a company and a title,
then sections such as Summary, Application notes, Activity and Original job
description. A file that describes a role already tracked updates it and keeps
your edits; --overwrite lets the file win. --dry-run shows what would happen
and changes nothing.

Talks only to the local app (default http://127.0.0.1:8742, or --url, or
NJC_URL). Standard library only.
"""
import argparse
import json
import os
import sys
import urllib.error
import urllib.request

BATCH = 100


def call(base, path, body):
    req = urllib.request.Request(base.rstrip("/") + path, data=json.dumps(body).encode(), method="POST",
                                 headers={"Content-Type": "application/json", "X-Actor": "markdown-tool"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise SystemExit("The app answered %s: %s" % (e.code, e.read().decode("utf-8", "replace")[:300]))
    except urllib.error.URLError as e:
        raise SystemExit("Could not reach the app at %s (%s). Is it running? Try `make run`." % (base, e.reason))


def collect(folder):
    files = []
    for root, dirs, names in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if not d.startswith("."))
        for n in sorted(names):
            if not n.startswith(".") and n.lower().endswith(".md"):
                fp = os.path.join(root, n)
                with open(fp, encoding="utf-8", errors="replace") as f:
                    files.append({"name": os.path.relpath(fp, os.path.dirname(os.path.abspath(folder))), "text": f.read()})
    return files


def main():
    p = argparse.ArgumentParser(description="Export roles to Markdown files, or import a folder of them.")
    p.add_argument("--url", default=os.environ.get("NJC_URL") or os.environ.get("JCC_URL") or "http://127.0.0.1:%s" % (os.environ.get("NJC_PORT") or os.environ.get("JCC_PORT") or 8742))
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("export", help="write one .md per role into the app's Markdown folder")
    imp = sub.add_parser("import", help="read a folder of .md files into the app")
    imp.add_argument("folder")
    imp.add_argument("--dry-run", action="store_true", help="show what would happen; change nothing")
    imp.add_argument("--overwrite", action="store_true", help="let the files replace values already in the app")
    args = p.parse_args()

    if args.cmd == "export":
        r = call(args.url, "/api/export/markdown", {})
        print("%d roles in %s (%d written, %d unchanged, %d old files removed)" % (r["roles"], r["dir"], r["written"], r["unchanged"], r["removed"]))
        return
    if not os.path.isdir(args.folder):
        raise SystemExit("Not a folder: %s" % args.folder)
    files = collect(args.folder)
    if not files:
        raise SystemExit("No .md files under %s" % args.folder)
    total = {"add": 0, "update": 0, "skipped": []}
    for i in range(0, len(files), BATCH):
        r = call(args.url, "/api/import/markdown", {"files": files[i:i + BATCH], "dry_run": args.dry_run, "overwrite": args.overwrite})
        total["add"] += r["add"]
        total["update"] += r["update"]
        total["skipped"] += r["skipped"]
    verb = "would be" if args.dry_run else "were"
    print("%d files read: %d roles %s added, %d matched a role already tracked, %d skipped" % (len(files), total["add"], verb, total["update"], len(total["skipped"])))
    for s in total["skipped"]:
        print("  skipped %s: %s" % (s["name"], s["why"]))
    if args.dry_run:
        print("Dry run: nothing changed. Run again without --dry-run to import.")


if __name__ == "__main__":
    main()
