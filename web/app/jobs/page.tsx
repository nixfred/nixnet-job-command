"use client"

import * as React from "react"
import { Suspense } from "react"
import { browser } from "react-dom"
import Link from "next/link"
import { PlusIcon } from "lucide-react"

import { openAddJob } from "@/components/add-job"
import { PageHeader } from "@/components/app-shell"
import { NlaButton } from "@/components/company-actions"
import { JobBadges, Ref, StarButton, StatusBadge } from "@/components/job-bits"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Card } from "@/components/ui/card"
import { Empty, EmptyHeader, EmptyTitle } from "@/components/ui/empty"
import { Input } from "@/components/ui/input"
import { Select, SelectContent, SelectGroup, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select"
import { Skeleton } from "@/components/ui/skeleton"
import { firstSafeUrl, STATUSES, useJobs, usePolicy } from "@/lib/api"
import { isPaused, isStarred, isStretch, jobHref, jobMatches } from "@/lib/jobs"
import type { Job } from "@/lib/types"
import { cn } from "@/lib/utils"

const ALL = "__all"
const SORTS = [
  ["rank", "Sort: apply order"],
  ["fit", "Fit score"],
  ["company", "Company"],
  ["comp", "Top of pay range"],
  ["updated", "Recently updated"],
] as const

// Only the search text and sort order are remembered. The status, fit, source and tier filters always
// start at "All", so a filter left over from an earlier visit can never hide a role you are looking for.
// The queue's "Open all in Jobs" writes the same key.
const STORE = "jobsFilter"
const VALID_SORTS = new Set<string>(SORTS.map(([k]) => k))
function loadSaved() {
  try {
    const o = JSON.parse(localStorage.getItem(STORE) || "{}")
    const s = String(o.sort || "rank")
    return { q: String(o.q || ""), sort: VALID_SORTS.has(s) ? s : "rank" }
  } catch {
    return { q: "", sort: "rank" }
  }
}

function Filter({
  label,
  value,
  onChange,
  options,
}: {
  label: string
  value: string
  onChange: (v: string) => void
  options: readonly (readonly [string, string])[]
}) {
  return (
    <Select value={value} onValueChange={onChange}>
      <SelectTrigger aria-label={label} className="w-full sm:w-44">
        <SelectValue />
      </SelectTrigger>
      <SelectContent>
        <SelectGroup>
          {options.map(([v, l]) => (
            <SelectItem key={v} value={v}>
              {l}
            </SelectItem>
          ))}
        </SelectGroup>
      </SelectContent>
    </Select>
  )
}

function JobRow({ job, paused }: { job: Job; paused: boolean }) {
  const toApply = job.status === "To apply"
  const extUrl = firstSafeUrl(job.apply_url, job.posting_url)
  return (
    <div className="grid grid-cols-[88px_1fr] items-center gap-x-3.5 gap-y-2 border-b px-4 py-3 last:border-b-0 hover:bg-accent/40 md:grid-cols-[88px_1fr_auto]">
      <div className="flex items-center gap-1.5">
        <StarButton job={job} />
        <Ref>{job.ref}</Ref>
      </div>
      <div className="min-w-0">
        <Link href={jobHref(job.ref)} className="font-bold text-success hover:underline">
          {job.company} · {job.role}
        </Link>
        <div className="mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-1 text-sm text-muted-foreground">
          <StatusBadge status={job.status} />
          <JobBadges job={job} paused={paused && toApply} />
          <span>Fit {job.fit_score ?? "?"}</span>
          <span>{job.comp || "Pay not posted"}</span>
          <span>
            {job.location}
            {job.remote ? " · " + job.remote : ""}
          </span>
          <span>{job.source}</span>
          {!!job.n_questions && <span>{job.n_questions} form questions</span>}
        </div>
      </div>
      <div className="col-start-2 flex flex-wrap items-center gap-2 md:col-start-3 md:justify-end">
        {extUrl === "#" ? (
          <Button size="sm" variant={toApply ? "default" : "outline"} disabled>
            {toApply ? "Apply ↗" : "Posting ↗"}
          </Button>
        ) : (
          <Button asChild size="sm" variant={toApply ? "default" : "outline"}>
            <a href={extUrl} target="_blank" rel="noopener noreferrer">
              {toApply ? "Apply ↗" : "Posting ↗"}
            </a>
          </Button>
        )}
        <Button asChild size="sm" variant="outline">
          <Link href={jobHref(job.ref)}>Open</Link>
        </Button>
        <NlaButton job={job} size="sm" />
      </div>
    </div>
  )
}

export default function Page() {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <JobsPage />
    </Suspense>
  )
}

