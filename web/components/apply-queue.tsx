"use client"

// The apply queue and the Stretch queue: one role at a time, its answers ready to paste.
// /queue?ref=J-001 (or /stretch?ref=…) picks the role; without a ref the first one shows.
import * as React from "react"
import Link from "next/link"
import { useRouter, useSearchParams } from "next/navigation"
import { toast } from "sonner"

import { AnswerCard } from "@/components/answer-card"
import { NlaButton, PolicyBanners, SkipCompanyButton, StretchMoveButton } from "@/components/company-actions"
import { openAddJob } from "@/components/add-job"
import { typingOrDialog } from "@/components/app-shell"
import { copyText, CopyButton, JobBadges, JobLink, Ref, StarButton, StatusBadge } from "@/components/job-bits"
import { caItems, confirmDuplicates, CustomAnswersCard, DueCallout, DuplicateBanner, StretchReason, WhoToContact } from "@/components/job-sections"
import { TailoredResumeCard } from "@/components/tailored-resume"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "@/components/ui/empty"
import { Input } from "@/components/ui/input"
import { Kbd } from "@/components/ui/kbd"
import { Skeleton } from "@/components/ui/skeleton"
import { api, display, refreshAll, safeUrl, useJob, useJobs, usePolicy, useStats } from "@/lib/api"
import { companyState, isPaused, jobHref, jobMatches, outsideMatches, stretchApplyQueue, toApplyQueue } from "@/lib/jobs"
import type { Job, JobDetail } from "@/lib/types"
import { cn } from "@/lib/utils"

// Each queue keeps its search and triage filter while you move around the app, like the original UI.
type TriageFilter = "all" | "auto_ready" | "needs_prep" | "hand_fill"
const queries = { queue: "", stretch: "" }
const triages: { queue: TriageFilter; stretch: TriageFilter } = { queue: "all", stretch: "all" }

function OutsideMatches({ jobs, q, inList, stretch }: { jobs: Job[]; q: string; inList: Job[]; stretch: boolean }) {
  const router = useRouter()
  const L = outsideMatches(jobs, q, inList)
  if (!L.length) return null
  return (
    <Card size="sm" className="mb-3">
      <CardHeader>
        <CardTitle>
          Also tracked, not in the {stretch ? "stretch" : "apply"} queue ({L.length})
        </CardTitle>
        <CardDescription>
          The queue only lists roles still to apply. These already left it (applied, closed, paused or in the other queue).
        </CardDescription>
        <CardAction>
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              try {
                localStorage.setItem("jobsFilter", JSON.stringify({ q }))
              } catch {}
              router.push("/jobs")
            }}
          >
            Open all in Jobs
          </Button>
        </CardAction>
      </CardHeader>
      <CardContent className="flex flex-col gap-1.5 text-sm">
        {L.slice(0, 12).map((j) => (
          <div key={j.ref} className="flex flex-wrap items-center gap-2">
            <Ref>{j.ref}</Ref>
            <StatusBadge status={j.status} />
            <JobLink job={j} />
            {j.date_applied && <span className="ml-auto text-muted-foreground">applied {j.date_applied}</span>}
          </div>
        ))}
        {L.length > 12 && <div className="text-muted-foreground">+{L.length - 12} more in Jobs</div>}
      </CardContent>
    </Card>
  )
}

// Which checklist steps are ticked, per role, kept while you move around the app.
const ticks: Record<string, number[]> = {}
const copiedAnswers: Record<string, number[]> = {}

function Step({
  n,
  done,
  current,
  onToggle,
  children,
}: {
  n: number
  done: boolean
  current: boolean
  onToggle: () => void
  children: React.ReactNode
}) {
  return (
    <li
      className={cn(
        "flex items-start gap-3 rounded-lg border px-3 py-2.5 text-sm",
        current ? "border-mint/40 bg-accent/50" : "border-transparent"
      )}
    >
      <button
        type="button"
        onClick={onToggle}
        aria-pressed={done}
        aria-label={`Step ${n} ${done ? "done" : "not done"}`}
        className={cn("w-5 shrink-0 pt-px text-left font-mono", done ? "text-mint" : current ? "glow text-mint" : "text-muted-foreground")}
      >
        {done ? "✓" : current ? "▸" : n}
      </button>
      <div className={cn("min-w-0 flex-1", done && "text-muted-foreground line-through decoration-input")}>{children}</div>
    </li>
  )
}

