"use client"

import * as React from "react"
import { Suspense } from "react"
import Link from "next/link"
import { useSearchParams } from "next/navigation"
import { ChevronDownIcon } from "lucide-react"
import { toast } from "sonner"

import { AnswerCard } from "@/components/answer-card"
import { PageHeader } from "@/components/app-shell"
import { NlaButton, PolicyBanners, SkipCompanyButton, StretchMoveButton } from "@/components/company-actions"
import { confirmDialog } from "@/components/dialogs"
import { CopyButton, ExternalLink, JobBadges, Ref, StarButton, StatusBadge } from "@/components/job-bits"
import {
  CustomAnswersCard,
  DueCallout,
  DuplicateBanner,
  patchJob,
  StretchReason,
  WhoToContact,
} from "@/components/job-sections"
import { TailoredResumeCard } from "@/components/tailored-resume"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Dialog, DialogContent, DialogTitle } from "@/components/ui/dialog"
import { Empty, EmptyDescription, EmptyHeader, EmptyTitle } from "@/components/ui/empty"
import { Field, FieldGroup, FieldLabel } from "@/components/ui/field"
import { Input } from "@/components/ui/input"
import { Skeleton } from "@/components/ui/skeleton"
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table"
import { Textarea } from "@/components/ui/textarea"
import { api, ApiError, display, firstSafeUrl, refreshAll, safeHttpUrl, STATUSES, useJob, useJobs, usePolicy, useStats } from "@/lib/api"
import { gcalLink, isPaused, shortTs, truthy } from "@/lib/jobs"
import { cn } from "@/lib/utils"
import type { JobDetail } from "@/lib/types"

/* ---------- Tracking fields: save when the value changes and you leave the field ---------- */
type FieldKind = "text" | "date" | "datetime-local" | "number" | "url" | "textarea"
const TRACKING: [keyof JobDetail, string, FieldKind, string?][] = [
  ["date_applied", "Date applied", "date"],
  ["gmail_receipt_url", "Gmail receipt URL", "url", "https://mail.example.com/receipt/…"],
  ["interview_at", "Interview date/time", "datetime-local"],
  ["interview_minutes", "Interview length (min)", "number"],
  ["interview_with", "Interviewer(s)", "text"],
  ["interview_location", "Zoom / Meet / place", "text"],
  ["next_action", "Next action", "text", "Chase the recruiter, send the portfolio…"],
  ["follow_up", "Follow-up date", "date"],
  ["hold_reason", "On hold because", "text", "The blocker, and what would clear it"],
  ["contacts", "Recruiter / contacts", "textarea", "Name, role, email"],
  ["onepassword_identity", "1Password Identity", "text"],
  ["resume_version", "Resume used", "text"],
  ["cover_letter", "Cover letter", "text"],
  ["notes", "Notes", "textarea"],
  ["feedback", "Outcome feedback", "textarea", "What they said, what to change next time"],
]

function TrackingField({ job, k, label, kind, ph }: { job: JobDetail; k: keyof JobDetail; label: string; kind: FieldKind; ph?: string }) {
  const stored = String(job[k] ?? "")
  const [v, setV] = React.useState(stored)
  const focusedRef = React.useRef(false)
  const id = "f-" + String(k)
  React.useEffect(() => {
    if (!focusedRef.current) setV(stored)
  }, [stored])
  const save = async () => {
    if (v === stored) {
      focusedRef.current = false
      return
    }
    try {
      await patchJob(job.ref, { [k]: kind === "number" ? (v ? +v : null) : v })
    } catch {
    } finally {
      focusedRef.current = false
    }
  }
  return (
    <Field>
      <FieldLabel htmlFor={id}>{label}</FieldLabel>
      {kind === "textarea" ? (
        <Textarea
          id={id}
          placeholder={ph}
          value={v}
          onFocus={() => {
            focusedRef.current = true
          }}
          onChange={(e) => setV(e.target.value)}
          onBlur={save}
        />
      ) : (
        <Input
          id={id}
          type={kind}
          placeholder={ph}
          value={v}
          onFocus={() => {
            focusedRef.current = true
          }}
          onChange={(e) => setV(e.target.value)}
          onBlur={save}
        />
      )}
    </Field>
  )
}

