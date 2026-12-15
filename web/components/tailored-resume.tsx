"use client"

import * as React from "react"
import Link from "next/link"
import { AlertTriangleIcon, CheckCircle2Icon, ChevronDownIcon, DownloadIcon, FolderOpenIcon, KeyRoundIcon, RefreshCwIcon, SparklesIcon, ZapIcon } from "lucide-react"
import { toast } from "sonner"

import { CopyButton } from "@/components/job-bits"
import { Alert, AlertDescription } from "@/components/ui/alert"
import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Card, CardAction, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card"
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible"
import { Input } from "@/components/ui/input"
import { Textarea } from "@/components/ui/textarea"
import { api, firstSafeUrl, hasAutofillExtension, launchExtensionApply, refreshAll, useJobOnePassword, useJobPacket, useJobResume } from "@/lib/api"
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
  const { data: opJob } = useJobOnePassword(job.ref)
  const [busy, setBusy] = React.useState<string | null>(null)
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

  // ONE-CLICK PREPARE & APPLY:
  // 1. Pre-connects / probes the real ATS form + builds custom CV PDF + Cover Letter PDF.
  // 2. Fails loudly if PDF rendering failed, posting is closed, or truth/rule guard tripped.
  // 3. Hands off to the NixNet Chrome Extension (if installed) to auto-attach both PDFs and
  //    fill & verify the form, or opens the application URL cleanly with Download PDFs ready.
  const prepareAndApply = async (autoLaunch: boolean) => {
    setBusy(autoLaunch ? "apply" : "prepare")
    setPrepErrors([])
    try {
      const r = await api<{
        ok?: boolean
        blocked?: boolean
        live?: boolean
        live_status?: string
        errors?: string[]
        warnings?: string[]
        crawl?: { ats?: string; closed_reason?: string; questions_count?: number; fill_mode?: string; hand_fill_reasons?: string[] }
        resume?: JobResumeInfo
        ai_answers?: { count?: number; used_llm?: boolean; model?: string; llm_error?: string }
        packet?: { apply_url?: string; hand_fill_needed?: boolean; hand_fill_reasons?: string[]; missing_facts?: { label: string }[] }
      }>(`/api/jobs/${encodeURIComponent(job.ref)}/prepare`, {
        method: "POST",
        body: {
          crawl: true,
          tailor: true,
          style,
          cover_letter: withCover,
          render_pdf: true,
          ai_answers: true,
          force_answers: false,
          reveal: false,
        },
      })
      const errs = [...(r.errors || [])].filter((e) => !/^AI draft fallback:/i.test(e))
      if (r.resume?.pdf_error && !errs.some((e) => e.includes(r.resume!.pdf_error!))) {
        errs.push(`CV PDF failed: ${r.resume.pdf_error}`)
      }
      if (r.resume?.cover_letter_pdf_error && !errs.some((e) => e.includes(r.resume!.cover_letter_pdf_error!))) {
        errs.push(`Cover letter PDF failed: ${r.resume.cover_letter_pdf_error}`)
      }
      if (mountedRef.current) setPrepErrors(errs)
      await refreshAll()
      if (!mountedRef.current) return

      if (r.warnings?.length) {
        toast.warning(r.warnings[0])
      }
      if (r.live === false) {
        toast.error(`STOPPED — Posting appears gone: ${r.crawl?.closed_reason || "closed"}`)
        return
      }
      if (!r.ok) {
        toast.error(`Prep failed loudly: ${errs[0] || "PDF build failed"}`)
        return
      }

      const targetUrl = firstSafeUrl(r.packet?.apply_url, job.apply_url, job.posting_url)
      if (!autoLaunch) {
        const qn = r.crawl?.questions_count ? `, ${r.crawl.questions_count} form fields` : ""
        const cl = r.resume?.cover_letter?.pdf_file ? " + Cover PDF" : ""
        const aiN = r.ai_answers?.count ? ` + ${r.ai_answers.count} AI answers` : ""
        toast(`Prepared ${job.ref}${qn} · ${r.resume?.pdf_file || "CV"}${cl}${aiN}`)
        return
      }

      if (r.blocked || r.packet?.hand_fill_needed || r.crawl?.fill_mode === "hand_fill") {
        const why = r.packet?.hand_fill_reasons?.[0] || r.crawl?.hand_fill_reasons?.[0] || errs[0] || "Manual hand-fill required"
        toast.error(`STOPPED — Hand-fill blocker: ${why}. Review the banner or use Open manually.`)
        return
      }

      if (targetUrl === "#") {
        toast.error("No application URL stored on this role.")
        return
      }
      onApply?.()
      if (extReady) {
        const launch = await launchExtensionApply({ ref: job.ref, applyUrl: targetUrl, prepareFirst: false })
        if (!mountedRef.current) return
        if (launch.ok) {
          toast.success(`Launched ${job.company} — Extension is attaching CV + Cover Letter & autofilling!`)
          return
        }
        toast.warning(`Extension handoff failed (${launch.error || "timeout"}); opening tab directly.`)
      } else {
        toast(`CV + Cover Letter ready! Opening ${job.company} (install the Extension in Settings → 1Password & Autofill for 1-click fill).`)
      }
      window.open(targetUrl, "_blank", "noopener,noreferrer")
    } catch {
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
      toast("Saved to confirmed facts & user.md")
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

  const approveAiDraft = async (q: string) => {
    setBusy("approve-ai")
    try {
      await api(`/api/jobs/${encodeURIComponent(job.ref)}/answers/approve`, {
        method: "POST",
        body: { q },
      })
      toast.success("Approved AI draft for autofill")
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

  const actionButtons = (
    <div className={compact ? "flex flex-wrap items-center gap-2" : "flex flex-wrap items-center justify-end gap-2"}>
      <Button size="sm" variant="outline" onClick={probeForm} disabled={!!busy} title="Pre-connect to the live job URL to inspect ATS & form fields">
        <RefreshCwIcon className="size-3.5" />
        {busy === "probe" ? "Probing…" : "Probe form"}
      </Button>
      <Button size="sm" variant="outline" onClick={draftAiAnswers} disabled={!!busy} title="Pre-scan open-ended form questions and draft grounded answers from your CV">
        <SparklesIcon className="size-3.5" />
        {busy === "ai" ? "Drafting AI…" : "Draft AI answers"}
      </Button>
      <Button size="sm" variant="outline" onClick={() => prepareAndApply(false)} disabled={!!busy}>
        <SparklesIcon className="size-3.5" />
        {busy === "prepare" ? "Building…" : resume?.tailored ? "Rebuild CV+CL" : "Prepare CV+CL"}
      </Button>
      <Button
        size={compact ? "sm" : "default"}
        className="px-4 font-bold"
        onClick={() => prepareAndApply(true)}
        disabled={!!busy || applyUrl === "#"}
      >
        <ZapIcon className="size-4" />
        {busy === "apply" ? "Preparing & Launching…" : extReady ? "Prepare & Autofill ↗" : "Prepare & Apply ↗"}
      </Button>
    </div>
  )

  return (
    <Card size={compact ? "sm" : undefined} className={handFillNeeded ? "border-destructive/50" : undefined}>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2 text-lg">
          <span>Apply Cockpit &amp; Tailored CV</span>
          {resume?.tailored ? (
            <Badge variant="secondary">{analysis?.archetype || "tailored"}</Badge>
          ) : (
            <Badge variant="muted">needs CV</Badge>
          )}
          {resume?.cover_letter?.pdf_file && <Badge variant="secondary">Cover PDF ✓</Badge>}
          {analysis?.coverage_pct != null && <Badge variant="secondary">JD match {analysis.coverage_pct}%</Badge>}
          {readiness && (
            <Badge variant={handFillNeeded ? "destructive" : readiness.ready_for_autofill ? "success" : "warning"}>
              {handFillNeeded
                ? "HAND FILL NEEDED"
                : `Ready ${readiness.score}%${readiness.missing_count ? ` · ${readiness.missing_count} missing` : ""}`}
            </Badge>
          )}
          {extReady ? (
            <Badge variant="success">Extension ✓</Badge>
          ) : (
            <Link href="/identity">
              <Badge variant="outline" className="cursor-pointer hover:border-mint">
                Install Extension →
              </Badge>
            </Link>
          )}
          {guard && !guard.ok && <Badge variant="destructive">Guard warnings ({guard.issues.length})</Badge>}
        </CardTitle>
        <CardDescription>
          One click probes the live ATS form, builds tailored CV + Cover Letter PDFs off your shared NAS resumes folder, and autofills to Review.
          {resume?.is_example && " Using example master.md: add yours in Data & API."}
        </CardDescription>
        {!compact && <CardAction>{actionButtons}</CardAction>}
      </CardHeader>

      <CardContent className="flex flex-col gap-3">
        {compact && actionButtons}
        {/* LOUD HAND-FILL / ERROR DIAGNOSTIC BANNER */}
        {handFillNeeded && (
          <Alert variant="destructive">
            <AlertDescription className="flex flex-col gap-2">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <span className="flex items-center gap-1.5 font-bold">
                  <AlertTriangleIcon className="size-4 shrink-0" />
                  HAND FILL REQUIRED — Automation stopped loudly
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
              Autofill verified ({lastFill.at.replace("T", " ")}): {lastFill.uploaded_count || 0} file(s) attached, {lastFill.filled_count || 0} fields verified. Stopped at Review.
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
                {displayPath && <CopyButton text={displayPath} label="Copy NAS path" size="xs" />}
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
          <div className="flex items-center gap-1 rounded-md border px-1.5 py-0.5">
            <span className="text-muted-foreground">Style:</span>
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
            <input type="checkbox" checked={withCover} onChange={(e) => setWithCover(e.target.checked)} />
            <span>+ Cover Letter PDF</span>
          </label>
          {opIdent && (
            <span className="ml-auto flex items-center gap-1.5 rounded-md border bg-card px-2 py-0.5 font-mono">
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
                AI Drafts Held For Grounding Review ({pendingAiReviews.length}) — excluded from autofill until accepted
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
                <Button
                  size="xs"
                  variant="outline"
                  disabled={!!busy}
                  onClick={() => approveAiDraft(pr.q || pr.label)}
                >
                  Approve for autofill
                </Button>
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
            {missing.map((m) => (
              <div key={m.label} className="flex flex-col gap-1.5 border-t border-warning/20 pt-2 first:border-t-0 first:pt-0">
                <div className="flex flex-wrap items-center gap-2">
                  <span className="min-w-44 flex-1 text-xs font-medium">{m.label}</span>
                  <Input
                    aria-label={m.label}
                    placeholder={m.suggested ? `Suggested: ${m.suggested}` : "Confirm answer to save to user.md…"}
                    className="h-8 min-w-48 flex-1 text-xs"
                    value={quickAns[m.label] ?? m.suggested ?? ""}
                    onChange={(e) => setQuickAns((cur) => ({ ...cur, [m.label]: e.target.value }))}
                  />
                  <Button
                    size="xs"
                    variant="outline"
                    disabled={!!busy || !(quickAns[m.label] ?? m.suggested ?? "").trim()}
                    onClick={() => saveFact(m.label, quickAns[m.label] ?? m.suggested)}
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
                        onClick={() => saveFact(m.label, opt)}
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
            <b className="text-foreground">Human-only gates left for your click ({humanGates.length}):</b>{" "}
            {humanGates.map((g) => g.label).join(" · ")}
          </div>
        )}

        {/* INLINE TAILORED .MD + COVER LETTER EDITOR (AVAILABLE IN BOTH QUEUE AND JOB PAGE!) */}
        {resume?.tailored && (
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
                  Runs truth &amp; profile-rule guard before compiling to shared NAS folder.
                </span>
              </div>
            </CollapsibleContent>
          </Collapsible>
        )}
      </CardContent>
    </Card>
  )
}
