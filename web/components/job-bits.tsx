"use client"

import * as React from "react"
import Link from "next/link"
import { toast } from "sonner"

import { Badge } from "@/components/ui/badge"
import { Button } from "@/components/ui/button"
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip"
import { api, refreshAll, safeUrl, type Status } from "@/lib/api"
import { isHot, isStarred, isStretch, jobHref } from "@/lib/jobs"
import type { Job } from "@/lib/types"
import { cn } from "@/lib/utils"

const STATUS_VARIANT: Record<Status, React.ComponentProps<typeof Badge>["variant"]> = {
  "To apply": "warning",
  "On hold": "secondary",
  Applied: "info",
  "Recruiter screen": "highlight",
  "Next steps": "highlight",
  "Interview scheduled": "success",
  Offer: "solid",
  "No response": "muted",
  Rejected: "muted",
  Closed: "muted",
  Withdrawn: "muted",
}

export function StatusBadge({ status }: { status: Status }) {
  return <Badge variant={STATUS_VARIANT[status] ?? "muted"}>{status}</Badge>
}

export function TierBadge({ tier }: { tier?: string | null }) {
  if (!tier) return null
  return <Badge variant={tier === "A" ? "success" : tier === "B" ? "info" : "secondary"}>TIER {tier}</Badge>
}

function WithTip({ tip, children }: { tip: string; children: React.ReactElement }) {
  return (
    <Tooltip>
      <TooltipTrigger asChild>{children}</TooltipTrigger>
      <TooltipContent>{tip}</TooltipContent>
    </Tooltip>
  )
}

export function JobBadges({ job, paused }: { job: Job; paused?: boolean }) {
  return (
    <>
      {isHot(job) && (
        <WithTip tip={job.due_label || job.due_at || "Hot lead"}>
          <Badge variant="destructive">HOT</Badge>
        </WithTip>
      )}
      {job.hand_fill_needed && (
        <WithTip tip={job.hand_fill_reason || "Autofill failed or site needs manual completion"}>
          <Badge variant="destructive">HAND FILL</Badge>
        </WithTip>
      )}
      {job.has_tailored_cv && !job.hand_fill_needed && (
        <WithTip tip={job.has_cover_letter_pdf ? "Tailored CV + Cover Letter PDFs ready" : "Tailored CV PDF ready"}>
          <Badge variant="secondary">{job.has_cover_letter_pdf ? "CV+CL ✓" : "CV ✓"}</Badge>
        </WithTip>
      )}
      {isStretch(job) && (
        <WithTip tip={job.stretch_reason || "Stretch role"}>
          <Badge variant="highlight">Stretch</Badge>
        </WithTip>
      )}
      {paused && <Badge variant="muted">Paused</Badge>}
      <TierBadge tier={job.tier} />
    </>
  )
}

// A starred role sorts above HOT and above the queue score, so it never gets lost. Writes the real boolean.
export function StarButton({ job, className }: { job: Pick<Job, "ref" | "starred">; className?: string }) {
  const on = isStarred(job as Job)
  return (
    <button
      type="button"
      aria-pressed={on}
      aria-label={on ? "Unstar " + job.ref : "Star " + job.ref}
      title={on ? "Starred: sorts first. Click to unstar." : "Star this role so it sorts first."}
      onClick={async (e) => {
        e.preventDefault()
        e.stopPropagation()
        try {
          await api("/api/jobs/" + encodeURIComponent(job.ref), { method: "PATCH", body: { starred: !on } })
          await refreshAll()
        } catch {}
      }}
      className={cn(
        "shrink-0 text-lg leading-none transition-colors",
        on ? "text-[#f5c542]" : "text-muted-foreground hover:text-[#f5c542]",
        className
      )}
    >
      {on ? "★" : "☆"}
    </button>
  )
}

export function Ref({ children }: { children: React.ReactNode }) {
  return <span className="shrink-0 font-mono text-sm text-muted-foreground">{children}</span>
}

export function JobLink({ job, className }: { job: Pick<Job, "ref" | "company" | "role">; className?: string }) {
  return (
    <Link href={jobHref(job.ref)} className={className ?? "text-success hover:underline"}>
      {job.company} · {job.role}
    </Link>
  )
}

// Links from job data only ever open as http(s) or mailto (safeUrl). Passes other props through,
// so it works as a `Button asChild` child.
export function ExternalLink({ href, className, onClick, ...props }: Omit<React.ComponentProps<"a">, "href"> & { href: unknown }) {
  const url = safeUrl(href)
  const invalid = url === "#"
  return (
    <a
      href={invalid ? undefined : url}
      target={invalid ? undefined : "_blank"}
      rel={invalid ? undefined : "noopener noreferrer"}
      aria-disabled={invalid || undefined}
      onClick={(e) => {
        if (invalid) {
          e.preventDefault()
          return
        }
        onClick?.(e)
      }}
      className={cn(className ?? "text-success hover:underline", invalid && "pointer-events-none opacity-50")}
      {...props}
    />
  )
}

/* ---------- COPY ---------- */
// navigator.clipboard needs a secure context (HTTPS or localhost). Over plain HTTP tailnet or inside
// Radix Dialog focus traps, fall back cleanly without stealing scroll or losing dialog focus.
function execCommandCopy(text: string): boolean {
  const prev = document.activeElement instanceof HTMLElement ? document.activeElement : null
  const host = prev?.closest('[role="dialog"]') ?? document.body
  const ta = document.createElement("textarea")
  ta.value = text
  ta.setAttribute("readonly", "")
  ta.style.position = "fixed"
  ta.style.top = "-1000px"
  ta.style.left = "-1000px"
  host.appendChild(ta)
  ta.focus({ preventScroll: true })
  ta.select()
  ta.setSelectionRange(0, text.length)
  let ok = false
  try {
    ok = document.execCommand("copy")
  } catch {}
  ta.remove()
  try {
    prev?.focus({ preventScroll: true })
  } catch {}
  return ok
}

export async function copyText(text: string) {
  if (navigator.clipboard && window.isSecureContext) {
    try {
      await navigator.clipboard.writeText(text)
      return true
    } catch {
      return execCommandCopy(text)
    }
  }
  return execCommandCopy(text)
}

export function CopyButton({
  text,
  label = "COPY",
  answerId,
  used,
  variant = "outline",
  size = "sm",
  onCopied,
}: {
  text: string | (() => string)
  label?: string
  answerId?: string
  used?: number
  variant?: React.ComponentProps<typeof Button>["variant"]
  size?: React.ComponentProps<typeof Button>["size"]
  onCopied?: () => void
}) {
  const [state, setState] = React.useState<"idle" | "ok" | "fail">("idle")
  const timerRef = React.useRef<number | null>(null)
  React.useEffect(() => () => { if (timerRef.current) window.clearTimeout(timerRef.current) }, [])
  return (
    <Button
      type="button"
      variant={variant}
      size={size}
      className="shrink-0"
      onClick={async () => {
        const ok = await copyText((typeof text === "function" ? text() : text).trim())
        setState(ok ? "ok" : "fail")
        if (timerRef.current) window.clearTimeout(timerRef.current)
        timerRef.current = window.setTimeout(() => setState("idle"), 1200)
        toast(ok ? "Copied to clipboard" : "Select and copy by hand")
        if (ok) onCopied?.()
        if (ok && answerId)
          api("/api/answers/" + encodeURIComponent(answerId), { method: "PATCH", body: { used: (used || 0) + 1 }, quiet: true }).catch(() => {})
      }}
    >
      {state === "ok" ? "Copied ✓" : state === "fail" ? "Copy failed" : label}
    </Button>
  )
}