function BriefRow({ k, children }: { k: string; children: React.ReactNode }) {
  return (
    <>
      <dt className="text-muted-foreground">{k}</dt>
      <dd className="min-w-0 truncate text-right">{children}</dd>
    </>
  )
}

function QueueJob({
  job,
  position,
  total,
  stretch,
  go,
  markApplied,
}: {
  job: JobDetail
  position: number
  total: number
  stretch: boolean
  go: (d: number) => void
  markApplied: () => void
}) {
  const { data: stats } = useStats()
  const { data: policy } = usePolicy()
  const d = display(stats)
  // Form answers when the role has them, otherwise the custom answers drafted for it.
  const formAnswers = React.useMemo(() => job.answers ?? [], [job.answers])
  const customAnswers = React.useMemo(() => caItems(job.custom_answers), [job.custom_answers])
  const usingCustom = !formAnswers.length && customAnswers.length > 0
  const answers = usingCustom ? customAnswers : formAnswers
  const applyUrl = safeUrl(job.apply_url || job.posting_url)
  const identity = job.onepassword_identity || d.legalName
  const co = companyState(policy, job.company)

  const [done, setDone] = React.useState<number[]>(() => ticks[job.ref] ?? [])
  const [copied, setCopied] = React.useState<number[]>(() => copiedAnswers[job.ref] ?? [])
  const tick = React.useCallback(
    (i: number, on?: boolean) =>
      setDone((cur) => {
        const has = cur.includes(i)
        const want = on ?? !has
        const next = want ? (has ? cur : [...cur, i]) : cur.filter((x) => x !== i)
        ticks[job.ref] = next
        return next
      }),
    [job.ref]
  )
  const markCopied = React.useCallback(
    (i: number) =>
      setCopied((cur) => {
        if (cur.includes(i)) return cur
        const next = [...cur, i]
        copiedAnswers[job.ref] = next
        if (next.length >= answers.length) tick(2, true)
        return next
      }),
    [job.ref, answers.length, tick]
  )

  const openForm = React.useCallback(() => {
    if (applyUrl === "#") return
    window.open(applyUrl, "_blank", "noopener")
    tick(0, true)
  }, [applyUrl, tick])

  const copyNext = React.useCallback(async () => {
    const i = answers.findIndex((_, k) => !copied.includes(k))
    if (i < 0) return toast("Every answer is copied")
    const ok = await copyText(answers[i].a.trim())
    toast(ok ? `Copied answer ${i + 1}: ${answers[i].q.slice(0, 50)}` : "Select and copy by hand")
    if (ok) markCopied(i)
  }, [answers, copied, markCopied])

  // Keys: o open · c copy next answer · a applied · s or → next · ← previous.
  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (typingOrDialog(e)) return
      if (e.key === "o") openForm()
      else if (e.key === "c") copyNext()
      else if (e.key === "a") markApplied()
      else if (e.key === "s" || e.key === "ArrowRight") go(1)
      else if (e.key === "ArrowLeft") go(-1)
      else return
      e.preventDefault()
    }
    document.addEventListener("keydown", onKey)
    return () => document.removeEventListener("keydown", onKey)
  }, [openForm, copyNext, go, markApplied])

  const steps: React.ReactNode[] = [
    <>
      Open the application{job.ats ? <span className="text-muted-foreground"> on {job.ats}</span> : null}
    </>,
    <span key="id" className="flex flex-wrap items-center gap-2">
      Fill with 1Password: <b className="font-mono text-[13px]">{identity}</b>
      <CopyButton text={identity} label="copy" size="xs" onCopied={() => tick(1, true)} />
    </span>,
    <>
      Paste the answers{" "}
      {!!answers.length && (
        <span className="font-mono text-xs text-muted-foreground">
          {copied.length}/{answers.length}
        </span>
      )}
    </>,
    <>
      Upload <b>{job.resume_version || d.defaultResume}</b>
      {job.cover_letter && (
        <>
          {" "}
          and <b>{job.cover_letter}</b>
        </>
      )}
    </>,
    <>
      Submit, then drop the confirmation on the{" "}
      <Link href={jobHref(job.ref)} className="text-mint underline-offset-2 hover:underline">
        job page
      </Link>
    </>,
  ]
  const current = steps.findIndex((_, i) => !done.includes(i))

  return (
    <div className="grid items-start gap-5 lg:grid-cols-[minmax(0,300px)_minmax(0,1fr)] xl:grid-cols-[280px_minmax(0,1fr)_340px]">
      {/* left: the role and the steps */}
      <section className="flex flex-col gap-4 lg:sticky lg:top-20">
        <div>
          <div className="flex flex-wrap items-center gap-1.5">
            <StarButton job={job} />
            <Ref>{job.ref}</Ref>
            <JobBadges job={job} paused={isPaused(policy, job.company)} />
          </div>
          <h1 id="pageTop" tabIndex={-1} className="mt-1.5 text-3xl leading-tight font-bold">
            {job.company}
          </h1>
          <p className="mt-0.5 text-foreground/85">{job.role}</p>
        </div>
        <DueCallout job={job} />
        <StretchReason job={job} />
        <ol className="flex flex-col gap-1" aria-label="Apply steps">
          {steps.map((body, i) => (
            <Step key={i} n={i + 1} done={done.includes(i)} current={i === current} onToggle={() => tick(i)}>
              {body}
            </Step>
          ))}
        </ol>
        <div className="flex flex-col gap-2">
          <Button size="lg" onClick={markApplied} aria-keyshortcuts="a">
            Mark applied, next role
            <Kbd className="border-primary-foreground/20 bg-primary-foreground/10 text-primary-foreground">a</Kbd>
          </Button>
          <Button size="lg" variant="outline" onClick={openForm} disabled={applyUrl === "#"} aria-keyshortcuts="o">
            Open application ↗<Kbd>o</Kbd>
          </Button>
          <div className="flex flex-wrap gap-1.5 pt-1">
            <Button size="sm" variant="ghost" onClick={() => go(-1)}>
              ← Prev
            </Button>
            <Button size="sm" variant="ghost" onClick={() => go(1)}>
              Skip for now →
            </Button>
          </div>
        </div>
      </section>

      {/* centre: tailored CV + answers */}
      <section className="flex min-w-0 flex-col gap-4">
        <DuplicateBanner job={job} />
        <TailoredResumeCard key={job.ref} job={job} compact onApply={() => tick(0, true)} />
        <div className="flex flex-wrap items-center gap-3 rounded-xl border bg-card px-5 py-3">
          <h2 className="label-mono">answers for {job.company}</h2>
          {!!answers.length && (
            <span className="font-mono text-xs text-muted-foreground">
              {copied.length}/{answers.length} copied{usingCustom ? " · custom set" : ""}
            </span>
          )}
          {!!answers.length && (
            <Button size="xs" variant="outline" className="ml-auto font-mono" onClick={copyNext} aria-keyshortcuts="c">
              copy next <Kbd>c</Kbd>
            </Button>
          )}
        </div>
        {!!formAnswers.length && (
          <div className="flex flex-col gap-2.5">
            {formAnswers.map((a, i) => (
              <AnswerCard
                key={i}
                question={
                  <>
                    <span className="mr-1.5 font-mono text-xs text-muted-foreground">{i + 1}</span>
                    {a.q}
                  </>
                }
                answer={a.a}
                needsReview={!!a.needs_review}
                copied={copied.includes(i)}
                copyProps={{ onCopied: () => markCopied(i) }}
              />
            ))}
          </div>
        )}
        {usingCustom ? (
          <CustomAnswersCard job={job} copied={copied} onCopied={markCopied} />
        ) : (
          <CustomAnswersCard job={job} />
        )}
      </section>

      {/* right: brief, limits, contacts */}
      <aside className="flex min-w-0 flex-col gap-4 lg:col-start-2 xl:col-start-auto">
        <section className="rounded-xl border bg-card p-5">
          <h2 className="label-mono mb-3">brief</h2>
          <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 font-mono text-[13px]">
            <BriefRow k="fit">
              <b className="glow text-mint">{job.fit_score ?? "?"}</b>
              {job.tier && <span className="text-muted-foreground"> · tier {job.tier}</span>}
            </BriefRow>
            <BriefRow k="pay">{job.comp || "not posted"}</BriefRow>
            <BriefRow k="where">{job.location || job.remote || "?"}</BriefRow>
            {job.ats && <BriefRow k="ats">{job.ats}</BriefRow>}
            {job.source && <BriefRow k="source">{job.source}</BriefRow>}
            {co?.max_apps != null && (
              <BriefRow k="limit">
                <span className={co.at_cap ? "text-warning" : undefined}>
                  {co.max_apps} per {co.window_days}d
                </span>
              </BriefRow>
            )}
          </dl>
          {job.fit_notes && <p className="mt-3 border-t pt-3 text-sm text-muted-foreground">{job.fit_notes}</p>}
        </section>
        <WhoToContact job={job} />
        <section className="flex flex-wrap gap-2">
          <SkipCompanyButton company={job.company} size="sm" />
          <StretchMoveButton job={job} size="sm" />
          <NlaButton job={job} />
          <Button asChild size="sm" variant="outline">
            <Link href={jobHref(job.ref)}>Full job page</Link>
          </Button>
        </section>
        <p className="font-mono text-xs text-muted-foreground">
          {stretch ? "stretch" : "queue"} · role {position} of {total}
        </p>
      </aside>
    </div>
  )
}

