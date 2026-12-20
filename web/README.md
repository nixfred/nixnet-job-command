# web: the UI

A Next.js app (TypeScript, Tailwind, shadcn/ui), exported as static HTML into `app/static/`
and served by the Python server, so running NixNet Job Command needs only Python. Node is
needed only to work on the UI.

## Develop

```sh
make web-install   # once: npm ci in web/
make dev-api       # terminal 1: the Python backend on :8742, accepting writes from :3000
make web-dev       # terminal 2: Next.js on http://localhost:3000, proxying /api to :8742
```

`make dev-api` uses your normal config and database. To work on a throwaway copy, point
`NJC_DATA` at an empty folder and `NJC_SEED` at `seed/example_seed.json`.

## Build

```sh
make web-build     # static export, copied into app/static (commit it with your change)
make web-check     # what CI runs: fails when app/static doesn't match a fresh build
make run           # serve it from the Python server, as users get it
```

Use **Node 24** for the committed export to match CI. Node 26 can change the order of
metadata and the grouping of inline scripts in every HTML page even with the same lockfile.
The build ID comes from `package.json`. When you release, bump its `version` together with
`VERSION` in `app/config.py`. A test checks that they match.

## Notes

- **No server features.** The build is `output: "export"`: no route handlers, server actions,
  rewrites or middleware. All data comes from the Python API in the browser (`lib/api.ts`, SWR).
- **Pages that need a runtime id use a query string**, e.g. `/job?ref=J-001`, because static
  export can't pre-build `/job/[ref]` for refs that only exist in the database.
- **Branding is runtime data.** App name, brand and logo come from `/api/stats`, not from the build.
- **Keep the XSS rules.** Never use `dangerouslySetInnerHTML`; pass links from job data through `safeUrl()`.
- Old `#/queue`, `#/queue/J-001` and `#/job/J-001` links redirect to the new paths (`lib/nav.ts`).
- **Charts have one y-axis each.** The old Progress chart put the running total on a second
  axis; it is now its own chart under the daily bars.
