"use client"

// Today: one obvious next step (the best role in the queue), how today is going, and what needs you.
import * as React from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"

import { openAddJob } from "@/components/add-job"
import { typingOrDialog } from "@/components/app-shell"
import { openCommandBar } from "@/components/command-bar"
import { PolicyBanners } from "@/components/company-actions"
import { Ref } from "@/components/job-bits"
import { caItems } from "@/components/job-sections"
import { SetupChecklist } from "@/components/setup-checklist"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Skeleton } from "@/components/ui/skeleton"
import { display, MOVING, safeUrl, STATUSES, useJob, useJobs, usePolicy, useStats, type Stats } from "@/lib/api"
import { isHot, jobHref, toApplyQueue } from "@/lib/jobs"
import type { Job } from "@/lib/types"
import { cn } from "@/lib/utils"

function greeting() {
  const h = new Date().getHours()
  return h < 5 ? "Late one" : h < 12 ? "Morning" : h < 18 ? "Afternoon" : "Evening"
}

// "████████░░" for a 0–100 fit score.
const fitBar = (n?: number | null) => {
  const f = Math.max(0, Math.min(10, Math.round((n ?? 0) / 10)))
  return "█".repeat(f) + "░".repeat(10 - f)
}

function Panel({ title, children, action, className }: { title: React.ReactNode; children: React.ReactNode; action?: React.ReactNode; className?: string }) {
  return (
    <section className={cn("rounded-xl border bg-card p-5", className)}>
      <div className="mb-3.5 flex items-baseline gap-2">
        <h2 className="label-mono">{title}</h2>
        {action && <div className="ml-auto font-mono text-xs">{action}</div>}
      </div>
      {children}
    </section>
  )
}

