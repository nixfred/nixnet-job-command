"use client"

import * as React from "react"
import Link from "next/link"
import { ChevronDownIcon, FolderOpenIcon } from "lucide-react"
import { toast } from "sonner"

import { CopyButton } from "@/components/job-bits"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { api, refreshAll, safeUrl, useJobPacket, useJobResume } from "@/lib/api"
import type { JobDetail, JobResumeInfo, RevealResult } from "@/lib/types"

const STYLES = ["clean-blue", "cyber-cyan", "minimal-ats"] as const

export function TailoredResumeCard({
  job,
  compact = false,
  onApply,
}: {
  job: JobDetail
  compact?: boolean
  onApply?: () => void
}) {
  const { data: resume } = useJobResume(job.ref)
  const { data: packet } = useJobPacket(job.ref)
  const [busy, setBusy] = React.useState<string | null>(null)
  const [styleChoice, setStyleChoice] = React.useState<{ ref: string; value: string } | null>(null)
  const [withCover, setWithCover] = React.useState(false)
  const [draft, setDraft] = React.useState<{ key: string; value: string } | null>(null)
  const [quickAns, setQuickAns] = React.useState<Record<string, string>>({})

  const style = styleChoice?.ref === job.ref ? styleChoice.value : resume?.style || "clean-blue"
  const draftKey = `${job.ref}:${resume?.updated_at ?? ""}`
  const draftMd = draft?.key === draftKey ? draft.value : resume?.markdown ?? ""
  const applyUrl = safeUrl(job.apply_url || job.posting_url)
  const revealLabel = resume?.reveal_label || "Show in folder"
  const activeFile = resume?.pdf_file || resume?.md_file || ""
  const activePath = resume?.pdf_path || resume?.md_path || ""

  const revealFile = async (target: "resume" | "cover_letter" = "resume") => {
    setBusy(target === "cover_letter" ? "reveal-cl" : "reveal")
    try {
      const r = await api<RevealResult>(`/api/jobs/${encodeURIComponent(job.ref)}/resume/reveal`, {
        method: "POST",
        body: { target },
      })
      if (r.ok) {
        toast(`Highlighted ${r.file || activeFile} in ${r.engine || "folder"}`)
      } else {
        toast.warning(r.error || `Could not open ${r.label || revealLabel}`)
      }
    } catch {
    } finally {
      setBusy(null)
    }
  }

  const tailor = async (editedMd?: string) => {
    setBusy(editedMd ? "rebuild" : "tailor")
    try {
      const r = await api<JobResumeInfo>(`/api/jobs/${encodeURIComponent(job.ref)}/resume/tailor`, {
        method: "POST",
        body: {
          style,
          cover_letter: withCover,
          render_pdf: true,
          reveal: true,
          ...(editedMd ? { markdown: editedMd } : {}),
        },
      })
      const built = r.pdf_file || r.md_file || "tailored CV"
      if (r.revealed?.ok) {
        toast(`Built ${built} · Highlighted in ${r.revealed.engine || "folder"}`)
      } else {
        toast(`Built ${built}`)
        if (r.revealed && !r.revealed.ok && !r.revealed.skipped) {
          toast.warning(`Could not open ${r.revealed.label || revealLabel}: ${r.revealed.error || "unknown error"}`)
        }
      }
      await refreshAll()
    } catch {
    } finally {
      setBusy(null)
    }
  }

  const prepareAll = async () => {
    setBusy("prepare")
    try {
      const r = await api<{ live?: boolean; crawl?: { closed_reason?: string; questions_count?: number }; resume?: JobResumeInfo }>(
        `/api/jobs/${encodeURIComponent(job.ref)}/prepare`,
        {
          method: "POST",
          body: { crawl: true, tailor: true, style, cover_letter: withCover, render_pdf: true, reveal: true },
        }
      )
      if (r.live === false) {
        toast.warning(`Posting appears gone: ${r.crawl?.closed_reason || "not found"}`)
      } else {
        const qn = r.crawl?.questions_count ? `, crawled ${r.crawl.questions_count} form fields` : ""
        const rev = r.resume?.revealed?.ok ? ` · Highlighted in ${r.resume.revealed.engine || "folder"}` : ""
        toast(`Prepared ${job.ref}${qn}${r.resume?.pdf_file ? ` · ${r.resume.pdf_file}` : ""}${rev}`)
        if (r.resume?.revealed && !r.resume.revealed.ok && !r.resume.revealed.skipped) {
          toast.warning(`Could not open ${r.resume.revealed.label || revealLabel}: ${r.resume.revealed.error || "unknown error"}`)
        }
      }
      await refreshAll()
    } catch {
    } finally {
      setBusy(null)
    }
  }

  const saveFact = async (label: string) => {
    const val = (quickAns[label] || "").trim()
    if (!val) return
    setBusy("fact")
    try {
      await api("/api/profile/facts", { method: "POST", body: { q: label, a: val } })
      setQuickAns((cur) => ({ ...cur, [label]: "" }))
      toast("Saved to confirmed facts & user.md")
      await refreshAll()
    } catch {
    } finally {
      setBusy(null)
    }
  }

  const analysis = resume?.analysis
  const guard = resume?.guard
  const readiness = packet?.readiness
  const missing = packet?.missing_facts ?? []

  return (
    <Card size={compact ? "sm" : undefined}>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2 text-lg">
          <span>Tailored CV &amp; Pre-flight</span>
          {resume?.tailored ? (
            <Badge variant="secondary">{analysis?.archetype || "tailored"}</Badge>
          ) : (
            <Badge variant="muted">default resume</Badge>
          )}
          {analysis?.coverage_pct != null && <Badge variant="secondary">JD match {analysis.coverage_pct}%</Badge>}
          {readiness && (
            <Badge variant={readiness.ready_for_autofill ? "secondary" : "warning"}>
              Ready {readiness.score}%{readiness.missing_count ? ` · ${readiness.missing_count} missing` : ""}
            </Badge>
          )}
          {guard && !guard.ok && <Badge variant="destructive">Guard warnings ({guard.issues.length})</Badge>}
        </CardTitle>
        <CardDescription>
          Plain-text CV tailored from <code className="font-mono text-xs text-mint">master.md</code> + live ATS field check.
          {resume?.is_example && " Using example master.md: add yours in Data & API."}
        </CardDescription>
        <CardAction>
          <div className="flex flex-wrap items-center justify-end gap-2">
            <Button size="sm" variant="outline" onClick={prepareAll} disabled={!!busy}>
              {busy === "prepare" ? "Preparing…" : "Prepare all"}
            </Button>
            <Button
              size="default"
              variant="secondary"
              className="border border-mint/40 font-semibold"
              onClick={() => tailor()}
              disabled={!!busy}
            >
              {busy === "tailor" ? "Tailoring…" : resume?.tailored ? "Re-tailor CV" : "Tailor CV"}
            </Button>
            {applyUrl !== "#" ? (
              <Button asChild size="default" className="px-4 font-bold">
                <a href={applyUrl} target="_blank" rel="noopener noreferrer" onClick={onApply}>
                  Apply ↗
                </a>
              </Button>
            ) : (
              <Button size="default" className="px-4 font-bold" disabled>
                Apply ↗
              </Button>
            )}
          </div>
        </CardAction>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
        {resume?.tailored && activeFile && (
          <div className="flex flex-wrap items-center justify-between gap-2.5 rounded-lg border border-mint/35 bg-accent/45 px-3 py-2">
            <div className="min-w-0 flex-1">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-mono text-[11px] uppercase tracking-wider text-muted-foreground">Upload file</span>
                <code className="truncate font-mono text-sm font-semibold text-mint" title={activePath || activeFile}>
                  {activeFile}
                </code>
              </div>
              {activePath && (
                <div className="truncate font-mono text-[11px] text-muted-foreground" title={activePath}>
                  {activePath}
                </div>
              )}
            </div>
            <div className="flex flex-wrap items-center gap-1.5">
              <Button
                size="xs"
                variant="secondary"
                className="border border-mint/35"
                onClick={() => revealFile("resume")}
                disabled={!!busy}
              >
                <FolderOpenIcon className="size-3" />
                {busy === "reveal" ? "Opening…" : revealLabel}
              </Button>
              {resume.pdf_url && (
                <Button asChild size="xs" variant="outline">
                  <a href={resume.pdf_url} target="_blank" rel="noopener noreferrer">
                    Open PDF ↗
                  </a>
                </Button>
              )}
              {activePath && <CopyButton text={activePath} label="Copy path" size="xs" />}
            </div>
          </div>
        )}
        <div className="flex flex-wrap items-center gap-2 text-sm">
          <div className="flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-xs">
            <span className="text-muted-foreground">Style:</span>
            {STYLES.map((s) => (
              <button
                key={s}
                type="button"
                onClick={() => setStyleChoice({ ref: job.ref, value: s })}
                className={
                  s === style
                    ? "rounded bg-primary px-1.5 py-0.5 font-mono text-primary-foreground"
                    : "rounded px-1.5 py-0.5 font-mono text-muted-foreground hover:text-foreground"
                }
              >
                {s}
              </button>
            ))}
          </div>
          <label className="flex cursor-pointer items-center gap-1.5 text-xs text-muted-foreground">
            <input type="checkbox" checked={withCover} onChange={(e) => setWithCover(e.target.checked)} />
            <span>+ Cover letter PDF</span>
          </label>
          {resume?.html_url && (
            <Button asChild size="xs" variant="outline">
              <a href={resume.html_url} target="_blank" rel="noopener noreferrer">
                HTML ↗
              </a>
            </Button>
          )}
          {resume?.md_url && (
            <Button asChild size="xs" variant="outline">
              <a href={resume.md_url} download={resume.md_file || undefined}>
                .md
              </a>
            </Button>
          )}
          {resume?.cover_letter?.pdf_url && (
            <>
              <Button asChild size="xs" variant="outline">
                <a href={resume.cover_letter.pdf_url} target="_blank" rel="noopener noreferrer">
                  Cover letter PDF ↗
                </a>
              </Button>
              <Button size="xs" variant="outline" onClick={() => revealFile("cover_letter")} disabled={!!busy}>
                <FolderOpenIcon className="size-3" />
                {busy === "reveal-cl" ? "Opening…" : "Show letter"}
              </Button>
            </>
          )}
        </div>

        {guard && !guard.ok && (
          <Alert variant="destructive">
            <AlertDescription>
              <b>Truth / Rule Guard flagged:</b> {guard.issues.join(" · ")}
            </AlertDescription>
          </Alert>
        )}

        {!!analysis?.matched?.length && (
          <div className="flex flex-wrap items-center gap-1 text-xs">
            <span className="mr-1 font-mono text-muted-foreground">matched:</span>
            {analysis.matched.slice(0, compact ? 10 : 18).map((k) => (
              <Badge key={k} variant="secondary">
                {k}
              </Badge>
            ))}
            {!!analysis.missing?.length && (
              <>
                <span className="mr-1 ml-2 font-mono text-muted-foreground">gaps (not fabricated):</span>
                {analysis.missing.slice(0, compact ? 6 : 10).map((k) => (
                  <Badge key={k} variant="warning">
                    {k}
                  </Badge>
                ))}
              </>
            )}
          </div>
        )}

        {!!missing.length && (
          <div className="flex flex-col gap-2 rounded-lg border border-warning/40 bg-warning/5 p-3 text-sm">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <b className="text-warning">Missing required form questions ({missing.length})</b>
              <Link href="/rules" className="text-xs text-muted-foreground underline underline-offset-4">
                All confirmed facts
              </Link>
            </div>
            {missing.slice(0, 6).map((m) => (
              <div key={m.label} className="flex flex-wrap items-center gap-2">
                <span className="min-w-44 flex-1 text-xs">
                  {m.label}
                  {!!m.options?.length && (
                    <span className="ml-1 text-muted-foreground">({m.options.slice(0, 4).join(" / ")})</span>
                  )}
                </span>
                <Input
                  aria-label={m.label}
                  placeholder="Confirm answer to save to user.md…"
                  className="h-8 min-w-48 flex-1 text-xs"
                  value={quickAns[m.label] || ""}
                  onChange={(e) => setQuickAns((cur) => ({ ...cur, [m.label]: e.target.value }))}
                />
                <Button size="xs" variant="outline" disabled={!!busy || !(quickAns[m.label] || "").trim()} onClick={() => saveFact(m.label)}>
                  Save fact
                </Button>
              </div>
            ))}
          </div>
        )}

        {resume?.tailored && !compact && (
          <Collapsible>
            <CollapsibleTrigger className="group flex items-center gap-1.5 text-xs font-medium text-muted-foreground hover:text-foreground">
              <ChevronDownIcon className="size-3.5 transition-transform group-data-[state=closed]:-rotate-90" />
              Edit tailored plain-text Markdown ({resume.md_file}) &amp; rebuild PDF
            </CollapsibleTrigger>
            <CollapsibleContent className="mt-2 flex flex-col gap-2">
              <Textarea
                aria-label="Tailored resume Markdown"
                value={draftMd}
                onChange={(e) => setDraft({ key: draftKey, value: e.target.value })}
                className="h-72 overflow-y-auto font-mono text-xs"
              />
              <div className="flex flex-wrap items-center gap-2">
                <Button size="sm" variant="outline" disabled={!!busy || !draftMd.trim()} onClick={() => tailor(draftMd)}>
                  {busy === "rebuild" ? "Rebuilding…" : "Save .md & Rebuild PDF"}
                </Button>
                <span className="text-xs text-muted-foreground">
                  Runs truth &amp; profile-rule guard before compiling.
                </span>
              </div>
            </CollapsibleContent>
          </Collapsible>
        )}
      </CardContent>
    </Card>
  )
}
