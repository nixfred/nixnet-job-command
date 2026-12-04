// Shapes returned by the Python API (app/server.py). Fields the backend may omit are optional.
import type { Status } from "@/lib/api"

export type Flag = boolean | 0 | 1 | "true" | "false" | "1" | "0" | null | undefined

export interface Answer {
  q: string
  a: string
  required?: boolean
  needs_review?: Flag
  screening?: boolean
  note?: string
  id?: string
  edited?: boolean
}

export interface CustomAnswers {
  items?: Answer[]
  source?: string
  generated_at?: string
  edited_at?: string
}

export interface Contact {
  id: number
  name: string
  title?: string
  role_kind?: string
  location?: string
  tenure?: string
  linkedin_url?: string
  work_email?: string
  fetched_at?: string
}

export interface SavedUrl {
  url: string
  label?: string
  added?: string
}

export interface Screenshot {
  id: string
  filename: string
  caption?: string
  ts: string
}

export interface HistoryEntry {
  ts: string
  field: string
  old?: string | null
  new?: string | null
  actor: string
}

// A dated note on a role: what happened, in your or an agent's words.
export interface ActivityEntry {
  id: number
  date: string
  text: string
  actor: string
  ts?: string
}

export interface FormQuestion {
  label: string
  type?: string
  required?: boolean
  fill?: string
}

// GET /api/jobs (light list). GET /api/jobs/:ref adds the JobDetail fields.
export interface Job {
  ref: string
  company: string
  role: string
  status: Status
  tier?: string | null
  fit_score?: number | null
  queue_rank?: number | null
  location?: string | null
  remote?: string | null
  comp?: string | null
  comp_max?: number | null
  source?: string | null
  source_group?: string | null
  source_url?: string | null
  referrer?: string | null
  referral_date?: string | null
  apply_url?: string | null
  posting_url?: string | null
  ats?: string | null
  posted?: string | null
  date_applied?: string | null
  gmail_receipt_url?: string | null
  receipt_url?: string | null
  interview_at?: string | null
  interview_minutes?: number | null
  interview_with?: string | null
  interview_location?: string | null
  interview_notes?: string | null
  follow_up?: string | null
  next_action?: string | null
  hold_reason?: string | null
  closed_at?: string | null
  closed_reason?: string | null
  stretch?: Flag
  stretch_reason?: string | null
  hot?: Flag
  starred?: boolean
  due_at?: string | null
  due_label?: string | null
  fit_notes?: string | null
  gaps?: string | null
  skills?: string[]
  n_questions?: number
  updated_at?: string
  search?: string
}

export interface JobDetail extends Job {
  jd?: string | null
  requirements?: string | null
  crawled_at?: string | null
  demo_idea?: string | null
  questions?: FormQuestion[]
  answers?: Answer[]
  custom_answers?: CustomAnswers | Answer[] | null
  screenshots?: Screenshot[]
  history?: HistoryEntry[]
  activity?: ActivityEntry[]
  saved_urls?: SavedUrl[]
  who_contacts?: Contact[]
  contacts_live?: boolean
  contacts?: string | null
  onepassword_identity?: string | null
  resume_version?: string | null
  cover_letter?: string | null
  notes?: string | null
  feedback?: string | null
}

// GET /api/profile: what may be said in an application, and the answers already confirmed.
export interface ProfileRule {
  rule: string
  never_say: string[]
  added?: string
  source: "profile.json" | "app" | string
}
export interface ProfileFact {
  q: string
  a: string
  confirmed?: string
  note?: string
  source: "profile.json" | "app" | string
}
export interface ProfileInfo {
  profile: Record<string, unknown>
  rules: ProfileRule[]
  facts: ProfileFact[]
  example_profile: boolean
}

// GET /api/skills
export interface Skill {
  name: string
  summary: string
  when: string
  kind: "find" | "prepare" | "tool"
  path: string
}
export interface SkillsInfo {
  skills: Skill[]
  dir: string
}

// GET /api/answers
export interface LibraryAnswer {
  id: string
  category: string
  question: string
  answer: string
  needs_review?: Flag
  used?: number
}

