"use client"

import * as React from "react"
import Link from "next/link"
import { AlertTriangleIcon, CheckCircle2Icon, ChevronDownIcon, DownloadIcon, FolderOpenIcon, KeyRoundIcon, RefreshCwIcon, SparklesIcon, ZapIcon } from "lucide-react"
import { toast } from "sonner"

import { CopyButton } from "@/components/job-bits"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { api, firstSafeUrl, hasAutofillExtension, launchExtensionApply, refreshAll, useJobOnePassword, useJobPacket, useJobResume } from "@/lib/api"
import type { ApplicationPacket, JobDetail, JobResumeInfo, RevealResult } from "@/lib/types"

const STYLES = ["clean-blue", "cyber-cyan", "minimal-ats"] as const

export function TailoredResumeCard({
  job,
  compact = false,
  batchBusy = false,
  onApply,
}: {
  job: JobDetail
  compact?: boolean
  batchBusy?: boolean
  onApply?: () => void
}) {
  const { data: resume } = useJobResume(job.ref)
  const { data: packet, error: packetError, mutate: reloadPacket } = useJobPacket(job.ref)
  const { data: opJob } = useJobOnePassword(job.ref)
  const [operation, setBusy] = React.useState<string | null>(null)
  const busy = operation || (batchBusy ? "batch" : null)
  const [styleChoice, setStyleChoice] = React.useState<{ ref: string; value: string } | null>(null)
  const [withCover, setWithCover] = React.useState(true)
  const [draft, setDraft] = React.useState<{ key: string; value: string } | null>(null)
  const [quickAns, setQuickAns] = React.useState<Record<string, string>>({})
  const [extReady, setExtReady] = React.useState(false)
  const [prepErrors, setPrepErrors] = React.useState<string[]>([])
  const mountedRef = React.useRef(true)

  React.useEffect(() => {
    mountedRef.current = true
    const check = () => setExtReady(hasAutofillExtension())
    check()
    window.addEventListener("njc-extension-ready", check)
    window.postMessage({ type: "NJC_EXT_PING" }, window.location.origin)
    const t = window.setTimeout(check, 600)
    return () => {
      mountedRef.current = false
      window.removeEventListener("njc-extension-ready", check)
      window.clearTimeout(t)
    }
  }, [])

  const style = styleChoice?.ref === job.ref ? styleChoice.value : resume?.style || "clean-blue"
  const draftKey = `${job.ref}:${resume?.updated_at ?? ""}`
  const draftMd = draft?.key === draftKey ? draft.value : resume?.markdown ?? ""
  const applyUrl = firstSafeUrl(job.apply_url, job.posting_url)
  const revealLabel = resume?.reveal_label || "Show in folder"
  const activeFile = resume?.pdf_file || resume?.md_file || ""
  const displayPath = resume?.client_path || resume?.pdf_path || resume?.md_path || ""
  const clFile = resume?.cover_letter?.pdf_file || ""
  const clDisplayPath = resume?.cover_letter?.client_path || resume?.cover_letter?.pdf_path || ""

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

  const probeForm = async () => {
    setBusy("probe")
    setPrepErrors([])
    try {
      const r = await api<{ ats?: string; questions_count?: number; fill_mode?: string; hand_fill_reasons?: string[]; live?: boolean }>(
        `/api/jobs/${encodeURIComponent(job.ref)}/probe`,
        { method: "POST", body: {} }
      )
      if (r.live === false) {
        toast.error(`Posting appears closed: ${r.hand_fill_reasons?.[0] || "not found"}`)
      } else if (r.fill_mode === "hand_fill") {
        toast.warning(`Pre-connect probe: HAND FILL NEEDED (${r.hand_fill_reasons?.[0] || r.ats || "check form"})`)
      } else {
        toast(`Probed ${r.ats || "form"} · ${r.questions_count || 0} fields mapped (${r.fill_mode || "ready"})`)
      }
      await refreshAll()
    } catch {
    } finally {
      setBusy(null)
    }
  }

  const draftAiAnswers = async () => {
    setBusy("ai")
    setPrepErrors([])
    try {
      const r = await api<{ ok?: boolean; count?: number; saved?: number; used_llm?: boolean; model?: string; llm_error?: string }>(
        `/api/jobs/${encodeURIComponent(job.ref)}/draft-answers`,
        { method: "POST", body: { force: true, include_why_company: true } }
      )
      if (r.llm_error) {
        toast.warning(`Drafted ${r.count || 0} answers via fallback (${r.llm_error})`)
      } else {
        toast.success(`Drafted ${r.count || 0} grounded AI answer${r.count === 1 ? "" : "s"}${r.model ? ` (${r.model})` : ""}`)
      }
      await refreshAll()
    } catch {
    } finally {
      setBusy(null)
    }
  }

  const tailor = async (editedMd?: string) => {
    setBusy(editedMd ? "rebuild" : "tailor")
    setPrepErrors([])
    try {
      const r = await api<JobResumeInfo>(`/api/jobs/${encodeURIComponent(job.ref)}/resume/tailor`, {
        method: "POST",
        body: {
          style,
          cover_letter: withCover,
          render_pdf: true,
          reveal: false,
          ...(editedMd ? { markdown: editedMd } : {}),
        },
      })
      const errs: string[] = []
      if (r.pdf_error) errs.push(`CV PDF failed: ${r.pdf_error}`)
      if (r.cover_letter_pdf_error) errs.push(`Cover Letter PDF failed: ${r.cover_letter_pdf_error}`)
      setPrepErrors(errs)
      if (errs.length) {
        toast.error(errs.join(" · "))
      } else {
        const clPart = r.cover_letter?.pdf_file ? ` + ${r.cover_letter.pdf_file}` : ""
        toast(`Built ${r.pdf_file || r.md_file}${clPart}`)
      }
      await refreshAll()
    } catch {
    } finally {
      setBusy(null)
    }
  }

  const launch = async (prepared: ApplicationPacket) => {
    const targetUrl = firstSafeUrl(prepared.apply_url)
    if (targetUrl === "#" || !prepared.readiness.ready_for_autofill || prepared.ref !== job.ref) {
      toast.warning(prepared.stop_reasons?.[0] || "Check the application before autofilling.")
      return
    }
    const res = await launchExtensionApply({ ref: job.ref, applyUrl: targetUrl, singleTab: true })
    if (!mountedRef.current) return
    if (!res.ok) {
      toast.warning(res.error || "Check the extension and try again.")
      return
    }
    onApply?.()
    toast.success(`Opened ${job.company}. Check the form for the autofill result.`)
  }

  const prepareAndApply = async (autoLaunch: boolean) => {
    if (busy) return
    setBusy(autoLaunch ? "apply" : "prepare")
    setPrepErrors([])
    try {
      if (autoLaunch && packet?.readiness.ready_for_autofill) {
        await launch(packet)
        return
      }
      const r = await api<{
        ok: boolean
        blocked?: boolean
        live?: boolean
        errors?: string[]
        warnings?: string[]
        resume?: JobResumeInfo
        packet?: ApplicationPacket
      }>(`/api/jobs/${encodeURIComponent(job.ref)}/prepare`, {
        method: "POST",
        body: { crawl: true, tailor: true, style, cover_letter: withCover, render_pdf: true, force_answers: false },
      })
      if (mountedRef.current) setPrepErrors(r.errors || [])
      if (r.live === false) toast.error("This posting is closed.")
      else if (!r.ok) toast.error(r.errors?.[0] || "Could not build the application documents.")
      else if (!r.packet || r.blocked || !r.packet.readiness.ready_for_autofill) {
        toast.warning(r.packet?.stop_reasons?.[0] || "Review the application before filling.")
      } else if (autoLaunch && mountedRef.current) {
        // A successful prepare can remove the role from the current filter during revalidation.
        await launch(r.packet)
      } else {
        toast.success(`Prepared ${job.company} for review`)
      }
      if (r.warnings?.length) toast.warning(r.warnings[0])
      await refreshAll()
    } catch {
      // The API client displays the error and keeps this role available for retry.
    } finally {
      if (mountedRef.current) setBusy(null)
    }
  }

  const saveFact = async (label: string, preset?: string) => {
    const val = (preset ?? quickAns[label] ?? "").trim()
    if (!val) return
    setBusy("fact")
    try {
      await api("/api/profile/facts", { method: "POST", body: { q: label, a: val } })
      setQuickAns((cur) => ({ ...cur, [label]: "" }))
      toast("Saved as a reusable answer")
      await refreshAll()
    } catch {
    } finally {
      setBusy(null)
    }
  }

  const clearHandFillFlag = async () => {
    setBusy("clear-hf")
    setPrepErrors([])
    try {
      await api(`/api/jobs/${encodeURIComponent(job.ref)}`, {
        method: "PATCH",
        body: { hand_fill_needed: false, hand_fill_reason: "", clear_hand_fill: true },
      })
      toast("Cleared Hand Fill flag")
      await refreshAll()
    } catch {
    } finally {
      if (mountedRef.current) setBusy(null)
    }
  }

  const analysis = resume?.analysis
  const guard = resume?.guard
  const readiness = packet?.readiness
  const missing = packet?.missing_facts ?? []
  const pendingAiReviews = packet?.pending_ai_reviews ?? []
  const ruleWarnings = packet?.rule_warnings ?? []
  const humanGates = (packet?.human_gates ?? []).filter((g) => g.kind !== "submit")
  const handFillNeeded = Boolean(packet?.hand_fill_needed || job.hand_fill_needed || prepErrors.length > 0)
  const handFillReasons = [...new Set([...prepErrors, ...(packet?.hand_fill_reasons ?? []), ...(job.hand_fill_reason ? [job.hand_fill_reason] : [])])]
  const lastFill = packet?.last_fill_report || job.last_fill_report
  const opIdent = packet?.onepassword_identity || job.onepassword_identity || ""
  const nameMode = packet?.identity?.name_mode
  const opMatches = opJob?.portal_logins?.matches ?? []
  const showPortalLoginCard = Boolean(
    opMatches.length > 0 ||
      opJob?.needs_login ||
      packet?.form_probe?.needs_login ||
      handFillReasons.some((r) => /login|sign-?in|1password/i.test(r))
  )

  const ready = Boolean(readiness?.ready_for_autofill && !packetError)
  const active = job.status === "To apply" && !job.company_paused && !packet?.blocker_tags?.includes("closed")
  const status = packetError ? "Check failed" : !packet ? "Checking…" : ready ? "Ready to fill"
    : packet.blocker_tags?.includes("closed") ? "Closed" : !active ? "Inactive"
    : handFillNeeded ? "Manual step" : packet.can_prepare ? "Needs prep" : "Needs review"
  const steps = [
    { label: "Job description", done: readiness?.has_jd },
    { label: "Tailored resume", done: readiness?.has_tailored_resume && guard?.ok !== false },
    { label: "Cover letter", done: readiness?.has_cover_letter_pdf },
    { label: readiness?.total_required ? `${readiness.resolved_required}/${readiness.total_required} required` : "Form fields",
      done: readiness?.has_questions && readiness.resolved_required === readiness.total_required },
  ]
  return (
    <Card size={compact ? "sm" : undefined} className={handFillNeeded ? "ring-destructive/50" : undefined}>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2">
          <span className="text-lg">Application</span>
          <Badge variant={ready ? "success" : handFillNeeded || packetError ? "destructive" : "warning"}>{status}</Badge>
          {analysis?.coverage_pct != null && <Badge variant="secondary">Keyword match {analysis.coverage_pct}%</Badge>}
          {extReady ? <span className="ml-auto text-xs text-mint">Extension connected</span> : (
            <Link href="/identity" className="ml-auto text-xs text-mint hover:underline">Set up autofill →</Link>
          )}
        </CardTitle>
        <CardDescription>
          {packetError ? "Could not load application checks." : ready
            ? extReady ? "Autofill stops for your review and consent." : "Documents are ready. Fill the form manually or connect the extension."
            : resume?.is_example ? "Sample resume in use. Add your master resume in Data & API."
            : !packet ? "Checking documents and answers…"
            : packet.can_prepare ? "Build a resume, cover letter and answers for this role."
            : packet.stop_reasons?.[0] || "Review the documents and answers for this role."}
        </CardDescription>
      </CardHeader>

      <CardContent className="flex min-w-0 flex-col gap-3">
        <ul aria-label="Application checklist" className="grid grid-cols-2 gap-2 border-y py-3 text-xs sm:flex sm:flex-wrap sm:gap-x-4">
          {steps.map(({label, done}) => (
            <li key={label} className="flex items-center gap-1.5">
              <span className="sr-only">{done ? "Available" : "Not available"}</span>
              {done ? <CheckCircle2Icon className="size-4 shrink-0 text-mint" /> : <span className="size-3.5 shrink-0 rounded-full border border-muted-foreground/70" />}
              {label}
            </li>
          ))}
        </ul>
        <div className="flex flex-wrap items-center gap-2 max-sm:-order-1">
          {packetError ? (
            <Button size="sm" onClick={() => void reloadPacket()}>Retry checks</Button>
          ) : (
            <>
              {extReady && active && (ready || packet?.can_prepare) && (
                <Button size="sm" onClick={() => prepareAndApply(true)} disabled={!!busy || applyUrl === "#"}>
                  <ZapIcon />{busy === "apply" ? "Starting…" : ready ? "Autofill for review" : "Prepare & autofill"}
                </Button>
              )}
              {ready && !extReady && (
                <Button asChild size="sm">
                  <a href={firstSafeUrl(packet?.apply_url)} target="_blank" rel="noopener noreferrer" onClick={onApply}>Open form ↗</a>
                </Button>
              )}
              <Button size="sm" variant={ready || extReady && active && packet?.can_prepare ? "outline" : "default"}
                onClick={() => prepareAndApply(false)} disabled={!!busy || !packet || packet.blocker_tags?.includes("closed")}>
                <SparklesIcon />{busy === "prepare" ? "Preparing…" : resume?.tailored ? "Rebuild documents" : "Prepare application"}
              </Button>
            </>
          )}
          <Button size="sm" variant="outline" onClick={probeForm} disabled={!!busy || applyUrl === "#"}>
            <RefreshCwIcon />{busy === "probe" ? "Checking…" : "Check form"}
          </Button>
          <Button size="sm" variant="outline" onClick={draftAiAnswers} disabled={!!busy}>
            {busy === "ai" ? "Drafting…" : "Draft answers"}
          </Button>
        </div>
        {!ready && !!packet?.stop_reasons?.length && !handFillNeeded && (
          <ul className="list-inside list-disc text-xs text-warning empty:hidden">
            {packet.stop_reasons.filter((reason, i) => (packet.can_prepare || i > 0) && !(
              packet.can_prepare && (reason === "Build the tailored resume PDF." || reason === "Build the required cover letter PDF.")
            )).map((reason) => <li key={reason}>{reason}</li>)}
          </ul>
        )}
        {/* LOUD HAND-FILL / ERROR DIAGNOSTIC BANNER */}
        {handFillNeeded && (
          <Alert variant="destructive">
            <AlertDescription className="flex flex-col gap-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="flex items-center gap-1.5 font-bold">
                  <AlertTriangleIcon className="size-4 shrink-0" />
                  Check these items before continuing
                </span>
                <div className="flex items-center gap-1.5">
                  {applyUrl !== "#" && (
                    <Button asChild size="xs" variant="outline">
                      <a href={applyUrl} target="_blank" rel="noopener noreferrer" onClick={onApply}>
                        Open manually ↗
                      </a>
                    </Button>
                  )}
                  <Button size="xs" variant="ghost" onClick={clearHandFillFlag} disabled={!!busy}>
                    Clear flag
                  </Button>
                </div>
              </div>
              {!!handFillReasons.length && (
                <ul className="list-disc space-y-0.5 pl-5 text-xs">
                  {handFillReasons.map((reason, idx) => (
                    <li key={idx}>{reason}</li>
                  ))}
                </ul>
              )}
            </AlertDescription>
          </Alert>
        )}

        {/* LAST AUTOFILL VERIFICATION RESULT (SUCCESS) */}
        {lastFill && lastFill.ok && !handFillNeeded && (
          <div className="flex flex-wrap items-center justify-between gap-2 rounded-lg border border-mint/40 bg-mint/10 px-3 py-2 text-xs">
            <span className="flex items-center gap-1.5 font-medium text-mint">
              <CheckCircle2Icon className="size-4 shrink-0" />
              Autofill verified ({lastFill.at?.replace("T", " ")}): {lastFill.uploaded_count || 0} file(s) attached, {lastFill.filled_count || 0} fields verified. Stopped at Review.
            </span>
          </div>
        )}

        {/* TAILORED CV + COVER LETTER FILES BAR (REMOTE TAILSCALE SAFE!) */}
        {(resume?.tailored || resume?.default_resume_url) && (
          <div className="flex flex-col gap-2 rounded-lg border border-mint/35 bg-accent/45 px-3 py-2.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="min-w-0 flex-1">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-mono text-[11px] uppercase tracking-wider text-muted-foreground">
                    {resume?.tailored ? "Tailored CV" : "Default CV"}
                  </span>
                  <code className="truncate font-mono text-sm font-semibold text-mint" title={displayPath || activeFile}>
                    {activeFile || resume?.default_resume}
                  </code>
                </div>
                {displayPath && (
                  <div className="truncate font-mono text-[11px] text-muted-foreground" title={displayPath}>
                    {displayPath}
                  </div>
                )}
              </div>
              <div className="flex flex-wrap items-center gap-1.5">
                {(resume?.download_url || resume?.default_resume_url) && (
                  <Button asChild size="xs" variant="secondary" className="border border-mint/40 font-semibold">
                    <a href={resume.download_url || resume.default_resume_url || "#"} download={activeFile || undefined}>
                      <DownloadIcon className="size-3" />
                      Download CV PDF
                    </a>
                  </Button>
                )}
                {resume?.pdf_url && (
                  <Button asChild size="xs" variant="outline">
                    <a href={resume.pdf_url} target="_blank" rel="noopener noreferrer">
                      Preview ↗
                    </a>
                  </Button>
                )}
                {displayPath && <CopyButton text={displayPath} label="Copy file path" size="xs" />}
                {resume?.can_reveal && (
                  <Button size="xs" variant="outline" onClick={() => revealFile("resume")} disabled={!!busy}>
                    <FolderOpenIcon className="size-3" />
                    {busy === "reveal" ? "Opening…" : revealLabel}
                  </Button>
                )}
              </div>
            </div>

            {clFile && (
              <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border/50 pt-2">
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-mono text-[11px] uppercase tracking-wider text-muted-foreground">Cover Letter</span>
                    <code className="truncate font-mono text-xs font-semibold text-mint" title={clDisplayPath || clFile}>
                      {clFile}
                    </code>
                  </div>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {resume?.cover_letter?.download_url && (
                    <Button asChild size="xs" variant="secondary" className="border border-mint/30">
                      <a href={resume.cover_letter.download_url} download={clFile}>
                        <DownloadIcon className="size-3" />
                        Download Cover PDF
                      </a>
                    </Button>
                  )}
                  {resume?.cover_letter?.pdf_url && (
                    <Button asChild size="xs" variant="outline">
                      <a href={resume.cover_letter.pdf_url} target="_blank" rel="noopener noreferrer">
                        Preview ↗
                      </a>
                    </Button>
                  )}
                  {resume?.cover_letter?.text && <CopyButton text={resume.cover_letter.text} label="Copy letter" size="xs" />}
                </div>
              </div>
            )}
          </div>
        )}

        {/* STYLE, COVER LETTER TOGGLE & 1PASSWORD IDENTITY STRIP */}
        <div className="flex flex-wrap items-center gap-2 text-xs">
          <div className="flex flex-wrap items-center gap-1 rounded-md border px-1.5 py-0.5">
            <span className="text-muted-foreground">Style</span>
            {STYLES.map((s) => (
              <button
                key={s}
                type="button"
                aria-pressed={s === style}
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
          <label className="flex cursor-pointer items-center gap-1.5 text-muted-foreground">
            <input className="size-4 accent-mint" type="checkbox" checked={withCover} onChange={(e) => setWithCover(e.target.checked)} />
            <span>Include cover letter PDF</span>
          </label>
          {opIdent && (
            <span className="flex min-w-0 flex-wrap items-center gap-1.5 rounded-md border bg-card px-2 py-0.5 font-mono">
              <span className="text-muted-foreground">1Password ({nameMode || "auto"}):</span>
              <b className="text-foreground">{opIdent}</b>
              <CopyButton text={opIdent} label="copy" size="xs" />
            </span>
          )}
        </div>

        {/* FEATURE 2.6: 1PASSWORD PORTAL LOGIN CARD (TITLES & SAFE OP HINT ONLY, NEVER PASSWORDS!) */}
        {showPortalLoginCard && opJob && (
          <div className="flex flex-col gap-1.5 rounded-lg border border-info/40 bg-info/5 px-3 py-2 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <span className="flex items-center gap-1.5 font-semibold text-info">
                <KeyRoundIcon className="size-3.5 shrink-0" />
                1Password Portal Login ({opJob.portal_domain || job.ats || "portal"} · vault {opJob.vault})
              </span>
              <span className="font-mono text-[11px] text-muted-foreground">Passwords stay in local 1Password</span>
            </div>
            {opMatches.length > 0 ? (
              <div className="flex flex-col gap-1">
                {opMatches.slice(0, 3).map((m, idx) => (
                  <div key={idx} className="flex flex-wrap items-center justify-between gap-2 rounded border border-border/60 bg-card/60 px-2 py-1">
                    <div className="min-w-0 truncate">
                      <b className="text-foreground">{m.title}</b>
                      {m.vault && <span className="ml-1.5 font-mono text-muted-foreground">({m.vault})</span>}
                    </div>
                    {m.op_hint && <CopyButton text={m.op_hint} label="Copy op hint" size="xs" />}
                  </div>
                ))}
              </div>
            ) : (
              <div className="flex flex-wrap items-center justify-between gap-2 text-muted-foreground">
                <span>
                  Unlock 1Password in your browser to sign in{opJob.portal_domain ? ` on ${opJob.portal_domain}` : ""}.
                </span>
                {opJob.check_login_command && <CopyButton text={opJob.check_login_command} label="Copy check-login CLI" size="xs" />}
              </div>
            )}
          </div>
        )}

        {/* FEATURE 2.2: FLAGGED AI DRAFTS HELD OUT OF AUTOFILL UNTIL ACCEPTED */}
        {!!pendingAiReviews.length && (
          <div className="flex flex-col gap-2 rounded-lg border border-warning/45 bg-warning/5 p-3 text-xs">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <b className="text-warning">
                Review {pendingAiReviews.length} flagged draft{pendingAiReviews.length === 1 ? "" : "s"} in the answers below before autofill
              </b>
            </div>
            {pendingAiReviews.map((pr, idx) => (
              <div key={idx} className="flex flex-wrap items-start justify-between gap-2 border-t border-warning/20 pt-2 first:border-t-0 first:pt-0">
                <div className="min-w-0 flex-1">
                  <div className="font-medium text-foreground">{pr.q || pr.label}</div>
                  {!!pr.issues?.length && (
                    <div className="mt-0.5 text-warning">{pr.issues.join(" · ")}</div>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}

        {/* RULE WARNINGS & TRUTH GUARD */}
        {guard && !guard.ok && (
          <Alert variant="destructive">
            <AlertDescription>
              <b>Truth / Rule Guard flagged:</b> {guard.issues.join(" · ")}
            </AlertDescription>
          </Alert>
        )}
        {!!ruleWarnings.length && (
          <Alert variant="destructive">
            <AlertDescription>
              <b>Profile Rule Violations ({ruleWarnings.length}):</b>{" "}
              {ruleWarnings.map((w) => `${w.label} (${w.hits.map((h) => h.phrase).join(", ")})`).join(" · ")}
            </AlertDescription>
          </Alert>
        )}

        {/* KEYWORD MATCH / GAPS */}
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

        {/* ALL MISSING REQUIRED FACTS (NO TRUNCATION + CLICKABLE DROPDOWN OPTIONS!) */}
        {!!missing.length && (
          <div className="flex flex-col gap-2 rounded-lg border border-warning/40 bg-warning/5 p-3 text-sm">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <b className="text-warning">Missing required form questions ({missing.length})</b>
              <Link href="/rules" className="text-xs text-muted-foreground underline underline-offset-4">
                All confirmed facts
              </Link>
            </div>
            {missing.map((m) => m.document ? (
              <p key={m.label} className="text-xs">{m.label} requires a separate file. Attach it manually.</p>
            ) : (
              <div key={m.label} className="flex flex-col gap-1.5 border-t border-warning/20 pt-2 first:border-t-0 first:pt-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="min-w-44 flex-1 text-xs font-medium">{m.label}</span>
                  <Input
                    aria-label={m.label}
                    placeholder={m.suggested ? `Suggested: ${m.suggested}` : "Confirm answer to save to user.md…"}
                    className="h-8 min-w-48 flex-1 text-xs"
                    value={quickAns[m.label] ?? ""}
                    onChange={(e) => setQuickAns((cur) => ({ ...cur, [m.label]: e.target.value }))}
                  />
                  <Button
                    size="xs"
                    variant="outline"
                    disabled={!!busy || !quickAns[m.label]?.trim()}
                    onClick={() => saveFact(m.label)}
                  >
                    Save fact
                  </Button>
                </div>
                {!!m.options?.length && (
                  <div className="flex flex-wrap gap-1">
                    {m.options.slice(0, 10).map((opt) => (
                      <button
                        key={opt}
                        type="button"
                        disabled={!!busy}
                        onClick={() => setQuickAns((old) => ({ ...old, [m.label]: opt }))}
                        className="rounded border border-border bg-card px-2 py-0.5 font-mono text-[11px] hover:border-mint hover:text-mint disabled:opacity-50"
                      >
                        {opt}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            ))}
          </div>
        )}

        {/* HUMAN CONSENT / REVIEW GATES */}
        {!!humanGates.length && (
          <div className="rounded-lg border border-border/70 bg-card/60 px-3 py-2 text-xs text-muted-foreground">
            <b className="text-foreground">For your review ({humanGates.length})</b>{" "}
            {humanGates.map((g) => g.label).join(" · ")}
          </div>
        )}

        {/* INLINE TAILORED .MD + COVER LETTER EDITOR (AVAILABLE IN BOTH QUEUE AND JOB PAGE!) */}
        {resume?.tailored && (
          <Collapsible>
            <CollapsibleTrigger className="group flex items-center gap-1.5 text-xs font-medium text-muted-foreground hover:text-foreground">
              <ChevronDownIcon className="size-3.5 transition-transform group-data-[state=closed]:-rotate-90" />
              Edit tailored resume and rebuild PDF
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
                  Checks claims and profile rules before rebuilding.
                </span>
              </div>
            </CollapsibleContent>
          </Collapsible>
        )}
      </CardContent>
    </Card>
  )
}