function Tracking({ job }: { job: JobDetail }) {
  const receipt = job.gmail_receipt_url || job.receipt_url
  const calUrl = gcalLink(job)
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-lg">Tracking</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-4">
        {/* Key on job.ref (not updated_at) so background SWR refreshes never wipe an active input. */}
        <FieldGroup key={job.ref} className="gap-3">
          {TRACKING.map(([k, label, kind, ph]) => (
            <TrackingField key={k} job={job} k={k} label={label} kind={kind} ph={ph} />
          ))}
        </FieldGroup>
        <div className="flex flex-wrap items-center gap-2">
          {receipt && (
            <Button asChild variant="outline" className="text-success">
              <ExternalLink href={receipt}>
                Open receipt ↗
              </ExternalLink>
            </Button>
          )}
          {calUrl ? (
            <>
              <Button asChild variant="outline" className="text-success">
                <ExternalLink href={calUrl}>
                  Add to Google Calendar ↗
                </ExternalLink>
              </Button>
              <Button asChild variant="outline">
                <a href={`/api/jobs/${encodeURIComponent(job.ref)}/ics`}>Download .ics</a>
              </Button>
            </>
          ) : (
            <span className="text-sm text-muted-foreground">
              {job.interview_at
                ? "Interview date/time is not a valid ISO timestamp — update it above for Google Calendar & .ics."
                : "Set an interview time to get the Google Calendar link and .ics."}
            </span>
          )}
        </div>
      </CardContent>
    </Card>
  )
}

/* ---------- Activity: dated notes on what happened. Added, never edited or deleted. ---------- */
function Activity({ job }: { job: JobDetail }) {
  const today = () => new Date().toLocaleDateString("en-CA") // YYYY-MM-DD in local time
  const [text, setText] = React.useState("")
  const [date, setDate] = React.useState(today)
  const [adding, setAdding] = React.useState(false)
  const log = job.activity ?? []
  const add = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!text.trim() || adding) return
    setAdding(true)
    try {
      await api("/api/jobs/" + encodeURIComponent(job.ref) + "/activity", { method: "POST", body: { text: text.trim(), date } })
      setText("")
      setDate(today())
      toast("Added to activity")
      await refreshAll()
    } catch {
    } finally {
      setAdding(false)
    }
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-lg">Activity</CardTitle>
        <CardDescription>What happened, and when: a call, a reply, a take-home sent.</CardDescription>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <form onSubmit={add} className="flex flex-col gap-2">
          <Textarea
            aria-label="What happened"
            placeholder="Recruiter called, wants a salary range by Friday"
            value={text}
            onChange={(e) => setText(e.target.value)}
          />
          <div className="flex flex-wrap items-center gap-2">
            <Input aria-label="Date" type="date" className="w-auto" value={date} onChange={(e) => setDate(e.target.value)} />
            <Button type="submit" variant="outline" disabled={adding || !text.trim()}>
              {adding ? "Adding…" : "Add"}
            </Button>
          </div>
        </form>
        {log.length ? (
          <ul className="flex flex-col gap-2 text-sm">
            {log.map((a) => (
              <li key={a.id}>
                <b className="font-mono text-xs">{a.date}</b> <span className="whitespace-pre-wrap">{a.text}</span>{" "}
                {a.actor !== "web" && <Badge variant="secondary">{a.actor}</Badge>}
              </li>
            ))}
          </ul>
        ) : (
          <p className="text-sm text-muted-foreground">Nothing logged yet.</p>
        )}
      </CardContent>
    </Card>
  )
}

