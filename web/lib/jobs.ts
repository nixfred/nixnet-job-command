// Job rules ported from the original app.js: queues, search, duplicates, calendar links.
import type { Flag, Job, Policy } from "@/lib/types"

export const truthy = (v: Flag) => v === true || v === 1 || v === "true" || v === "1"
export const isStretch = (j: Job | undefined) => !!j && truthy(j.stretch)
export const isHot = (j: Job | undefined) => !!j && truthy(j.hot)
export const isStarred = (j: Job | undefined) => !!j && j.starred === true

export const coKey = (n: unknown) => String(n ?? "").trim().toLowerCase()
export const companyState = (policy: Policy | undefined, name: string) => policy?.companies?.[coKey(name)] ?? null
export const isPaused = (policy: Policy | undefined, name: string) => !!companyState(policy, name)?.paused

export const toApplyQueue = (jobs: Job[], policy: Policy | undefined) =>
  jobs.filter((j) => j.status === "To apply" && !j.company_paused && !isPaused(policy, j.company) && !isStretch(j))
export const stretchApplyQueue = (jobs: Job[]) => jobs.filter((j) => j.status === "To apply" && isStretch(j))

export const CLOSE_REASON = "Not accepting applications"
export const isClosedOff = (j: Job) => j.status === "Closed"
export const canMarkNla = (j: Job) => !["Closed", "Withdrawn", "Rejected"].includes(j.status)

// Search: substring match, then again with spaces and punctuation removed ("neo 4j" finds "Neo4j").
const squash = (t: string) => t.toLowerCase().replace(/[^a-z0-9]+/g, "")
export function jobMatches(j: Job, q: string): boolean {
  if (!q) return true
  const hay = (j.search || [j.ref, j.company, j.role, j.location, j.status, j.remote ?? ""].join(" ")).toLowerCase()
  const needle = q.trim().toLowerCase()
  if (hay.includes(needle)) return true
  const flat = squash(needle)
  if (flat === needle || flat.length < 4) return false
  return squash(hay).includes(flat)
}

// Roles matching a search that are not in the list being searched (applied, closed, paused, other queue).
export function outsideMatches(jobs: Job[], q: string, inList: Job[]) {
  if (!q.trim()) return []
  const have = new Set(inList.map((j) => j.ref))
  return jobs.filter((j) => !have.has(j.ref) && jobMatches(j, q))
}

/* ---------- Duplicates: a role already applied for, by URL or by company + near-identical title ---------- */
const LATER = new Set(["Applied", "Recruiter screen", "Next steps", "Interview scheduled", "Offer", "No response", "Rejected"])
function normUrl(u: string | null | undefined) {
  if (!u) return ""
  try {
    const x = new URL(u, "https://example.invalid")
    return (x.origin + x.pathname).replace(/\/+$/, "").toLowerCase()
  } catch {
    return String(u).split("?")[0].split("#")[0].replace(/\/+$/, "").toLowerCase()
  }
}
const jobUrl = (j: Job) => normUrl(j.apply_url) || normUrl(j.posting_url)
const normRole = (r: string) =>
  String(r || "")
    .toLowerCase()
    .replace(/&/g, " and ")
    .replace(/[^a-z0-9]+/g, " ")
    .trim()
function roleRatio(a: string, b: string) {
  if (!a || !b) return 0
  if (a === b) return 1
  const max = Math.max(a.length, b.length)
  const dp = Array.from({ length: b.length + 1 }, (_, j) => j)
  for (let i = 1; i <= a.length; i++) {
    let prev = dp[0]
    dp[0] = i
    for (let j = 1; j <= b.length; j++) {
      const cur = dp[j]
      dp[j] = a[i - 1] === b[j - 1] ? prev : 1 + Math.min(prev, dp[j], dp[j - 1])
      prev = cur
    }
  }
  return 1 - dp[b.length] / max
}
function roleNear(a: string, b: string) {
  if (!a || !b) return false
  if (a === b) return true
  if (a.includes(b) || b.includes(a)) {
    const shorter = a.length < b.length ? a : b
    return shorter.split(" ").filter(Boolean).length >= 3 || shorter.length >= 20
  }
  const A = new Set(a.split(" ").filter(Boolean))
  const B = new Set(b.split(" ").filter(Boolean))
  let inter = 0
  A.forEach((t) => B.has(t) && inter++)
  const uni = new Set([...A, ...B]).size
  const jacc = uni ? inter / uni : 0
  const ra = roleRatio(a, b)
  return (jacc >= 0.85 && ra >= 0.8) || ra >= 0.95
}
const isLater = (j: Job) => LATER.has(j.status) || (!!j.date_applied && j.status !== "To apply")
export function findDuplicates(job: Job, jobs: Job[]) {
  const url = jobUrl(job)
  const role = normRole(job.role)
  const company = coKey(job.company)
  return jobs.filter((o) => {
    if (o.ref === job.ref || !isLater(o)) return false
    const urlHit = !!url && url === jobUrl(o)
    const roleHit = !!company && company === coKey(o.company) && roleNear(role, normRole(o.role))
    return urlHit || roleHit
  })
}

export function gcalLink(j: Job & { interview_notes?: string | null }) {
  if (!j.interview_at) return ""
  const s = new Date(j.interview_at)
  if (Number.isNaN(s.getTime())) return ""
  const e = new Date(s.getTime() + (j.interview_minutes || 30) * 60000)
  const f = (d: Date) => d.toISOString().replace(/[-:]/g, "").replace(/\.\d{3}/, "")
  const p = new URLSearchParams({
    action: "TEMPLATE",
    text: `Interview: ${j.company}, ${j.role}`,
    dates: `${f(s)}/${f(e)}`,
    details: `Job ${j.ref}. ${j.interview_with || ""}\n${j.posting_url || j.apply_url || ""}\n${j.interview_notes || ""}`,
    location: j.interview_location || "",
  })
  return "https://calendar.google.com/calendar/render?" + p.toString()
}

export const jobHref = (ref: string) => "/job?ref=" + encodeURIComponent(ref)
export const shortTs = (ts: string | null | undefined) => String(ts ?? "").slice(0, 16).replace("T", " ")
export const wordCount = (t: string) => (String(t || "").trim().match(/\S+/g) || []).length