function Queue({ stretch }: { stretch: boolean }) {
  const router = useRouter()
  const refArg = useSearchParams().get("ref")
  const { data: jobs, error: jobsError } = useJobs()
  const { data: policy } = usePolicy()
  const { data: stats } = useStats()
  const mode = stretch ? "stretch" : "queue"
  const base = "/" + mode
  const [q, setQState] = React.useState(queries[mode])
  const [triage, setTriageState] = React.useState<TriageFilter>(triages[mode])
  const applyingRef = React.useRef(false)
  const setQ = (v: string) => {
    queries[mode] = v
    setQState(v)
  }
  const setTriage = (v: TriageFilter) => {
    triages[mode] = v
    setTriageState(v)
  }

  const all = React.useMemo(
    () => (jobs ? (stretch ? stretchApplyQueue(jobs) : toApplyQueue(jobs, policy)) : []),
    [jobs, stretch, policy]
  )
  const matchesTriage = (j: Job, f: TriageFilter) => {
    if (f === "all") return true
    if (f === "hand_fill") return Boolean(j.hand_fill_needed || j.fill_mode === "hand_fill")
    return (j.fill_mode || "needs_prep") === f
  }
  const counts = React.useMemo(() => {
    let auto = 0
    let prep = 0
    let hand = 0
    for (const j of all) {
      if (j.hand_fill_needed || j.fill_mode === "hand_fill") hand++
      else if (j.fill_mode === "auto_ready") auto++
      else prep++
    }
    return { all: all.length, auto_ready: auto, needs_prep: prep, hand_fill: hand }
  }, [all])

  const Q = all.filter((j) => matchesTriage(j, triage) && jobMatches(j, q))
  const idx = Math.max(0, Q.findIndex((j) => j.ref === refArg))
  const current = Q[idx]
  const { data: job, error: jobError } = useJob(current?.ref ?? null)

  const go = React.useCallback(
    (d: number) => {
      if (!Q.length) return
      const n = Q[(idx + d + Q.length) % Q.length]
      router.push(base + "?ref=" + encodeURIComponent(n.ref))
    },
    [Q, idx, base, router]
  )

  const markApplied = React.useCallback(async () => {
    if (!current || !jobs || applyingRef.current) return
    applyingRef.current = true
    try {
      if (!(await confirmDuplicates(current, jobs))) return
      await api("/api/jobs/" + encodeURIComponent(current.ref), { method: "PATCH", body: { status: "Applied" } })
      toast("Applied ✓ " + current.company)
      // Like the original UI: go to the top of the queue (the best remaining role); when the queue is
      // now empty, go to the dashboard.
      await refreshAll()
      const [fresh, freshPolicy] = await Promise.all([
        api<Job[]>("/api/jobs", { quiet: true }).catch(() => jobs),
        api<typeof policy>("/api/company-policy", { quiet: true }).catch(() => policy),
      ])
      const rest = (stretch ? stretchApplyQueue(fresh) : toApplyQueue(fresh, freshPolicy)).filter(
        (x) => x.ref !== current.ref && matchesTriage(x, triage) && jobMatches(x, q)
      )
      const next = rest[0]
      router.push(next ? base + "?ref=" + encodeURIComponent(next.ref) : "/")
    } finally {
      applyingRef.current = false
    }
  }, [current, jobs, stretch, policy, triage, q, base, router])

  const pausedN = stats?.paused_to_apply ?? policy?.paused_to_apply ?? 0
  const stretchN = stats?.stretch_to_apply ?? 0
  const filtered = Boolean(q || triage !== "all")
  const count = `${filtered ? `${Q.length} of ${all.length}` : all.length} ${stretch ? "stretch" : "in queue"}${
    !stretch && pausedN ? ` · ${pausedN} paused` : ""
  }${!stretch && stretchN ? ` · ${stretchN} stretch` : ""}`

  const queueN = jobs ? toApplyQueue(jobs, policy).length : 0
  const stretchCount = jobs ? stretchApplyQueue(jobs).length : 0
  const segs = Math.min(Q.length, 12)
  const searchBar = (
    <div className="mb-5 flex flex-col gap-3">
      <div className="flex flex-wrap items-center gap-3">
        <nav aria-label="Queues" className="flex rounded-lg border bg-card p-0.5 font-mono text-[13px]">
          {(
            [
              ["/queue", "apply queue", queueN, !stretch],
              ["/stretch", "stretch", stretchCount, stretch],
            ] as const
          ).map(([href, label, n, on]) => (
            <Link
              key={href}
              href={href}
              aria-current={on ? "page" : undefined}
              className={cn(
                "flex h-8 items-center gap-2 rounded-md px-3",
                on ? "bg-primary font-semibold text-primary-foreground" : "text-muted-foreground hover:text-foreground"
              )}
            >
              {label} <span className={on ? "opacity-70" : ""}>{n}</span>
            </Link>
          ))}
        </nav>
        <div role="group" aria-label="Autofill filter" className="flex flex-wrap rounded-lg border bg-card p-0.5 font-mono text-xs">
          {(
            [
              ["all", "All", counts.all, false],
              ["auto_ready", "Auto-ready", counts.auto_ready, false],
              ["needs_prep", "Needs prep", counts.needs_prep, false],
              ["hand_fill", "Hand fill", counts.hand_fill, true],
            ] as const
          ).map(([key, label, n, warn]) => {
            const on = triage === key
            return (
              <button
                key={key}
                type="button"
                aria-pressed={on}
                onClick={() => setTriage(key)}
                className={cn(
                  "flex h-8 items-center gap-1.5 rounded-md px-2.5 transition-colors",
                  on
                    ? warn
                      ? "bg-destructive/90 font-semibold text-destructive-foreground"
                      : "bg-accent font-semibold text-foreground"
                    : warn && n > 0
                      ? "text-destructive hover:bg-destructive/10"
                      : "text-muted-foreground hover:text-foreground"
                )}
              >
                {label} <span className="opacity-75">{n}</span>
              </button>
            )
          })}
        </div>
        {!!segs && (
          <div className="flex items-center gap-1.5" aria-label={`Role ${idx + 1} of ${Q.length}`}>
            {Array.from({ length: segs }, (_, i) => (
              <span
                key={i}
                className={cn(
                  "h-1.5 w-6 rounded-full",
                  i === Math.min(idx, segs - 1) ? "bg-mint shadow-[0_0_8px_var(--mint)]" : i < idx ? "bg-chart-2" : "bg-input"
                )}
              />
            ))}
            <span className="ml-1.5 font-mono text-xs text-muted-foreground">
              {idx + 1}/{Q.length}
              {Q.length > 1 ? ` · ~${(Q.length - idx) * 4} min` : ""}
            </span>
          </div>
        )}
        <div className="ml-auto flex min-w-60 flex-1 items-center gap-3 sm:max-w-sm">
          <Input
            type="search"
            aria-label={stretch ? "Search stretch roles" : "Search the apply queue"}
            placeholder={stretch ? "search stretch…" : "search the queue…"}
            className="h-9 font-mono text-[13px]"
            autoComplete="off"
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={(e) => e.key === "Escape" && (e.preventDefault(), setQ(""))}
          />
        </div>
      </div>
      {jobs && (filtered || (!stretch && pausedN > 0)) && <p className="font-mono text-xs text-muted-foreground">{count}</p>}
    </div>
  )

  if (jobsError) {
    return (
      <Alert variant="destructive">
        <AlertDescription>
          Could not load the job queue ({jobsError.message || "server unreachable"}). Check that NixNet Job Command is running and refresh.
        </AlertDescription>
      </Alert>
    )
  }
  if (!jobs) return <Skeleton className="h-96 w-full" />

  let body: React.ReactNode
  if (!all.length || !Q.length) {
    const title = !all.length
      ? stretch
        ? "No stretch roles"
        : pausedN
          ? "Queue paused"
          : "Queue cleared"
      : triage !== "all" && !q
        ? `No roles in "${triage.replace("_", " ")}"`
        : `No matches in the ${stretch ? "stretch" : "apply"} queue`
    const desc = !all.length
      ? stretch
        ? "No To apply roles are in Stretch. Weak-fit roles land here so you can still apply, and you can move any role between Stretch and the main queue from its job page."
        : pausedN
          ? `${pausedN} To apply role${pausedN === 1 ? " is" : "s are"} paused by a company skip or apply limit. They are not closed and will return to the queue when the skip or limit lifts.`
          : "Every tracked role is applied or closed. Add a new role when you are ready for fresh leads."
      : triage !== "all"
        ? "Switch the autofill filter back to All or clear the search."
        : "Press Esc to clear the search."
    body = (
      <Card>
        <Empty>
          <EmptyHeader>
            <EmptyTitle>
              <h1 id="pageTop" tabIndex={-1} className="text-xl font-bold">
                {title}
              </h1>
            </EmptyTitle>
            <EmptyDescription>{desc}</EmptyDescription>
          </EmptyHeader>
          {triage !== "all" && (
            <div className="flex flex-wrap justify-center gap-2">
              <Button variant="outline" onClick={() => setTriage("all")}>
                Show all roles
              </Button>
            </div>
          )}
          {!q && triage === "all" && (
            <div className="flex flex-wrap justify-center gap-2">
              <Button onClick={() => openAddJob()}>Add a role</Button>
              <Button asChild variant="outline">
                <Link href={stretch ? "/queue" : "/"}>{stretch ? "Back to the apply queue" : "Back to today"}</Link>
              </Button>
            </div>
          )}
        </Empty>
      </Card>
    )
  } else if (jobError) {
    body = (
      <Alert variant="destructive">
        <AlertDescription>Could not load {current.ref}: {jobError.message || "server error"}.</AlertDescription>
      </Alert>
    )
  } else if (!job || job.ref !== current.ref) {
    body = <Skeleton className="h-96 w-full" />
  } else {
    body = (
      <QueueJob
        key={job.ref}
        job={job}
        position={idx + 1}
        total={Q.length}
        stretch={stretch}
        go={go}
        markApplied={markApplied}
      />
    )
  }

  return (
    <>
      {searchBar}
      <OutsideMatches jobs={jobs} q={q} inList={all} stretch={stretch} />
      <PolicyBanners />
      {body}
    </>
  )
}

export function ApplyQueue({ stretch = false }: { stretch?: boolean }) {
  return (
    <React.Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <Queue stretch={stretch} />
    </React.Suspense>
  )
}