function SavedLinks({ job }: { job: JobDetail }) {
  const [label, setLabel] = React.useState("")
  const [url, setUrl] = React.useState("")
  const [saving, setSaving] = React.useState(false)
  const urls = job.saved_urls ?? []
  const add = async (e: React.FormEvent) => {
    e.preventDefault()
    if (!url.trim() || saving) return
    setSaving(true)
    try {
      await patchJob(job.ref, { saved_urls: [...urls, { url: url.trim(), label: label.trim(), added: new Date().toISOString() }] }, "Link saved")
      setUrl("")
      setLabel("")
    } catch {
    } finally {
      setSaving(false)
    }
  }
  const removeAt = async (idx: number) => {
    if (saving) return
    setSaving(true)
    try {
      await patchJob(job.ref, { saved_urls: urls.filter((_, x) => x !== idx) })
    } catch {
    } finally {
      setSaving(false)
    }
  }
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-lg">Saved links</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-2">
        {urls.length ? (
          urls.map((u, i) => (
            <div key={i} className="flex items-center gap-2">
              <ExternalLink href={u.url} className="min-w-0 truncate text-success hover:underline">
                {u.label || u.url}
              </ExternalLink>
              <Button
                size="sm"
                variant="outline"
                className="ml-auto"
                disabled={saving}
                onClick={() => removeAt(i)}
              >
                Remove
              </Button>
            </div>
          ))
        ) : (
          <p className="text-sm text-muted-foreground">None yet.</p>
        )}
        <form onSubmit={add} className="mt-1 flex gap-2">
          <Input aria-label="Link label" placeholder="Label" className="w-36" value={label} onChange={(e) => setLabel(e.target.value)} />
          <Input aria-label="Link URL" placeholder="https://…" className="flex-1" value={url} onChange={(e) => setUrl(e.target.value)} />
          <Button type="submit" size="sm" variant="outline" className="self-center" disabled={saving || !url.trim()}>
            Add
          </Button>
        </form>
      </CardContent>
    </Card>
  )
}