/* ---------- Up next ---------- */
function UpNext({ queue, stretchN, pausedN }: { queue: Job[]; stretchN: number; pausedN: number }) {
  const { data: stats } = useStats()
  const first = queue[0]
  const { data: job } = useJob(first?.ref ?? null)
  const d = display(stats)

  if (!first)
    return (
      <section className="flex flex-col items-start gap-4 rounded-xl border bg-card p-6">
        <p className="label-mono">up next</p>
        <h2 className="text-2xl font-semibold">{pausedN ? "The queue is paused" : "The queue is clear"}</h2>
        <p className="max-w-xl text-muted-foreground">
          {pausedN
            ? `${pausedN} role${pausedN === 1 ? " is" : "s are"} waiting on a company skip or apply limit. They come back on their own.`
            : "Every role you're tracking is applied or closed. Add fresh roles to keep the streak going."}
        </p>
        <div className="flex flex-wrap gap-2">
          <Button onClick={() => openAddJob()}>Add a role</Button>
          {!!stretchN && (
            <Button asChild variant="outline">
              <Link href="/stretch">Work the Stretch queue ({stretchN})</Link>
            </Button>
          )}
        </div>
      </section>
    )

  const answers = job ? job.answers?.length || caItems(job.custom_answers).length : 0
  const contacts = job?.who_contacts?.length ?? 0
  const ready = job?.ref === first.ref
  const checks: [boolean, string][] = ready
    ? [
        [answers > 0, answers ? `${answers} answer${answers === 1 ? "" : "s"} drafted` : "no answers drafted yet"],
        [true, `identity: ${job.onepassword_identity || d.legalName}`],
        [true, `${job.resume_version || d.defaultResume} ready`],
        [contacts > 0, contacts ? `${contacts} contact${contacts === 1 ? "" : "s"} found` : "no contacts found yet"],
      ]
    : []

  return (
    <section className="flex flex-col overflow-hidden rounded-xl border bg-card">
      <div className="flex flex-wrap items-center gap-2.5 border-b px-5 py-3 font-mono text-xs text-muted-foreground">
        <span className="size-2 rounded-full bg-mint shadow-[0_0_10px_var(--mint)]" aria-hidden="true" />
        <span className="text-mint">up next</span>
        <span aria-hidden="true">·</span>
        <span>{first.ref}</span>
        <span aria-hidden="true">·</span>
        <span>1 of {queue.length} in queue</span>
        {isHot(first) && (
          <Badge variant="destructive" className="ml-auto">
            HOT{first.due_label || first.due_at ? ` · ${first.due_label || first.due_at}` : ""}
          </Badge>
        )}
      </div>
      <div className="flex flex-col gap-4 p-5 md:p-6">
        <div className="flex items-start gap-4">
          <div className="min-w-0 flex-1">
            <h2 className="text-3xl font-bold md:text-4xl">
              <Link href={jobHref(first.ref)} className="hover:text-mint">
                {first.company}
              </Link>
            </h2>
            <p className="mt-1 text-lg text-foreground/85">
              {first.role}
              <span className="text-muted-foreground">
                {[first.location, first.comp].filter(Boolean).map((x) => " · " + x)}
              </span>
            </p>
          </div>
          {first.fit_score != null && (
            <div className="text-right font-mono">
              <div className="glow text-4xl leading-none font-bold text-mint">{first.fit_score}</div>
              <div className="mt-1 text-[11px] text-muted-foreground">FIT{first.tier ? ` · TIER ${first.tier}` : ""}</div>
            </div>
          )}
        </div>
        {ready ? (
          <ul className="grid gap-x-6 gap-y-1.5 font-mono text-[13px] sm:grid-cols-2" aria-label="Ready to apply">
            {checks.map(([ok, text]) => (
              <li key={text}>
                <span className={ok ? "text-mint" : "text-warning"} aria-hidden="true">
                  {ok ? "[✓]" : "[ ]"}
                </span>{" "}
                <span className={ok ? "" : "text-muted-foreground"}>{text}</span>
              </li>
            ))}
          </ul>
        ) : (
          <Skeleton className="h-10 w-full" />
        )}
        {first.ats && <p className="text-sm text-muted-foreground">It&apos;s on {first.ats}.</p>}
        <div className="flex flex-wrap gap-2">
          <Button asChild size="lg">
            <Link href={"/queue?ref=" + encodeURIComponent(first.ref)}>Apply to {first.company}</Link>
          </Button>
          <Button asChild size="lg" variant="outline">
            <a href={safeUrl(first.apply_url || first.posting_url)} target="_blank" rel="noopener noreferrer">
              Open posting ↗
            </a>
          </Button>
        </div>
      </div>
      {queue.length > 1 && (
        <ul className="mt-auto border-t font-mono text-[13px]">
          {queue.slice(1, 5).map((j) => (
            <li key={j.ref} className="border-b last:border-b-0">
              <Link href={jobHref(j.ref)} className="flex items-center gap-3 px-5 py-2.5 hover:bg-accent/50">
                <Ref>{j.ref}</Ref>
                <span className="truncate font-sans font-medium">{j.company}</span>
                <span className="hidden truncate font-sans text-muted-foreground sm:inline">{j.role}</span>
                <span className="ml-auto shrink-0 text-chart-2" aria-label={`fit ${j.fit_score ?? "unknown"}`}>
                  {j.fit_score ?? "--"} <span aria-hidden="true">{fitBar(j.fit_score)}</span>
                </span>
              </Link>
            </li>
          ))}
          {queue.length > 5 && (
            <li className="px-5 py-2.5 text-muted-foreground">
              <Link href="/queue" className="hover:text-mint">
                +{queue.length - 5} more in the queue →
              </Link>
            </li>
          )}
        </ul>
      )}
    </section>
  )
}

/* ---------- streak as hexagons ---------- */
const HEX_FILL = ["#121a18", "#0c9793", "#17a07e", "#52ca9a", "#7ff9bc"]
function Streak({ s }: { s: Stats }) {
  const days: { date: string; n: number }[] = []
  for (let i = 13; i >= 0; i--) {
    const d = new Date()
    d.setDate(d.getDate() - i)
    const k = d.toLocaleDateString("en-CA")
    days.push({ date: k, n: s.per_day[k] || 0 })
  }
  const goal = Math.max(1, s.goal)
  const level = (n: number) => (n <= 0 ? 0 : n >= goal ? 4 : Math.min(3, 1 + Math.floor((n / goal) * 3)))
  const best = Math.max(0, ...Object.values(s.per_day))
  return (
    <Panel
      title="streak"
      action={
        <span className="text-muted-foreground">
          <b className="text-mint">
            {s.streak} day{s.streak === 1 ? "" : "s"}
          </b>{" "}
          · best day {best}
        </span>
      }
    >
      <ol className="grid grid-cols-[repeat(14,minmax(0,1fr))] gap-1" aria-label="Applications over the last 14 days">
        {days.map((d, i) => {
          const lv = level(d.n)
          const today = i === days.length - 1
          return (
            <li key={d.date} title={`${d.date}: ${d.n}`}>
              <svg viewBox="0 0 26 30" className="h-auto w-full max-w-7" role="img" aria-label={`${d.date}: ${d.n} applied`}>
                <polygon
                  points="13,1 25,8 25,22 13,29 1,22 1,8"
                  fill={HEX_FILL[lv]}
                  stroke={today ? "#b6ffd9" : lv ? "none" : "#1f2b28"}
                  strokeWidth={today ? 1.5 : 1}
                />
              </svg>
            </li>
          )
        })}
      </ol>
      <p className="mt-2.5 flex items-center justify-between font-mono text-[11px] text-muted-foreground">
        <span>last 14 days · brighter = closer to goal</span>
        <Link href="/progress" className="text-mint hover:underline">
          progress →
        </Link>
      </p>
    </Panel>
  )
}

