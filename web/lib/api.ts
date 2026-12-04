// Typed client for the Python backend (app/server.py). Same origin in production;
// proxied by next.config.ts in development.
import useSWR, { mutate } from "swr"
import { toast } from "sonner"

import type { ApplicationPacket, FeedbackNote, Job, JobDetail, JobResumeInfo, LibraryAnswer, Policy, ProfileInfo, Progress, ResumesOverview, Settings, SkillsInfo } from "@/lib/types"

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string
  ) {
    super(message)
  }
}

type Body = Record<string, unknown> | unknown[] | string

// Like the original UI, a failed request shows a toast and then throws.
export async function api<T = unknown>(
  path: string,
  opts: Omit<RequestInit, "body"> & { body?: Body; quiet?: boolean } = {}
): Promise<T> {
  const { body, headers, quiet, ...rest } = opts
  const r = await fetch(path, {
    ...rest,
    headers: { "content-type": "application/json", ...headers },
    body: body === undefined || typeof body === "string" ? body : JSON.stringify(body),
  })
  if (!r.ok) {
    const text = await r.text()
    let msg = text
    try {
      msg = JSON.parse(text).error ?? text
    } catch {}
    const err = new ApiError(r.status, String(msg).slice(0, 200))
    if (!quiet) toast.error("Error: " + err.message.slice(0, 120))
    throw err
  }
  const ct = r.headers.get("content-type") ?? ""
  return (ct.includes("json") ? r.json() : r.text()) as Promise<T>
}

export const fetcher = <T>(path: string) => api<T>(path, { quiet: true })

// After a write, refetch everything on screen (the original UI reloaded all state too).
export function refreshAll() {
  return mutate((key) => typeof key === "string" && key.startsWith("/api/"))
}

// Links from job data (agents, emails, imports) only open as web or mail links, never javascript: or data:.
export function safeUrl(u: unknown): string {
  const s = String(u ?? "").trim()
  return /^(https?:|mailto:)/i.test(s) ? s : "#"
}

export const STATUSES = [
  "To apply",
  "On hold",
  "Applied",
  "Recruiter screen",
  "Next steps",
  "Interview scheduled",
  "Offer",
  "No response",
  "Rejected",
  "Closed",
  "Withdrawn",
] as const
// Past the application and still alive.
export const MOVING: readonly string[] = ["Recruiter screen", "Next steps", "Interview scheduled", "Offer"]
export type Status = (typeof STATUSES)[number]

// GET /api/stats. Also carries the display settings (app name, brand, logo) the old
// index.html got from server-side {{placeholders}}.
export interface Stats {
  total: number
  by_status: Record<Status, number>
  by_source: Record<string, number>
  per_day: Record<string, number>
  today: string
  app_name: string
  display_name: string
  legal_name: string
  first_name: string
  brand: string
  identity_vault: string
  assistant_name: string
  logo: string
  favicon: string
  default_resume: string
  resume_note: string
  timezone_label: string
  applied_today: number
  goal: number
  streak: number
  funnel: [string, number][]
  upcoming: { ref: string; company: string; at: string }[]
  // `at` is "" when the role has a next action but no follow-up date.
  followups: { ref: string; company: string; at: string; next_action?: string }[]
  stale: { ref: string; company: string; date_applied: string }[]
  // Applied roles move to "No response" after this many quiet days. 0 means off.
  no_response_days?: number
  queued_to_apply?: number
  paused_to_apply?: number
  stretch_to_apply?: number
  applied_all_time?: number
  census?: [string, number][]
  tracked_line?: string
  version?: string
  // First-run checklist (Today page).
  setup?: { example_profile: boolean; example_jobs: number; real_jobs: number; real_applied: number }
}

export const useStats = () => useSWR<Stats>("/api/stats", fetcher)
export const useJobs = () => useSWR<Job[]>("/api/jobs", fetcher)
export const useJob = (ref: string | null) => useSWR<JobDetail>(ref ? "/api/jobs/" + encodeURIComponent(ref) : null, fetcher)
export const useAnswers = () => useSWR<LibraryAnswer[]>("/api/answers", fetcher)
export const useSettings = () => useSWR<Settings>("/api/settings", fetcher)
export const usePolicy = () => useSWR<Policy>("/api/company-policy", fetcher)
export const useFeedback = () => useSWR<FeedbackNote[]>("/api/feedback", fetcher)
export const useProgress = () => useSWR<Progress>("/api/progress", fetcher)
export const useProfile = () => useSWR<ProfileInfo>("/api/profile", fetcher)
export const useSkills = () => useSWR<SkillsInfo>("/api/skills", fetcher)
export const useResumes = () => useSWR<ResumesOverview>("/api/resumes", fetcher)
export const useJobResume = (ref: string | null) =>
  useSWR<JobResumeInfo>(ref ? "/api/jobs/" + encodeURIComponent(ref) + "/resume" : null, fetcher)
export const useJobPacket = (ref: string | null) =>
  useSWR<ApplicationPacket>(ref ? "/api/jobs/" + encodeURIComponent(ref) + "/packet" : null, fetcher)

// Display settings with the original UI's fallbacks.
export function display(s: Stats | undefined) {
  const displayName = s?.display_name || "there"
  return {
    displayName,
    firstName: s?.first_name || displayName,
    legalName: s?.legal_name || displayName,
    logo: s?.logo || "/logo.svg",
    defaultResume: s?.default_resume || "resume.pdf",
    resumeNote: s?.resume_note || "",
    tzLabel: s?.timezone_label ? " " + s.timezone_label : "",
    vaultName: s?.identity_vault || "Identity",
    assistantName: s?.assistant_name || "your assistant",
  }
}