/* ---------- Screenshots: paste (⌘V anywhere on the page), drop, or pick ---------- */
function Screenshots({ job }: { job: JobDetail }) {
  const [hot, setHot] = React.useState(false)
  const [big, setBig] = React.useState<string | null>(null)
  const fileInputRef = React.useRef<HTMLInputElement | null>(null)
  const upload = React.useCallback(
    async (files: (File | null)[]) => {
      const images = files.filter((f): f is File => !!f && f.type.startsWith("image/"))
      if (!images.length) return
      let savedAny = false
      for (const file of images) {
        try {
          const dataUrl = await new Promise<string>((resolve, reject) => {
            const fr = new FileReader()
            fr.onload = () => resolve(String(fr.result))
            fr.onerror = () => reject(new Error("Could not read image file"))
            fr.onabort = () => reject(new Error("Image read aborted"))
            fr.readAsDataURL(file)
          })
          await api(`/api/jobs/${encodeURIComponent(job.ref)}/screenshots`, { method: "POST", body: { data_url: dataUrl, caption: "" } })
          toast("Screenshot saved")
          savedAny = true
        } catch (e) {
          if (!(e instanceof ApiError)) {
            toast.error(e instanceof Error ? e.message : "Failed to read screenshot")
          }
        }
      }
      if (savedAny) await refreshAll()
    },
    [job.ref]
  )
  React.useEffect(() => {
    const onPaste = (e: ClipboardEvent) => {
      const items = [...(e.clipboardData?.items ?? [])].filter((i) => i.type.startsWith("image/"))
      if (!items.length) return
      e.preventDefault()
      void upload(items.map((i) => i.getAsFile()))
    }
    document.addEventListener("paste", onPaste)
    return () => document.removeEventListener("paste", onPaste)
  }, [upload])

  const archive = async (id: string) => {
    const ok = await confirmDialog({
      title: "Archive this screenshot?",
      description: "The file moves to screenshots/archive.",
      action: "Archive",
    })
    if (!ok) return
    try {
      await api("/api/shots/" + encodeURIComponent(id), { method: "DELETE" })
      await refreshAll()
    } catch {}
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-lg">Screenshots</CardTitle>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        <label
          tabIndex={0}
          role="button"
          aria-label="Upload or paste screenshots"
          className={cn(
            "cursor-pointer rounded-xl border border-dashed p-5 text-center text-sm text-muted-foreground",
            hot && "border-primary bg-primary/10"
          )}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault()
              fileInputRef.current?.click()
            }
          }}
          onDragOver={(e) => {
            e.preventDefault()
            setHot(true)
          }}
          onDragLeave={() => setHot(false)}
          onDrop={(e) => {
            e.preventDefault()
            setHot(false)
            void upload([...e.dataTransfer.files])
          }}
        >
          Paste a screenshot here (⌘V), drop an image, or <span className="text-success">pick a file</span>
          <input
            ref={fileInputRef}
            type="file"
            accept="image/*"
            multiple
            hidden
            onChange={(e) => {
              const list = [...(e.target.files ?? [])]
              e.target.value = ""
              void upload(list)
            }}
          />
        </label>
        {!!job.screenshots?.length && (
          <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-3">
            {job.screenshots.map((s) => (
              <figure key={s.id} className="flex flex-col gap-1">
                <button type="button" onClick={() => setBig("/shots/" + encodeURIComponent(s.filename))} className="overflow-hidden rounded-lg border">
                  {/* Screenshots are served by the backend at runtime. */}
                  {/* eslint-disable-next-line @next/next/no-img-element */}
                  <img src={"/shots/" + encodeURIComponent(s.filename)} alt={s.caption || "Screenshot"} className="aspect-video w-full object-cover" />
                </button>
                <figcaption className="text-xs text-muted-foreground">
                  {s.caption || shortTs(s.ts)} ·{" "}
                  <Button variant="link" className="h-auto p-0 text-xs" onClick={() => archive(s.id)}>
                    archive
                  </Button>
                </figcaption>
              </figure>
            ))}
          </div>
        )}
        <Dialog open={!!big} onOpenChange={(o) => !o && setBig(null)}>
          <DialogContent className="max-w-[min(96vw,1400px)] sm:max-w-[min(96vw,1400px)]">
            <DialogTitle className="sr-only">Screenshot</DialogTitle>
            {/* eslint-disable-next-line @next/next/no-img-element */}
            {big && <img src={big} alt="Screenshot" className="max-h-[85vh] w-full object-contain" />}
          </DialogContent>
        </Dialog>
      </CardContent>
    </Card>
  )
}