/* ---------- needs you ---------- */
function NeedsYou({ s, jobs }: { s: Stats; jobs: Job[] }) {
  const handFill = jobs.filter((j) => j.status === "To apply" && (j.hand_fill_needed || j.fill_mode === "hand_fill"))
  const items = [
    ...handFill.map((j) => ({
      key: "h" + j.ref,
      tag: "HAND",
      tone: "text-destructive border-destructive/50",
      ref: j.ref,
      company: j.company,
      text: j.next_action || "autofill flagged — hand fill needed",
    })),
    ...s.upcoming.map((u) => ({ key: "i" + u.ref + u.at, tag: "INT", tone: "text-info border-info/40", ref: u.ref, company: u.company, text: new Date(u.at).toLocaleString(undefined, { weekday: "short", day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" }) })),
    ...s.followups.map((u) => ({ key: "f" + u.ref, tag: "F/U", tone: "text-warning border-warning/40", ref: u.ref, company: u.company, text: [u.next_action || "follow up", u.at].filter(Boolean).join(" · ") })),
    ...s.stale.map((u) => ({ key: "s" + u.ref, tag: "STALE", tone: "text-muted-foreground border-input", ref: u.ref, company: u.company, text: `applied ${u.date_applied}, no reply` })),
  ]
  return (
    <Panel title={<>needs you {!!items.length && <span className="text-foreground">{items.length}</span>}</>}>
      {items.length ? (
        <ul className="flex flex-col gap-2.5">
          {items.slice(0, 8).map((it) => (
            <li key={it.key}>
              <Link href={jobHref(it.ref)} className="flex items-center gap-3 hover:text-mint">
                <span className={cn("w-12 shrink-0 rounded border px-1 text-center font-mono text-[10px]", it.tone)}>{it.tag}</span>
                <span className="min-w-0 truncate">
                  <b>{it.company}</b> <span className="text-muted-foreground">{it.text}</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      ) : (
        <p className="text-sm text-muted-foreground">Nothing waiting on you. Interviews, hand-fill flags, and follow-ups show up here.</p>
      )}
    </Panel>
  )
}

function Pipeline({ s }: { s: Stats }) {
  const moving = STATUSES.filter((st) => MOVING.includes(st)).reduce((n, st) => n + (s.by_status[st] || 0), 0)
  const steps: [number, string, boolean?][] = [
    [s.total, "tracked"],
    [s.applied_all_time ?? 0, "applied"],
    [moving, "moving", true],
    [s.by_status["Offer"] || 0, "offers"],
  ]
  return (
    <Panel
      title="pipeline"
      action={
        <Link href="/jobs" className="text-mint hover:underline">
          open →
        </Link>
      }
    >
      <p className="flex flex-wrap items-baseline gap-x-2 gap-y-1 font-mono text-[13px]">
        {steps.map(([n, label, hi], i) => (
          <React.Fragment key={label}>
            {i > 0 && (
              <span className="text-input" aria-hidden="true">
                →
              </span>
            )}
            <span>
              <b className={cn("text-xl", hi && n ? "text-mint" : "text-foreground")}>{n}</b> <span className="text-muted-foreground">{label}</span>
            </span>
          </React.Fragment>
        ))}
      </p>
    </Panel>
  )
}

function Today({ s }: { s: Stats }) {
  const router = useRouter()
  const { data: jobs } = useJobs()
  const { data: policy } = usePolicy()
  const d = display(s)
  const queue = toApplyQueue(jobs ?? [], policy)
  const stretchN = s.stretch_to_apply || 0
  const pausedN = s.paused_to_apply || 0
  const left = Math.max(0, s.goal - s.applied_today)
  const user = (d.firstName || "you").toLowerCase().replace(/[^a-z0-9]+/g, "")

  // ⏎ starts the apply session.
  React.useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Enter" || typingOrDialog(e) || !queue.length) return
      if ((e.target as HTMLElement).closest("a,button")) return
      e.preventDefault()
      router.push("/queue")
    }
    document.addEventListener("keydown", onKey)
    return () => document.removeEventListener("keydown", onKey)
  }, [router, queue.length])

  return (
    <div className="flex flex-col gap-5">
      <div className="flex flex-wrap items-end gap-6">
        <div className="min-w-0 flex-1 basis-[28rem]">
          <p className="mb-2 font-mono text-[13px] text-muted-foreground" aria-hidden="true">
            {user}@job-command <span className="text-chart-2">~</span> $ today<span className="cursor-blink text-mint" />
          </p>
          <h1 id="pageTop" tabIndex={-1} className="text-4xl leading-[1.05] font-semibold md:text-5xl">
            {greeting()}, {d.firstName}.{" "}
            {left === 0 ? (
              <span className="glow text-mint">Goal hit.</span>
            ) : queue.length ? (
              <>
                <span className="glow text-mint">{left} more</span> and you&apos;ve hit today&apos;s goal.
              </>
            ) : (
              <span className="text-muted-foreground">Time to find some roles.</span>
            )}
          </h1>
        </div>
        {queue.length > 0 && (
          <Button asChild size="lg" className="h-14 gap-3 px-5 text-base glow-box">
            <Link href="/queue">
              Start apply session
              <span className="rounded bg-primary-foreground/15 px-1.5 font-mono text-xs" aria-hidden="true">
                ⏎
              </span>
            </Link>
          </Button>
        )}
      </div>

      <button
        type="button"
        onClick={() => openCommandBar()}
        className="flex h-12 w-full items-center gap-3 rounded-xl border border-input bg-card px-4 text-left font-mono text-sm text-muted-foreground transition-colors hover:border-mint/40"
      >
        <span className="font-bold text-mint" aria-hidden="true">
          &gt;
        </span>
        <span className="flex-1 truncate">paste a job link, or type a command: add · goal 6 · stretch · a company name</span>
        <span className="rounded border border-input px-1.5 text-[11px]">⌘K</span>
      </button>

      <SetupChecklist where="today" />
      <PolicyBanners />

      <div className="grid grid-cols-[minmax(0,1fr)] gap-5 lg:grid-cols-[minmax(0,1.65fr)_minmax(0,1fr)]">
        <div className="flex flex-col gap-3">
          <UpNext queue={queue} stretchN={stretchN} pausedN={pausedN} />
          <p className="flex flex-wrap gap-x-4 gap-y-1 font-mono text-xs text-muted-foreground">
            <span>{queue.length} in queue</span>
            {!!stretchN && (
              <Link href="/stretch" className="hover:text-mint">
                {stretchN} in stretch →
              </Link>
            )}
            {!!pausedN && <span>{pausedN} paused by a skip or limit</span>}
            {!!s.hand_fill_needed && (
              <Link href="/queue" className="text-destructive hover:underline">
                {s.hand_fill_needed} need hand fill →
              </Link>
            )}
          </p>
        </div>
        <div className="flex flex-col gap-5">
          <Streak s={s} />
          <NeedsYou s={s} jobs={jobs ?? []} />
          <Pipeline s={s} />
        </div>
      </div>
    </div>
  )
}

export default function Page() {
  const { data, error } = useStats()
  if (error)
    return (
      <div className="rounded-xl border border-destructive/40 bg-card p-6 font-mono text-sm">
        <p className="text-destructive">✗ can&apos;t reach the server</p>
        <p className="mt-2 text-muted-foreground">{error.message}. Is `make run` still going?</p>
      </div>
    )
  if (!data) return <Skeleton className="h-96 w-full" />
  return <Today s={data} />
}