function JobsPage() {
  // The saved search lives in localStorage, so this part renders in the browser only.
  React.use(browser("The saved search and sort are stored in localStorage."))
  const { data: jobs, error: jobsError } = useJobs()
  const { data: policy } = usePolicy()
  const [q, setQ] = React.useState(() => loadSaved().q)
  const [sort, setSort] = React.useState(() => loadSaved().sort)
  const [status, setStatus] = React.useState(ALL)
  const [fit, setFit] = React.useState(ALL)
  const [mode, setMode] = React.useState(ALL)
  const [source, setSource] = React.useState(ALL)
  const [tier, setTier] = React.useState(ALL)

  React.useEffect(() => {
    try {
      localStorage.setItem(STORE, JSON.stringify({ q, sort }))
    } catch {}
  }, [q, sort])

  const all = jobs ?? []
  const sources = [...new Set(all.map((j) => j.source_group || j.source).filter(Boolean) as string[])].sort()
  const list = all.filter(
    (j) =>
      (status === ALL || j.status === status) &&
      (source === ALL || (j.source_group || j.source) === source) &&
      (tier === ALL || j.tier === tier) &&
      (fit !== "stretch" || isStretch(j)) &&
      (fit !== "main" || !isStretch(j)) &&
      (fit !== "starred" || isStarred(j)) &&
      (mode === ALL ||
        (mode === "hand_fill"
          ? Boolean(j.hand_fill_needed || j.fill_mode === "hand_fill")
          : mode === "ready"
            ? Boolean((j.blocker_tags || []).includes("ready"))
            : mode === "missing_fact"
              ? Boolean((j.blocker_tags || []).includes("missing_fact") || (j.missing_facts_count ?? 0) > 0 || (j.pending_ai_reviews ?? 0) > 0)
              : mode === "consent_waiting"
                ? Boolean((j.blocker_tags || []).includes("consent_waiting") || j.has_consent_gates)
                : mode === "login_1password"
                  ? Boolean((j.blocker_tags || []).includes("login_1password") || j.needs_login)
                  : mode === "captcha"
                    ? Boolean((j.blocker_tags || []).includes("captcha") || j.has_bot_gate)
                    : mode === "closed_probe"
                      ? Boolean((j.blocker_tags || []).includes("closed") || j.status === "Closed")
                      : (mode === "needs_prep" && j.can_prepare) || (j.fill_mode || "needs_prep") === mode)) &&
      jobMatches(j, q)
  )
  if (sort === "fit") list.sort((a, b) => (b.fit_score || 0) - (a.fit_score || 0))
  if (sort === "company") list.sort((a, b) => a.company.localeCompare(b.company))
  if (sort === "comp") list.sort((a, b) => (b.comp_max || 0) - (a.comp_max || 0))
  if (sort === "updated") list.sort((a, b) => String(b.updated_at || "").localeCompare(String(a.updated_at || "")))

  const filtered = status !== ALL || source !== ALL || tier !== ALL || fit !== ALL || mode !== ALL
  const hidden = filtered && q ? all.filter((j) => jobMatches(j, q)).length - list.length : 0
  const clearFilters = () => {
    setStatus(ALL)
    setFit(ALL)
    setMode(ALL)
    setSource(ALL)
    setTier(ALL)
  }

  return (
    <>
      <PageHeader
        title="Pipeline"
        command="pipeline"
        description={`${all.length} roles tracked. Open one for answers, the JD, screenshots and the timeline.`}
        actions={
          <>
            <Button onClick={() => openAddJob()}>
              <PlusIcon data-icon="inline-start" />
              Add a role
            </Button>
            <Button asChild variant="outline">
              <Link href="/referrals">Referrals</Link>
            </Button>
          </>
        }
      />
      <nav aria-label="Filter by status" className="mb-4 flex flex-wrap gap-2">
        {STATUSES.map((st) => {
          const n = all.filter((j) => j.status === st).length
          const on = status === st
          return (
            <button
              key={st}
              type="button"
              aria-pressed={on}
              onClick={() => setStatus(on ? ALL : st)}
              className={cn(
                "flex min-w-24 flex-col items-start rounded-lg border px-3 py-2 text-left transition-colors",
                on ? "border-mint/50 bg-accent" : "bg-card hover:border-mint/30",
                !n && !on && "opacity-50"
              )}
            >
              <span className={cn("font-mono text-xl font-bold", on ? "text-mint" : "text-foreground")}>{n}</span>
              <span className="text-xs text-muted-foreground">{st}</span>
            </button>
          )
        })}
      </nav>
      <div className="mb-3 flex flex-wrap items-center gap-3">
        <Input
          type="search"
          aria-label="Search jobs"
          placeholder="Search company, role, ref, location, status or JD…"
          className="h-10 min-w-64 flex-1 text-base"
          autoComplete="off"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          onKeyDown={(e) => e.key === "Escape" && (e.preventDefault(), setQ(""))}
        />
        <span className="text-sm text-muted-foreground">
          Showing {list.length} of {all.length} roles
        </span>
      </div>
      <div className="mb-3.5 grid grid-cols-2 items-center gap-2 sm:flex sm:flex-wrap">
        <Filter label="Status" value={status} onChange={setStatus} options={[[ALL, "All statuses"], ...STATUSES.map((s) => [s, s] as const)]} />
        <Filter
          label="Fit"
          value={fit}
          onChange={setFit}
          options={[
            [ALL, "All fits"],
            ["stretch", "Stretch only"],
            ["main", "Main queue only"],
            ["starred", "Starred only"],
          ]}
        />
        <Filter
          label="Blocker / Autofill"
          value={mode}
          onChange={setMode}
          options={[
            [ALL, "All blockers / modes"],
            ["ready", "Auto-ready"],
            ["missing_fact", "Missing fact / AI review"],
            ["consent_waiting", "Consent waiting"],
            ["login_1password", "Login / 1Password"],
            ["captcha", "CAPTCHA / bot gate"],
            ["hand_fill", "Hand fill needed"],
            ["needs_prep", "Needs prep"],
            ["closed_probe", "Closed / gone"],
          ]}
        />
        <Filter label="Source" value={source} onChange={setSource} options={[[ALL, "All sources"], ...sources.map((s) => [s, s] as const)]} />
        <Filter
          label="Tier"
          value={tier}
          onChange={setTier}
          options={[
            [ALL, "All tiers"],
            ["A", "A"],
            ["B", "B"],
            ["C", "C"],
          ]}
        />
        <Filter label="Sort" value={sort} onChange={setSort} options={SORTS} />
        <Button asChild variant="ghost" className="text-muted-foreground">
          <Link href="/data">Import JSON</Link>
        </Button>
      </div>
      {hidden > 0 && (
        <Alert variant="warning" className="mb-3">
          <AlertDescription>
            <span>
              <b>
                {hidden} more match &ldquo;{q}&rdquo;
              </b>{" "}
              but are hidden by the filters above.{" "}
              <Button variant="link" className="h-auto p-0" onClick={clearFilters}>
                Clear filters
              </Button>
            </span>
          </AlertDescription>
        </Alert>
      )}
      {jobsError ? (
        <Alert variant="destructive">
          <AlertDescription>
            Could not load jobs ({jobsError.message || "server unreachable"}). Check that NixNet Job Command is running and refresh.
          </AlertDescription>
        </Alert>
      ) : !jobs ? (
        <Skeleton className="h-96 w-full" />
      ) : (
        <Card className="gap-0 py-0">
          {list.length ? (
            list.map((j) => <JobRow key={j.ref} job={j} paused={isPaused(policy, j.company)} />)
          ) : (
            <Empty>
              <EmptyHeader>
                <EmptyTitle>No matches</EmptyTitle>
              </EmptyHeader>
            </Empty>
          )}
        </Card>
      )}
    </>
  )
}