export interface CompanyLimit {
  company: string
  max_apps: number
  window_days: number
  window_kind: "rolling" | "calendar_month" | string
  policy_url?: string
  note?: string
}

export interface CompanyState extends Partial<CompanyLimit> {
  company: string
  at_cap?: boolean
  skip?: { until?: string | null } | null
  paused?: boolean
  banner?: string
}

// GET /api/company-policy
export interface Policy {
  limits: CompanyLimit[]
  skips: { company: string; until?: string | null }[]
  extras: { company: string; date_applied: string; gmail_receipt_url?: string; receipt_url?: string; note?: string }[]
  companies: Record<string, CompanyState>
  paused_to_apply?: number
}

// GET /api/settings
export interface Settings {
  daily_goal: number
  // First-run checklist flags (any key POSTed to /api/settings comes back here).
  setup_dismissed?: boolean
  setup_goal?: boolean
  setup_identity?: boolean
  identity?: {
    status?: string
    identities: { name: string; use: string }[]
    fields: { label: string; value: string; section?: string }[]
    steps: string[]
  }
}

// GET /api/feedback
export interface FeedbackNote {
  id: number
  ts: string
  kind: string
  text: string
  ref: string | null
}

// GET /api/progress
export interface Progress {
  start_date: string
  today: string
  goal: number
  total: number
  today_count: number
  this_week: number
  streak: number
  best_day: { date: string; count: number } | null
  daily_average: number
  before_reset: number
  days: { date: string; count: number; cumulative: number }[]
  unmapped_extras: unknown[]
}

// GET /api/jobs/:ref/resume and POST /api/jobs/:ref/resume/tailor
export interface ResumeAnalysis {
  archetype?: string
  matched?: string[]
  missing?: string[]
  coverage_pct?: number
}

export interface ResumeGuard {
  ok: boolean
  issues: string[]
}

export interface RevealResult {
  ok: boolean
  path?: string
  file?: string
  engine?: string
  label?: string
  error?: string
  skipped?: boolean
}

export interface JobResumeInfo {
  ref: string
  tailored: boolean
  default_resume?: string
  master_exists?: boolean
  is_example?: boolean
  chrome_available?: boolean
  reveal_label?: string
  revealed?: RevealResult
  styles?: string[]
  style?: string
  stem?: string
  md_file?: string | null
  txt_file?: string | null
  html_file?: string | null
  pdf_file?: string | null
  md_path?: string | null
  pdf_path?: string | null
  pdf_url?: string | null
  html_url?: string | null
  md_url?: string | null
  txt_url?: string | null
  markdown?: string
  analysis?: ResumeAnalysis
  guard?: ResumeGuard
  updated_at?: string
  cover_letter?: {
    md_file?: string | null
    html_file?: string | null
    pdf_file?: string | null
    pdf_path?: string | null
    pdf_url?: string | null
    html_url?: string | null
    text?: string
  } | null
}

// GET /api/jobs/:ref/packet
export interface MissingFact {
  label: string
  type?: string
  options?: string[]
  suggested?: string
  reason?: string
}

export interface ApplicationPacket {
  ref: string
  company: string
  role: string
  ats?: string | null
  apply_url: string
  missing_facts: MissingFact[]
  human_gates: { kind: string; label: string; reason: string }[]
  rule_warnings: { label: string; hits: unknown[] }[]
  readiness: {
    score: number
    has_jd: boolean
    has_questions: boolean
    has_tailored_resume: boolean
    has_custom_answers: boolean
    resolved_required: number
    total_required: number
    missing_count: number
    rule_warnings: number
    ready_for_autofill: boolean
  }
}

// GET /api/resumes
export interface ResumesOverview {
  resumes_dir: string
  master_path: string
  master_exists: boolean
  is_example: boolean
  chrome_available: boolean
  styles: string[]
  master_summary: {
    name: string
    roles: number
    bullets: number
    projects: number
    skill_groups: number
  }
  tailored: JobResumeInfo[]
}
