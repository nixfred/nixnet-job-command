"use client"

import * as React from "react"
import Link from "next/link"
import { ChevronDownIcon } from "lucide-react"
import { toast } from "sonner"

import { CopyButton } from "@/components/job-bits"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { api, refreshAll, useJobPacket, useJobResume } from "@/lib/api"
import type { JobDetail, JobResumeInfo } from "@/lib/types"

const STYLES = ["clean-blue", "cyber-cyan", "minimal-ats"] as const

export function TailoredResumeCard({ job, compact = false }: { job: JobDetail; compact?: boolean }) {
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

  const tailor = async (editedMd?: string) => {
    setBusy(editedMd ? "rebuild" : "tailor")
    try {
      const r = await api<JobResumeInfo>(`/api/jobs/${encodeURIComponent(job.ref)}/resume/tailor`, {
        method: "POST",
        body: {
          style,
          cover_letter: withCover,
          render_pdf: true,
          ...(editedMd ? { markdown: editedMd } : {}),
        },
      })
      toast(r.pdf_file ? `Built ${r.pdf_file}` : `Saved ${r.md_file || "tailored CV"}`)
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
          body: { crawl: true, tailor: true, style, cover_letter: withCover, render_pdf: true },
        }
      )
      if (r.live === false) {
        toast.warning(`Posting appears gone: ${r.crawl?.closed_reason || "not found"}`)
      } else {
        const qn = r.crawl?.questions_count ? `, crawled ${r.crawl.questions_count} form fields` : ""
        toast(`Prepared ${job.ref}${qn}${r.resume?.pdf_file ? ` · ${r.resume.pdf_file}` : ""}`)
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
          <div className="flex flex-wrap items-center gap-1.5">
            <Button size="sm" onClick={prepareAll} disabled={!!busy}>
              {busy === "prepare" ? "Preparing…" : "Prepare all"}
            </Button>
            <Button size="sm" variant="outline" onClick={() => tailor()} disabled={!!busy}>
              {busy === "tailor" ? "Tailoring…" : resume?.tailored ? "Re-tailor CV" : "Tailor CV"}
            </Button>
          </div>
        </CardAction>
      </CardHeader>
      <CardContent className="flex flex-col gap-3">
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
          {resume?.pdf_url && (
            <Button asChild size="xs" variant="outline">
              <a href={resume.pdf_url} target="_blank" rel="noopener noreferrer">
                Open PDF ↗
              </a>
            </Button>
          )}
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
          {resume?.pdf_path && <CopyButton text={resume.pdf_path} label="Copy PDF path" size="xs" />}
          {resume?.cover_letter?.pdf_url && (
            <Button asChild size="xs" variant="outline">
              <a href={resume.cover_letter.pdf_url} target="_blank" rel="noopener noreferrer">
                Cover letter PDF ↗
              </a>
            </Button>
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
