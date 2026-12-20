"use client"

import * as React from "react"
import Link from "next/link"
import { useRouter } from "next/navigation"
import useSWR from "swr"
import { toast } from "sonner"
import {
  ArrowUpRightIcon, CheckIcon, Clock3Icon, FilePenLineIcon, ListFilterIcon,
  LoaderCircleIcon, PauseIcon, PlayIcon, RadarIcon, SearchIcon, SquareIcon,
} from "lucide-react"

import { confirmDialog } from "@/components/dialogs"
import { Button } from "@/components/ui/button"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { api, fetcher, hasAutofillExtension, launchExtensionApply, refreshAll, safeHttpUrl, useJobs, usePolicy } from "@/lib/api"
import { toApplyQueue } from "@/lib/jobs"
import type { ApplicationPacket } from "@/lib/types"
import { cn } from "@/lib/utils"
import styles from "./pilot.module.css"

type Rules = {
  roles: string
  industries: string
  locations: string
  excluded: string
  boards: string
  focus: string
  instructions: string
  auto_boards: boolean
  queue: boolean
  remote_only: boolean
  allow_unknown_pay: boolean
  min_base: number
  min_score: number
  interval_hours: number
  daily_limit: number
}

const outcomes = {
  ready: "Ready", review: "Needs review", matched: "Match", errors: "Error", skipped: "Skipped", queued: "Needs prep",
}

type Result = {
  outcome: keyof typeof outcomes
  company: string
  role: string
  ref?: string | null
  location?: string
  posting?: string | null
  pay_max?: number | null
  reason: string
  score?: number | null
}

type Report = {
  id: string
  started: string
  kind: "preview" | "run" | "scheduled"
  status: string
  stage: string
  results: Result[]
  counts: Record<string, number>
  reasons: Record<string, number>
}

type Status = {
  mode: "paused" | "scheduled" | "stopped"
  settings: Rules
  active: Report | null
  history: Report[]
  cancel: boolean
  pending: string | null
  used: number
  next_run: number | null
  setup: string[]
  ai: boolean
  board_count: number
  board_batch: number
}

const endpoint = "/api/autopilot"
const panels = ["Targets", "Limits", "Sources", "Writing", "Results"] as const
type Panel = (typeof panels)[number]
type Action = "preview" | "start" | "pause" | "stop" | "run" | "save"

function stamp(date: string | number) {
  return new Date(date).toLocaleString(undefined, { month: "short", day: "numeric", hour: "numeric", minute: "2-digit" })
}

function label(r: Report) {
  return (r.kind === "preview" ? "Preview" : r.kind === "scheduled" ? "Scheduled" : "Run") + " · " + stamp(r.started)
}

function ResultLine({ row }: { row: Result }) {
  const posting = safeHttpUrl(row.posting)
  const details = [row.location, row.pay_max ? "Up to $" + row.pay_max.toLocaleString("en-US") : ""].filter(Boolean)
  const text = (
    <>
      <div className="min-w-0 flex-1">
        <div className="flex items-baseline gap-2">
          <b className="truncate text-sm">{row.company || "Autopilot"}</b>
          {row.ref && <span className="shrink-0 font-mono text-xs text-muted-foreground">{row.ref}</span>}
        </div>
        {row.role && <p className="text-sm break-words">{row.role}</p>}
        {!!details.length && <p className="mt-1 text-xs text-muted-foreground">{details.join(" · ")}</p>}
        {row.reason && <p className="mt-1 text-xs leading-4 break-words text-muted-foreground">{row.reason}</p>}
      </div>
      <div className="flex shrink-0 flex-col items-end gap-1 text-xs font-medium">
        <span className={cn("flex items-center gap-1",
          row.outcome === "ready" || row.outcome === "matched" ? "text-mint" :
          row.outcome === "errors" ? "text-destructive" : row.outcome === "review" ? "text-warning" : "text-muted-foreground")}>
          {outcomes[row.outcome]}{(row.ref || posting !== "#") && <ArrowUpRightIcon className="size-3.5" />}
        </span>
        {!!row.score && <span className="font-mono text-xs tabular-nums text-muted-foreground">{row.score}/100</span>}
      </div>
    </>
  )
  const classes = "flex gap-2 px-3 py-3 sm:px-4"
  if (!row.ref && posting !== "#") return (
    <a href={posting} target="_blank" rel="noopener noreferrer" title="Read the employer posting"
      className={cn(classes, "hover:bg-accent focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-mint")}>{text}</a>
  )
  return row.ref ? (
    <Link className={cn(classes, "hover:bg-accent focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-mint")}
      href={"/queue?ref=" + encodeURIComponent(row.ref)}>{text}</Link>
  ) : <div className={classes}>{text}</div>
}