function JobView({ job }: { job: JobDetail }) {
  const { data: stats } = useStats()
  const { data: jobs } = useJobs()
  const { data: policy } = usePolicy()
  const d = display(stats)
  const answers = job.answers ?? []
  const questions = job.questions ?? []
  const rank = jobs?.find((x) => x.ref === job.ref)?.queue_rank ?? job.queue_rank
  const paused = isPaused(policy, job.company) && job.status === "To apply"

  const setStatus = async (s: string) => {
    try {
      await patchJob(job.ref, { status: s }, "Status: " + s)
      if (s === "Interview scheduled" && !job.interview_at) toast("Set the interview time below for the calendar link")
      if (s === "On hold" && !job.hold_reason) toast("Say what is blocking it under “On hold because”, in Tracking")
    } catch {}
  }
  const saveAnswer = async (i: number, text: string) => {
    const next = answers.map((a) => ({ ...a }))
    next[i] = { ...next[i], a: text, edited: true }
    try {
      await patchJob(job.ref, { answers: next }, "Answer saved")
    } catch {}
  }
  const approveAnswer = async (i: number, liveText: string) => {
    try {
      await api(`/api/jobs/${encodeURIComponent(job.ref)}/answers/approve`, {
        method: "POST",
        body: { index: i, a: liveText },
      })
      toast.success("Approved answer for autofill")
      await refreshAll()
    } catch {}
  }
  const primaryApplyUrl = firstSafeUrl(job.apply_url, job.posting_url)
  const secondaryPostingUrl = job.posting_url && job.posting_url !== job.apply_url ? safeHttpUrl(job.posting_url) : "#"

  return (
    <div className="flex flex-col gap-3.5">
      <p className="text-sm">
        <Link href="/jobs" className="text-success hover:underline">
          ← All jobs
        </Link>{" "}
        · <Ref>{job.ref}</Ref> · queue #{rank || "-"}
      </p>
      <div className="flex flex-wrap items-start justify-between gap-5">
        <div className="flex min-w-72 flex-1 flex-col gap-2">
          <h1 id="pageTop" tabIndex={-1} className="flex items-center gap-2 text-2xl font-bold">
            <StarButton job={job} className="text-2xl" />
            <span>
              {job.company} · {job.role}
            </span>
          </h1>
          <div className="flex flex-wrap items-center gap-1.5">
            <StatusBadge status={job.status} />
            <JobBadges job={job} paused={paused} />
            <Badge variant="secondary">Fit {job.fit_score ?? "?"}/100</Badge>
            <Badge variant="secondary">{job.comp || "Pay not posted"}</Badge>
            {job.location && <Badge variant="secondary">{job.location}</Badge>}
            {job.remote && <Badge variant="secondary">{job.remote}</Badge>}
            {job.posted && <Badge variant="secondary">Posted {job.posted}</Badge>}
            {job.ats && <Badge variant="secondary">{job.ats}</Badge>}
          </div>
        </div>
        <div className="flex flex-wrap items-center gap-2">
          {primaryApplyUrl === "#" ? (
            <Button size="lg" disabled>
              Open application ↗
            </Button>
          ) : (
            <Button asChild size="lg">
              <a href={primaryApplyUrl} target="_blank" rel="noopener noreferrer">
                Open application ↗
              </a>
            </Button>
          )}
          {secondaryPostingUrl !== "#" && (
            <Button asChild size="lg" variant="outline">
              <a href={secondaryPostingUrl} target="_blank" rel="noopener noreferrer">
                Posting ↗
              </a>
            </Button>
          )}
          <SkipCompanyButton company={job.company} size="lg" />
          <StretchMoveButton job={job} size="lg" />
          <NlaButton job={job} size="lg" />
        </div>
      </div>

      <PolicyBanners company={job.company} />
      <DueCallout job={job} />
      <StretchReason job={job} />
      {job.status === "Closed" && (job.closed_reason || job.closed_at) && (
        <Alert variant="warning">
          <AlertDescription>
            <span>
              <b>Closed</b> {job.closed_at ? job.closed_at.replace("T", " ") + d.tzLabel : ""}: {job.closed_reason || "Closed"}. Use
              Undo if that was a mistake.
            </span>
          </AlertDescription>
        </Alert>
      )}

      {job.status === "On hold" && (
        <Alert variant="warning">
          <AlertDescription>
            <span>
              <b>On hold</b>: {job.hold_reason || "no blocker recorded yet. Add one under “On hold because”, in Tracking."} It is
              out of the apply queue, not closed.
            </span>
          </AlertDescription>
        </Alert>
      )}
      {job.next_action && (
        <Alert>
          <AlertDescription>
            <span>
              <b>Next action</b>: {job.next_action}
              {job.follow_up ? " · by " + job.follow_up : ""}
            </span>
          </AlertDescription>
        </Alert>
      )}

      <div className="flex flex-wrap gap-1.5" role="group" aria-label="Status">
        {STATUSES.map((s) => (
          <Button
            key={s}
            size="sm"
            variant={s === job.status ? "default" : "outline"}
            aria-pressed={s === job.status}
            className="rounded-full"
            onClick={() => s !== job.status && setStatus(s)}
          >
            {s}
          </Button>
        ))}
      </div>

      <DuplicateBanner job={job} />
      <TailoredResumeCard key={job.ref} job={job} />
      <WhoToContact job={job} />
      <CustomAnswersCard job={job} />

      <div className="grid items-start gap-3.5 lg:grid-cols-2">
        <div className="flex flex-col gap-3.5">
          <Card>
            <CardHeader>
              <CardTitle className="text-lg">Answers for this application</CardTitle>
              <CardDescription>
                Answers are editable: click into one, change it, and it saves when you click away. Ask {d.assistantName} to
                help rewrite a question if you want a second pass.
              </CardDescription>
            </CardHeader>
            <CardContent className="flex flex-col gap-2.5">
              {answers.length ? (
                answers.map((a, i) => {
                  const gNote = a.grounding_issues?.length ? a.grounding_issues.join(" · ") : a.review_note || a.note
                  return (
                    <AnswerCard
                      key={i}
                      question={a.q}
                      answer={a.a}
                      needsReview={truthy(a.needs_review)}
                      note={gNote}
                      badges={
                        <>
                          {a.required && <Badge variant="muted">required</Badge>}
                          {a.ai_drafted && <Badge variant="info">AI</Badge>}
                          {a.ai_drafted && a.approved && !truthy(a.needs_review) && <Badge variant="success">approved</Badge>}
                        </>
                      }
                      onApprove={(liveText) => approveAnswer(i, liveText)}
                      onSave={(t) => saveAnswer(i, t)}
                    />
                  )
                })
              ) : (
                <p className="text-muted-foreground">No job-specific answers yet. Use the library.</p>
              )}
              <CopyButton
                label="Copy a rewrite request"
                text={`Help me answer the application questions for ${job.ref} (${job.company}, ${job.role}).`}
              />
            </CardContent>
          </Card>

          {!!questions.length && (
            <Card>
              <CardHeader>
                <CardTitle className="text-lg">The form, field by field ({job.ats})</CardTitle>
              </CardHeader>
              <CardContent>
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>Field</TableHead>
                      <TableHead>Type</TableHead>
                      <TableHead>Req</TableHead>
                      <TableHead>Fill with</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {questions.map((q, i) => (
                      <TableRow key={i}>
                        <TableCell className="whitespace-normal">{q.label}</TableCell>
                        <TableCell className="text-muted-foreground">{q.type}</TableCell>
                        <TableCell>{q.required ? "yes" : ""}</TableCell>
                        <TableCell className="whitespace-normal">{q.fill}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </CardContent>
            </Card>
          )}

          <Card>
            <CardHeader>
              <CardTitle className="text-lg">Why it fits</CardTitle>
            </CardHeader>
            <CardContent className="flex flex-col gap-2">
              <p className="whitespace-pre-wrap">{job.fit_notes}</p>
              {job.requirements && (
                <div className="text-sm">
                  <b>Requirements:</b>
                  <div className="whitespace-pre-wrap text-foreground/85">{job.requirements}</div>
                </div>
              )}
              {job.gaps && (
                <p className="text-sm whitespace-pre-wrap">
                  <b>Gaps to address:</b> {job.gaps}
                </p>
              )}
              {job.demo_idea && (
                <p className="text-sm">
                  <b>Demo lab idea:</b> {job.demo_idea}
                </p>
              )}
              {!!job.skills?.length && (
                <div className="flex flex-wrap gap-1.5">
                  {job.skills.map((s) => (
                    <Badge key={s} variant="secondary">
                      {s}
                    </Badge>
                  ))}
                </div>
              )}
            </CardContent>
          </Card>

          <Card>
            <Collapsible defaultOpen={!job.jd}>
              <CardHeader>
                <CollapsibleTrigger className="group flex items-center gap-2 text-left font-medium">
                  <ChevronDownIcon className="transition-transform group-data-[state=closed]:-rotate-90" />
                  Job description{" "}
                  <span className="font-normal text-muted-foreground">
                    {job.jd ? `(${job.jd.length.toLocaleString()} chars, crawled ${job.crawled_at || ""})` : "(not crawled)"}
                  </span>
                </CollapsibleTrigger>
              </CardHeader>
              <CollapsibleContent>
                <CardContent className="flex flex-col gap-2.5 pt-3">
                  {job.jd && <CopyButton text={job.jd} label="Copy JD" />}
                  <div className="max-h-[32rem] overflow-y-auto text-sm whitespace-pre-wrap text-foreground/85">
                    {job.jd || "The posting could not be crawled. Open it with the Posting button."}
                  </div>
                </CardContent>
              </CollapsibleContent>
            </Collapsible>
          </Card>
        </div>

        <div className="flex flex-col gap-3.5">
          <Tracking job={job} />
          <Activity job={job} />
          <SavedLinks job={job} />
          <Screenshots job={job} />
          <Card>
            <CardHeader>
              <CardTitle className="text-lg">Source and referral</CardTitle>
            </CardHeader>
            <CardContent>
              <dl className="grid grid-cols-[9rem_1fr] gap-x-3 gap-y-2 text-sm">
                <dt className="text-muted-foreground">Source</dt>
                <dd>{job.source}</dd>
                <dt className="text-muted-foreground">Referred by</dt>
                <dd>{job.referrer}</dd>
                <dt className="text-muted-foreground">Referral date</dt>
                <dd>{job.referral_date}</dd>
                {job.source_url && (
                  <>
                    <dt className="text-muted-foreground">Source link</dt>
                    <dd>
                      <ExternalLink href={job.source_url}>open ↗</ExternalLink>
                    </dd>
                  </>
                )}
              </dl>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle className="text-lg">Timeline</CardTitle>
            </CardHeader>
            <CardContent className="flex flex-col gap-1.5 text-sm">
              {(job.history ?? []).map((h, i) => (
                <div key={i}>
                  <b>{shortTs(h.ts)}</b> {h.field}: {(h.old || "").slice(0, 40)} → {(h.new || "").slice(0, 80)}{" "}
                  <Badge variant="secondary">{h.actor}</Badge>
                </div>
              ))}
            </CardContent>
          </Card>
        </div>
      </div>
    </div>
  )
}

// /job?ref=J-001. Refs only exist at runtime, so this is one static page that reads the
// ref in the browser instead of a /job/[ref] route (static export can't pre-build those).
function JobPage() {
  const ref = useSearchParams().get("ref")
  const { data: job, error } = useJob(ref)
  if (!ref)
    return (
      <>
        <PageHeader title="Job not found" />
        <Empty>
          <EmptyHeader>
            <EmptyTitle>No job selected</EmptyTitle>
            <EmptyDescription>
              <Link href="/jobs">Back to all jobs</Link>
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      </>
    )
  if (error) {
    const notFound = error instanceof ApiError && error.status === 404
    return (
      <>
        <PageHeader title={notFound ? "Job not found" : "Could not load job"} />
        <Empty>
          <EmptyHeader>
            <EmptyTitle>{notFound ? `No job ${ref}` : `Failed to load ${ref}`}</EmptyTitle>
            <EmptyDescription>
              {notFound ? (
                <Link href="/jobs">Back to all jobs</Link>
              ) : (
                <span>
                  {error.message || "Server unreachable"}. Check the server connection or{" "}
                  <Link href="/jobs" className="underline">
                    return to all jobs
                  </Link>
                  .
                </span>
              )}
            </EmptyDescription>
          </EmptyHeader>
        </Empty>
      </>
    )
  }
  if (!job) return <Skeleton className="h-96 w-full" />
  return <JobView job={job} />
}

export default function Page() {
  return (
    <Suspense fallback={<Skeleton className="h-96 w-full" />}>
      <JobPage />
    </Suspense>
  )
}
