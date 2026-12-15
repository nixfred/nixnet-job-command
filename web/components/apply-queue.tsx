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
import { caItems, confirmDuplicates, CustomAnswersCard, DueCallout, DuplicateBanner, patchJob, StretchReason, WhoToContact } from "@/components/job-sections"
import { TailoredResumeCard } from "@/components/tailored-resume"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Button } from "@/components/ui/button"
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "@/components/ui/empty"
import { Input } from "@/components/ui/input"
import { Kbd } from "@/components/ui/kbd"
import { Skeleton } from "@/components/ui/skeleton"
import { api, display, firstSafeUrl, hasAutofillExtension, launchExtensionApply, refreshAll, useJob, useJobs, usePolicy, useQueueTriage, useStats } from "@/lib/api"
import { companyState, isPaused, jobHref, jobMatches, outsideMatches, stretchApplyQueue, toApplyQueue, truthy } from "@/lib/jobs"
import type { Job, JobDetail } from "@/lib/types"
import { cn } from "@/lib/utils"

// Each queue keeps its search and blocker triage filter while you move around the app.
type TriageFilter = "all" | "ready" | "missing_fact" | "consent_waiting" | "login_1password" | "captcha" | "hand_fill" | "needs_prep" | "closed"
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
  const applyUrl = firstSafeUrl(job.apply_url, job.posting_url)
  const identity = job.onepassword_identity || d.legalName
  const co = companyState(policy, job.company)

  const [done, setDone] = React.useState<number[]>(() => ticks[job.ref] ?? [])
  const [copied, setCopied] = React.useState<number[]>(() => copiedAnswers[job.ref] ?? [])
  const doneRef = React.useRef(done)
  const copiedRef = React.useRef(copied)
  React.useEffect(() => {
    doneRef.current = done
    ticks[job.ref] = done
  }, [done, job.ref])
  React.useEffect(() => {
    copiedRef.current = copied
    copiedAnswers[job.ref] = copied
  }, [copied, job.ref])

  const tick = React.useCallback((i: number, on?: boolean) => {
    const cur = doneRef.current
    const has = cur.includes(i)
    const want = on ?? !has
    const next = want ? (has ? cur : [...cur, i]) : cur.filter((x) => x !== i)
    doneRef.current = next
    setDone(next)
  }, [])
  const markCopied = React.useCallback(
    (i: number) => {
      const cur = copiedRef.current
      if (cur.includes(i)) return
      const next = [...cur, i]
      copiedRef.current = next
      setCopied(next)
      if (next.length >= answers.length) tick(2, true)
    },
    [answers.length, tick]
  )

  const openForm = React.useCallback(() => {
    if (applyUrl === "#") return
    window.open(applyUrl, "_blank", "noopener,noreferrer")
    tick(0, true)
  }, [applyUrl, tick])

  const saveFormAnswer = React.useCallback(
    async (i: number, text: string) => {
      const next = formAnswers.map((a) => ({ ...a }))
      next[i] = { ...next[i], a: text, edited: true }
      try {
        await patchJob(job.ref, { answers: next }, "Answer saved")
      } catch {}
    },
    [formAnswers, job.ref]
  )

  const approveFormAnswer = React.useCallback(
    async (i: number, liveText: string) => {
      try {
        await api(`/api/jobs/${encodeURIComponent(job.ref)}/answers/approve`, {
          method: "POST",
          body: { index: i, a: liveText },
        })
        toast.success("Approved answer for autofill")
        await refreshAll()
      } catch {}
    },
    [job.ref]
  )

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
      {/* left: the role and the steps (in-place scroll on shorter screens so controls never clip behind StatusLine) */}
      <section className="flex flex-col gap-4 lg:sticky lg:top-20 lg:max-h-[calc(100vh-6.5rem)] lg:overflow-y-auto lg:pr-1">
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
            {formAnswers.map((a, i) => {
              const gNote = a.grounding_issues?.length ? a.grounding_issues.join(" · ") : a.review_note || a.note
              return (
                <AnswerCard
                  key={i}
                  question={
                    <>
                      <span className="mr-1.5 font-mono text-xs text-muted-foreground">{i + 1}</span>
                      {a.q}
                    </>
                  }
                  answer={a.a}
                  needsReview={truthy(a.needs_review)}
                  note={gNote}
                  onSave={(t) => saveFormAnswer(i, t)}
                  onApprove={(liveText) => approveFormAnswer(i, liveText)}
                  copied={copied.includes(i)}
                  copyProps={{ onCopied: () => markCopied(i) }}
                />
              )
            })}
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
  const { data: triageData } = useQueueTriage()
  const mode = stretch ? "stretch" : "queue"
  const base = "/" + mode
  const [q, setQState] = React.useState(queries[mode])
  const [triage, setTriageState] = React.useState<TriageFilter>(triages[mode])
  const [filterRef, setFilterRef] = React.useState<string | null>(null)
  const [sharedFactsMode, setSharedFactsMode] = React.useState<"auto" | "open" | "closed">("auto")
  const [sharedAns, setSharedAns] = React.useState<Record<string, string>>({})
  const [savingFact, setSavingFact] = React.useState<string | null>(null)
  const [batchStatus, setBatchStatus] = React.useState<string | null>(null)
  const applyingRef = React.useRef(false)
  const batchRef = React.useRef(false)
  const mountedRef = React.useRef(true)
  React.useEffect(() => {
    mountedRef.current = true
    return () => {
      mountedRef.current = false
    }
  }, [])
  React.useEffect(() => {
    queries[mode] = q
    triages[mode] = triage
  }, [mode, q, triage])
  const setQ = (v: string) => {
    setQState(v)
    setFilterRef(refArg)
  }
  const setTriage = (v: TriageFilter) => {
    setTriageState(v)
    setFilterRef(refArg)
    setSharedFactsMode("auto")
  }

  const all = React.useMemo(
    () => (jobs ? (stretch ? stretchApplyQueue(jobs) : toApplyQueue(jobs, policy)) : []),
    [jobs, stretch, policy]
  )
  const matchesTriage = React.useCallback((j: Job, f: TriageFilter) => {
    if (f === "all") return true
    const tags = j.blocker_tags || []
    if (f === "ready") return tags.includes("ready")
    if (f === "missing_fact") return tags.includes("missing_fact") || (j.missing_facts_count ?? 0) > 0 || (j.pending_ai_reviews ?? 0) > 0
    if (f === "consent_waiting") return tags.includes("consent_waiting") || Boolean(j.has_consent_gates)
    if (f === "login_1password") return tags.includes("login_1password") || Boolean(j.needs_login)
    if (f === "captcha") return tags.includes("captcha") || Boolean(j.has_bot_gate)
    if (f === "hand_fill") return Boolean(j.hand_fill_needed || j.fill_mode === "hand_fill")
    if (f === "closed") return tags.includes("closed") || j.status === "Closed"
    return (j.fill_mode || "needs_prep") === "needs_prep"
  }, [])
  const counts = React.useMemo(() => {
    const c = { all: all.length, ready: 0, missing_fact: 0, consent_waiting: 0, login_1password: 0, captcha: 0, hand_fill: 0, needs_prep: 0, closed: 0 }
    for (const j of all) {
      if (matchesTriage(j, "ready")) c.ready++
      if (matchesTriage(j, "missing_fact")) c.missing_fact++
      if (matchesTriage(j, "consent_waiting")) c.consent_waiting++
      if (matchesTriage(j, "login_1password")) c.login_1password++
      if (matchesTriage(j, "captcha")) c.captcha++
      if (matchesTriage(j, "hand_fill")) c.hand_fill++
      if (matchesTriage(j, "needs_prep")) c.needs_prep++
      if (matchesTriage(j, "closed")) c.closed++
    }
    return c
  }, [all, matchesTriage])

  const rawQ = all.filter((j) => matchesTriage(j, triage) && jobMatches(j, q))
  // If user navigated straight to /queue?ref=J-xxx while a stale filter from another visit hides it, show the requested role cleanly.
  const bypassForRef = Boolean(refArg && filterRef !== refArg && all.some((j) => j.ref === refArg) && !rawQ.some((j) => j.ref === refArg))
  const Q = bypassForRef ? all : rawQ

  const batchPrepTop = async (n = 5) => {
    if (batchRef.current) return
    const candidates = all
      .filter(
        (j) =>
          (matchesTriage(j, "needs_prep") || !j.has_tailored_cv) &&
          !matchesTriage(j, "hand_fill") &&
          !matchesTriage(j, "closed")
      )
      .slice(0, n)
    if (!candidates.length) {
      toast("Top queued roles are already prepared!")
      return
    }
    batchRef.current = true
    let ready = 0
    let needFact = 0
    let login = 0
    let hand = 0
    let closed = 0
    let failed = 0
    try {
      for (let i = 0; i < candidates.length; i++) {
        if (!mountedRef.current) return
        const target = candidates[i]
        setBatchStatus(`Prepping ${i + 1}/${candidates.length}: ${target.company} (${target.ref})…`)
        try {
          const r = await api<{
            ok?: boolean
            live?: boolean
            packet?: { fill_mode?: string; hand_fill_needed?: boolean; missing_facts?: unknown[]; blocker_tags?: string[] }
          }>(`/api/jobs/${encodeURIComponent(target.ref)}/prepare`, {
            method: "POST",
            body: { crawl: true, tailor: true, cover_letter: true, render_pdf: true, ai_answers: true, reveal: false },
            quiet: true,
          })
          const tags = r.packet?.blocker_tags ?? []
          if (r.live === false || tags.includes("closed")) closed++
          else if (r.ok === false) failed++
          else if (r.packet?.hand_fill_needed || tags.includes("hand_fill")) hand++
          else if (tags.includes("login_1password")) login++
          else if (tags.includes("missing_fact") || (r.packet?.missing_facts?.length ?? 0) > 0) needFact++
          else if (tags.includes("ready")) ready++
          else hand++
        } catch {
          failed++
        }
      }
      await refreshAll()
      if (!mountedRef.current) return
      const parts = [
        `${ready} ready`,
        `${needFact} need a fact`,
        `${login} login`,
        `${hand} hand fill`,
        ...(closed ? [`${closed} closed`] : []),
        ...(failed ? [`${failed} failed`] : []),
      ]
      const msg = `Batch prep done: ${parts.join(", ")}`
      if (failed > 0) toast.warning(msg)
      else toast.success(msg)
    } finally {
      batchRef.current = false
      if (mountedRef.current) setBatchStatus(null)
    }
  }

  const openNextReadyOneTab = async () => {
    const byRef = new Map(all.map((j) => [j.ref, j]))
    let picked: { ref: string; company: string; url: string } | null = null
    for (const nr of triageData?.next_ready ?? []) {
      const inAll = byRef.get(nr.ref)
      if (!inAll) continue
      const u = firstSafeUrl(nr.apply_url, nr.posting_url, inAll.apply_url, inAll.posting_url)
      if (u !== "#") {
        picked = { ref: nr.ref, company: nr.company || inAll.company, url: u }
        break
      }
    }
    if (!picked) {
      const fb = all.find((j) => matchesTriage(j, "ready") && firstSafeUrl(j.apply_url, j.posting_url) !== "#")
      if (fb) picked = { ref: fb.ref, company: fb.company, url: firstSafeUrl(fb.apply_url, fb.posting_url) }
    }
    if (!picked) {
      toast("No auto-ready role yet — run Batch prep 5 first.")
      return
    }
    if (hasAutofillExtension()) {
      const res = await launchExtensionApply({ ref: picked.ref, applyUrl: picked.url, prepareFirst: false, singleTab: true })
      if (res.ok) {
        toast.success(`Opened 1 review tab: ${picked.ref} (${picked.company})`)
        return
      }
      if (res.activeTabExists) {
        toast.warning(res.error || `Review tab for ${res.activeRef || "current role"} is still open — focused it.`)
        return
      }
      toast.warning(`Extension handoff failed (${res.error || "timeout"}); opening tab directly.`)
    }
    window.open(picked.url, "_blank", "noopener,noreferrer")
    toast(`Opened ${picked.ref} (${picked.company})`)
  }

  const saveSharedFact = async (label: string, val: string) => {
    const clean = val.trim()
    if (!clean || savingFact) return
    setSavingFact(label)
    try {
      await api("/api/profile/facts", { method: "POST", body: { q: label, a: clean } })
      setSharedAns((cur) => ({ ...cur, [label]: "" }))
      toast.success("Saved fact — cleared across all matching roles")
      await refreshAll()
    } catch {
    } finally {
      if (mountedRef.current) setSavingFact(null)
    }
  }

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
      await refreshAll()
      const [fresh, freshPolicy] = await Promise.all([
        api<Job[]>("/api/jobs", { quiet: true }).catch(() => jobs),
        api<typeof policy>("/api/company-policy", { quiet: true }).catch(() => policy),
      ])
      const allRest = (stretch ? stretchApplyQueue(fresh) : toApplyQueue(fresh, freshPolicy)).filter((x) => x.ref !== current.ref)
      const rest = allRest.filter((x) => matchesTriage(x, triage) && jobMatches(x, q))
      if (!rest.length && allRest.length && (triage !== "all" || q)) {
        setTriageState("all")
        setQState("")
        router.push(base + "?ref=" + encodeURIComponent(allRest[0].ref))
        return
      }
      const next = rest[0]
      router.push(next ? base + "?ref=" + encodeURIComponent(next.ref) : "/")
    } catch {
    } finally {
      applyingRef.current = false
    }
  }, [current, jobs, stretch, policy, triage, q, base, router, matchesTriage])

  const pausedN = stats?.paused_to_apply ?? policy?.paused_to_apply ?? 0
  const stretchN = stats?.stretch_to_apply ?? 0
  const filtered = Boolean(q || triage !== "all")
  const count = `${filtered ? `${Q.length} of ${all.length}` : all.length} ${stretch ? "stretch" : "in queue"}${
    !stretch && pausedN ? ` · ${pausedN} paused` : ""
  }${!stretch && stretchN ? ` · ${stretchN} stretch` : ""}`

  const queueN = jobs ? toApplyQueue(jobs, policy).length : 0
  const stretchCount = jobs ? stretchApplyQueue(jobs).length : 0
  const showSharedPanel = sharedFactsMode === "open" || (sharedFactsMode === "auto" && triage === "missing_fact")
  const triageTabs: readonly (readonly [TriageFilter, string, number, boolean])[] = [
    ["all", "All", counts.all, false],
    ["ready", "Ready", counts.ready, false],
    ["missing_fact", "Missing / AI", counts.missing_fact, true],
    ["consent_waiting", "Consent", counts.consent_waiting, false],
    ["login_1password", "Login/1P", counts.login_1password, false],
    ["captcha", "CAPTCHA", counts.captcha, true],
    ["hand_fill", "Hand fill", counts.hand_fill, true],
    ["needs_prep", "Needs prep", counts.needs_prep, false],
    ...(counts.closed > 0 ? ([["closed", "Closed", counts.closed, true]] as const) : []),
  ]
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
        <div role="group" aria-label="Blocker triage filter" className="flex flex-wrap rounded-lg border bg-card p-0.5 font-mono text-xs">
          {triageTabs.map(([key, label, n, warn]) => {
            const on = triage === key
            return (
              <button
                key={key}
                type="button"
                aria-pressed={on}
                onClick={() => setTriage(key)}
                className={cn(
                  "flex h-8 items-center gap-1.5 rounded-md px-2 transition-colors",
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
        {!stretch && (
          <div className="flex flex-wrap items-center gap-1.5">
            <Button size="sm" variant="outline" disabled={!!batchStatus} onClick={() => batchPrepTop(5)}>
              {batchStatus || "Batch prep 5"}
            </Button>
            <Button size="sm" variant="secondary" disabled={!!batchStatus || counts.ready === 0} onClick={openNextReadyOneTab}>
              Open next ready ({counts.ready}) ↗
            </Button>
            {!!triageData?.shared_missing_facts?.length && (
              <Button
                size="sm"
                variant={showSharedPanel ? "default" : "outline"}
                onClick={() => setSharedFactsMode(showSharedPanel ? "closed" : "open")}
              >
                Resolve {triageData.shared_missing_facts.length} shared facts
              </Button>
            )}
          </div>
        )}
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
      {!stretch && showSharedPanel && !!triageData?.shared_missing_facts?.length && (
        <Card size="sm" className="border-warning/45 bg-warning/5">
          <CardHeader>
            <CardTitle className="text-sm text-warning">
              Shared missing screening facts ({triageData.shared_missing_facts.length}) — answer once to unblock every role
            </CardTitle>
            <CardAction>
              <Button size="xs" variant="ghost" onClick={() => setSharedFactsMode("closed")}>
                Hide
              </Button>
            </CardAction>
          </CardHeader>
          <CardContent className="max-h-56 overflow-y-auto flex flex-col gap-2 text-xs">
            {triageData.shared_missing_facts.slice(0, 12).map((mf) => (
              <div key={mf.label} className="flex flex-col gap-1 border-t border-warning/20 pt-1.5 first:border-t-0 first:pt-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="min-w-48 flex-1 font-medium text-foreground">
                    {mf.label}{" "}
                    <span className="font-mono text-warning">({mf.count} role{mf.count === 1 ? "" : "s"})</span>
                  </span>
                  <Input
                    aria-label={mf.label}
                    placeholder={mf.suggested ? `Suggested: ${mf.suggested}` : "Confirmed answer…"}
                    className="h-7 min-w-44 flex-1 text-xs"
                    value={sharedAns[mf.label] ?? mf.suggested ?? ""}
                    onChange={(e) => setSharedAns((cur) => ({ ...cur, [mf.label]: e.target.value }))}
                  />
                  <Button
                    size="xs"
                    variant="outline"
                    disabled={Boolean(savingFact) || !(sharedAns[mf.label] ?? mf.suggested ?? "").trim()}
                    onClick={() => saveSharedFact(mf.label, sharedAns[mf.label] ?? mf.suggested ?? "")}
                  >
                    {savingFact === mf.label ? "Saving…" : "Save once"}
                  </Button>
                </div>
                {!!mf.options?.length && (
                  <div className="flex flex-wrap gap-1">
                    {mf.options.slice(0, 8).map((opt) => (
                      <button
                        key={opt}
                        type="button"
                        disabled={Boolean(savingFact)}
                        onClick={() => saveSharedFact(mf.label, opt)}
                        className="rounded border border-border bg-card px-1.5 py-0.5 font-mono text-[11px] hover:border-mint hover:text-mint disabled:opacity-50"
                      >
                        {opt}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </CardContent>
        </Card>
      )}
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
      <Queue key={stretch ? "stretch" : "queue"} stretch={stretch} />
    </React.Suspense>
  )
}