function Results({ data, selected, select }: { data: Status; selected: string; select: (key: string) => void }) {
  const router = useRouter()
  const { data: jobs, error } = useJobs()
  const { data: policy } = usePolicy()
  const [reasonRun, setReasonRun] = React.useState("")
  const [opening, setOpening] = React.useState(false)
  const reports = data.active ? [data.active, ...data.history] : data.history
  const active = selected === "queue" ? undefined : reports.find((r) => r.id === selected) ?? reports[0]
  const reasons = !!active && active.id === reasonRun
  const queue = jobs ? toApplyQueue(jobs, policy) : []
  const queueRows: Result[] = queue.map((j) => ({
    company: j.company, role: j.role, ref: j.ref, score: j.fit_score,
    outcome: j.blocker_tags?.includes("ready") ? "ready" : j.can_prepare ? "queued" : "review",
    reason: j.can_prepare ? j.ats || "Check posting" : j.stop_reasons?.[0] || "Check the form before submitting.",
  }))
  const rank = { ready: 0, review: 1, matched: 2, errors: 3, queued: 4, skipped: 5 }
  const rows = [...(active?.results ?? queueRows)].sort((a, b) => rank[a.outcome] - rank[b.outcome])
  const next = rows.find((row) => row.outcome === "ready" && row.ref &&
    queue.some((j) => j.ref === row.ref && j.blocker_tags?.includes("ready")))
  const openReview = async () => {
    if (opening || !next?.ref) return
    if (!hasAutofillExtension()) {
      toast("Install the autofill extension or open the role to review manually.", {
        action: { label: "Setup", onClick: () => router.push("/identity") },
      })
      return
    }
    setOpening(true)
    try {
      const packet = await api<ApplicationPacket>("/api/jobs/" + encodeURIComponent(next.ref) + "/packet", { quiet: true })
      const url = safeHttpUrl(packet.apply_url)
      if (url === "#" || !packet.readiness.ready_for_autofill || packet.status !== "To apply" || packet.company_paused) {
        toast.warning("This role needs another check. Open it in the queue.")
        await refreshAll()
        return
      }
      const result = await launchExtensionApply({ ref: next.ref, applyUrl: url, prepareFirst: false, singleTab: true })
      if (result.ok) toast.success(`Opened ${next.company} for review`)
      else toast.warning(result.error || "Check the extension and try again.")
    } catch {
      toast.error("Could not open the verified application.")
    } finally {
      setOpening(false)
    }
  }
  const skips = active ? Object.entries(active.reasons).sort((a, b) => b[1] - a[1]) : []
  const counts = active?.counts
  const metrics = active && counts ? [
    ["Found", counts.found], ["Checked", counts.checked], ["Matched", counts.matched],
    [active.kind === "preview" ? "Skipped" : "Prepared", active.kind === "preview" ? counts.skipped : counts.prepared],
  ] : [
    ["In queue", rows.length], ["Needs prep", rows.filter((r) => r.outcome === "queued").length],
    ["Review", rows.filter((r) => r.outcome === "review").length], ["Ready", rows.filter((r) => r.outcome === "ready").length],
  ]
  return (
    <section className={styles.results} aria-label="Run results">
      <div className="flex flex-wrap items-center justify-between gap-2 px-3 pt-3 sm:px-4">
        <h2 className="font-heading text-lg font-semibold">{active ? "Results" : "Apply queue"}</h2>
        <select aria-label="View run" className="h-8 min-w-0 flex-1 rounded-md border bg-background px-2 text-xs sm:max-w-60"
          value={active?.id ?? "queue"} onChange={(e) => { select(e.target.value); setReasonRun("") }}>
          <option value="queue">Current queue</option>
          {reports.map((r) => <option key={r.id} value={r.id}>{label(r)}</option>)}
        </select>
      </div>
      <dl className="grid grid-cols-4 divide-x border-b py-3">
        {metrics.map(([name, n]) => (
          <div className="flex flex-col-reverse gap-1 text-center" key={name}>
            <dt className="text-[11px] text-muted-foreground sm:text-xs">{name}</dt>
            <dd className={cn("font-mono text-lg font-semibold tabular-nums sm:text-2xl", name === "Ready" && "text-mint")}>{n}</dd>
          </div>
        ))}
      </dl>
      {active && counts ? (
        <div className="flex items-center justify-between gap-1 border-b bg-surface px-3 py-1.5 text-xs sm:px-4">
          <span className="min-w-0 truncate capitalize" role="status">
            {active.stage || active.status}
            {active.kind === "preview" ? " · Preview only" : ` · ${counts.ready} ready · ${counts.review} review`}
          </span>
          <Button size="xs" variant="outline" aria-pressed={reasons} disabled={!skips.length} onClick={() => setReasonRun(reasons ? "" : active.id)}>
            {reasons ? "Show roles" : `Skipped ${counts.skipped} · Errors ${counts.errors}`}
          </Button>
        </div>
      ) : <p className="border-b bg-surface px-3 py-2 text-xs leading-5 text-muted-foreground sm:px-4">
        Existing jobs before matching. Preview checks live postings without changing your queue.
      </p>}
      <div key={String(active?.id) + String(reasons)} className="min-h-0 flex-1 divide-y overflow-y-auto overscroll-contain"
        tabIndex={0} aria-label="Job decisions">
        {active && counts && counts.deferred > 0 && <p className="p-3 text-xs text-muted-foreground">{counts.deferred} more openings to check in later runs.</p>}
        {active && reasons && skips.length ? skips.map(([why, n]) => (
          <div key={why} className="flex justify-between gap-3 px-4 py-3 text-sm"><span>{why}</span><b className="font-mono">{n}</b></div>
        )) : rows.length ? rows.map((row, i) => <ResultLine key={i} row={row} />) : (
          <div className="flex flex-col items-center gap-2 px-4 py-5 text-center text-sm text-muted-foreground">
            <RadarIcon className="size-6" />
            {active?.stage || (active ? "No matching roles. Check the skipped reasons or adjust your targets." :
              error ? "The queue is unavailable." : jobs ? "Add a board under Sources to find your first match." : "Loading queue…")}
          </div>
        )}
      </div>
      <div className="flex items-center justify-between gap-2 border-t px-3 py-2 text-xs text-muted-foreground sm:px-4">
        {next ? <Button variant="outline" size="sm" disabled={opening} onClick={openReview}
          title={`Fill ${next.company} for your review. Only you submit.`}>
          {opening ? "Opening…" : `Autofill ${next.ref} for review`}
        </Button> : <span>You review and submit.</span>}
        <Link href="/queue" className="inline-flex items-center gap-1 font-medium text-mint hover:underline">Open queue <ArrowUpRightIcon className="size-4" /></Link>
      </div>
    </section>
  )
}

export default function PilotPage() {
  const { data, mutate, error } = useSWR<Status>(endpoint, fetcher, {
    refreshInterval: (s) => s?.active || s?.pending ? 1200 : 15000,
    dedupingInterval: 500,
  })
  const [draft, setDraft] = React.useState<Rules>()
  const [action, setAction] = React.useState<Action>()
  const [selected, setSelected] = React.useState("")
  const [panel, setPanel] = React.useState<Panel>("Results")
  const [message, setMessage] = React.useState("")
  const running = !!(data?.pending || data?.active)
  React.useEffect(() => {
    if (!running) return
    const id = window.setTimeout(() => void mutate(), 800)
    return () => window.clearTimeout(id)
  }, [running, mutate])
  const last = data?.history[0]?.id
  const loaded = React.useRef(last)
  React.useEffect(() => {
    if (last && loaded.current !== last) {
      loaded.current = last
      void refreshAll()
    }
  }, [last])
  if (!data) return <div className="flex items-center gap-3 py-4" role="status">
    {error ? <>Autopilot unavailable. <Button variant="outline" onClick={() => void mutate()}>Retry</Button></> :
      <><LoaderCircleIcon className="size-4 animate-spin" /> Loading Autopilot…</>}
  </div>
  const rules = draft ?? data.settings
  const busy = running
  const scheduled = data.mode === "scheduled"
  const state = data.cancel ? "Stopping" : busy ? data.active?.kind === "preview" || data.pending === "preview" ? "Previewing" : "Running" :
    scheduled ? "Scheduled" : data.mode === "paused" ? "Paused" : "Stopped"
  const next = scheduled && data.next_run ? stamp(data.next_run * 1000) : null
  const dirty = !!draft && JSON.stringify(rules) !== JSON.stringify(data.settings)
  const disabled = !!action || busy
  const canRun = !disabled && !data.setup.length && !error
  const note = error ? "Connection lost. Retrying…" : message || data.setup.join(" ")
  const activeStage = data.cancel ? "Finishing the current step" : data.active?.stage || (busy ? "Waiting for worker" : null)
  const send = async (kind: Action) => {
    if (action) return
    const starts = kind === "run" || kind === "start"
    if (starts) {
      const ok = await confirmDialog({
        title: kind === "run" ? "Run Autopilot once?" : "Start the schedule?",
        description: `Save these rules and check employer postings ${kind === "run" ? "once" : "every " + rules.interval_hours + " hours"}. Add matching jobs and prepare up to ${rules.daily_limit} applications per day. You review the forms and submit them.`,
        action: kind === "run" ? "Run once" : "Start schedule",
      })
      if (!ok) return
    }
    setAction(kind)
    setMessage("")
    try {
      const updated = await api<Status>(endpoint, {
        method: "POST", body: { action: kind, settings: rules }, quiet: true,
      })
      await mutate(updated, { revalidate: false })
      if (kind === "save" || starts) setDraft(undefined)
      if (kind === "save") toast.success("Autopilot settings saved")
      if (kind === "preview" || starts) {
        setPanel("Results")
        setSelected("")
      }
    } catch (e) {
      const msg = e instanceof Error ? e.message : "Could not update Autopilot."
      setMessage(msg)
      toast.error(msg)
      void mutate()
    } finally {
      setAction(undefined)
    }
  }
  const update = (key: keyof Rules, value: string | boolean | number) => {
    setDraft({ ...rules, [key]: value })
    setMessage("")
  }
  const field = (key: keyof Rules, title: string, placeholder: string, rows = 0) => {
    const attrs = {
      value: String(rules[key]), placeholder, maxLength: key === "boards" ? 6000 : 1200,
      onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) => update(key, e.target.value),
    }
    return <label className={styles.field}>
      {title}
      {rows ? <Textarea rows={rows} {...attrs} className="field-sizing-fixed min-h-0 resize-none" /> : <Input {...attrs} />}
    </label>
  }
  const number = (key: keyof Rules, title: string, min: number, max: number) => (
    <label className={styles.field}>
      {title}
      <Input type="number" min={min} max={max} inputMode="numeric" value={Number.isFinite(rules[key]) ? Number(rules[key]) : ""}
        onChange={(e) => update(key, e.target.valueAsNumber)} />
    </label>
  )
  const check = (key: keyof Rules, title: string) => (
    <label className="flex cursor-pointer items-center gap-2 text-[13px] leading-5">
      <input type="checkbox" checked={Boolean(rules[key])} onChange={(e) => update(key, e.target.checked)}
        className="size-4 shrink-0 accent-mint" />{title}
    </label>
  )
  const group = (name: Panel, icon: React.ReactNode, content: React.ReactNode) => (
    <fieldset data-panel={name} data-current={panel === name} disabled={disabled} className={styles.group}>
      <legend className="sr-only">{name}</legend>
      <div className={styles.name}>{icon}<h2>{name}</h2></div>
      {content}
    </fieldset>
  )
  return (
    <div className={styles.workspace}>
      <div className={styles.toolbar}>
        <div className="flex min-w-0 items-center gap-2 sm:gap-3">
          <RadarIcon className="hidden size-6 text-mint sm:block" aria-hidden />
          <h1 id="pageTop" className="font-heading text-xl font-bold sm:text-2xl">Autopilot</h1>
          <span role="status" className={cn("flex items-center gap-1.5 text-xs sm:text-sm", busy || scheduled ? "text-mint" : "text-muted-foreground")}>
            {busy ? <LoaderCircleIcon className="size-4 motion-safe:animate-spin" /> : <span className="size-2 rounded-full bg-current" />}{state}
          </span>
          <div className="ml-auto flex items-center">
            {dirty && <Button className="hidden sm:inline-flex" variant="ghost" size="sm" onClick={() => { setDraft(undefined); setMessage("") }}>Undo edits</Button>}
            <Button variant={dirty ? "outline" : "ghost"} size="sm" disabled={disabled || !dirty} onClick={() => send("save")}>
              {!dirty && <CheckIcon />} {dirty ? "Save" : "Saved"}
            </Button>
          </div>
        </div>
        <div className={styles.actions}>
          <Button size="sm" variant="outline" disabled={!canRun} onClick={() => send("preview")}
            title="Check live postings without adding jobs, saving edits or generating documents.">
            <SearchIcon /> Preview
          </Button>
          {busy || scheduled ? <>
            {scheduled && <Button size="sm" variant="outline" disabled={!!action || data.cancel} onClick={() => send("pause")}>
              <PauseIcon /> Pause
            </Button>}
            {!busy && <Button size="sm" variant="outline" disabled={!canRun} onClick={() => send("run")}>Run once</Button>}
            <Button size="sm" variant="destructive" disabled={!!action || data.cancel} onClick={() => send("stop")}><SquareIcon /> Stop</Button>
          </> : <>
            <Button size="sm" variant="outline" disabled={!canRun} onClick={() => send("run")}>Run once</Button>
            <Button size="sm" disabled={!canRun} onClick={() => send("start")}><PlayIcon /> {data.next_run ? "Resume" : "Start"}<span className="hidden sm:inline"> schedule</span></Button>
            {data.next_run && <Button size="sm" variant="destructive" disabled={!!action} onClick={() => send("stop")}>Stop</Button>}
          </>}
        </div>
      </div>
      <div className={styles.summary}>
        {note ? <span role="alert" className="text-warning">{note}</span> : <>
          <span className="shrink-0"><b>{data.used} / {data.settings.daily_limit}</b> {data.used >= data.settings.daily_limit ? "daily limit" : "today"}</span>
          <span className="min-w-0 truncate" title={activeStage ?? undefined}>
            {activeStage || (next ? "Next " + next : "Every " + data.settings.interval_hours + "h")}
          </span>
          <span className="ml-auto shrink-0">{data.board_count} boards</span>
        </>}
      </div>
      <div role="group" className={styles.tabs} aria-label="Autopilot view">
        {panels.map((name) => <button type="button" key={name} aria-pressed={panel === name}
          onClick={() => setPanel(name)}>{name}</button>)}
      </div>
      <div className={styles.layout} data-current={panel}>
        <div className={styles.column}>
          {group("Targets", <ListFilterIcon />, <>
            {field("roles", "Target titles", "Solutions Engineer | Architect", 2)}
            {field("locations", "Locations", "Remote US | Portland, OR")}
            {field("industries", "Industry keywords", "Cloud | Robotics")}
            {field("excluded", "Excluded employers", "Company names")}
            {check("remote_only", "Remote roles only")}
            <p className={styles.hint}>Separate alternatives with |. Leave optional filters blank for any match.</p>
          </>)}
          {group("Limits", <Clock3Icon />, <>
            <div className="grid grid-cols-2 gap-3">
              {number("min_base", "Base pay (USD)", 0, 10000000)}
              {number("min_score", "Min match (%)", 0, 100)}
              {number("daily_limit", "Daily limit", 1, 50)}
              {number("interval_hours", "Every (hours)", 1, 168)}
            </div>
            {check("allow_unknown_pay", "Include roles with undisclosed pay")}
            <p className={styles.hint}>Title matches earn 60 points. Resume coverage adds up to 40. Each preparation attempt uses one daily slot.</p>
          </>)}
        </div>
        <div className={styles.column}>
          {group("Sources", <RadarIcon />, <>
            {check("queue", "Check eligible jobs and imported alerts")}
            {check("auto_boards", "Find boards from tracked employers")}
            {field("boards", "Additional employer boards", "Acme = greenhouse:acme\nGlobex = ashby:globex", 3)}
            <p className={styles.hint}>One Greenhouse, Ashby or Lever board per line. Paste a board URL or use the examples above.</p>
            <p className={styles.hint}>Checks up to {data.board_batch} boards and 24 postings per run. Subsequent runs rotate through the rest.</p>
          </>)}
          {group("Writing", <FilePenLineIcon />, <>
            {field("focus", "Resume emphasis", "Kubernetes | Platform engineering")}
            <p className={styles.hint}>Promote supporting evidence from your master resume.</p>
            {field("instructions", "AI writing preferences", "Lead with a relevant project. Keep answers under 100 words.", 3)}
            <p className={styles.hint}>{data.ai ? "AI drafting is configured. Flagged drafts require review." :
              "AI drafting is off. Saved preferences take effect when a model is configured."}</p>
          </>)}
        </div>
        <Results data={data} selected={selected} select={setSelected} />
      </div>
    </div>
  )
}
