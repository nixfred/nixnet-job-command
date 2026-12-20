// Shapes returned by the Python API (app/server.py). Fields the backend may omit are optional.
import type { Status } from "@/lib/api"

export type Flag = boolean | 0 | 1 | "true" | "false" | "1" | "0" | null | undefined

export interface Answer {
  q: string
  a: string
  required?: boolean
  needs_review?: Flag
  approved?: boolean
  approved_at?: string
  ai_drafted?: boolean
  ai_model?: string
  grounding_issues?: string[]
  review_note?: string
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
  has_tailored_cv?: boolean
  can_prepare?: boolean
  company_paused?: boolean
  stop_reasons?: string[]
  has_cover_letter_pdf?: boolean
  hand_fill_needed?: boolean
  hand_fill_reason?: string | null
  fill_mode?: "auto_ready" | "needs_prep" | "needs_answers" | "hand_fill" | string
  blocker_tags?: string[]
  missing_facts_count?: number
  pending_ai_reviews?: number
  has_consent_gates?: boolean
  needs_login?: boolean
  has_bot_gate?: boolean
  updated_at?: string
  search?: string
}

export interface FormProbe {
  ok?: boolean
  method?: string
  ats?: string | null
  live?: boolean | null
  final_url?: string
  questions_count?: number
  has_resume_upload?: boolean
  has_cover_upload?: boolean
  needs_login?: boolean
  has_bot_gate?: boolean
  multi_step?: boolean
  can_autofill?: boolean
  fill_mode?: string
  hand_fill_reasons?: string[]
  probed_at?: string
  error?: string
}

export interface FillReport {
  ok: boolean
  at: string
  actor?: string
  url?: string
  ats?: string
  filled_count?: number
  uploaded_count?: number
  failed_count?: number
  skipped_count?: number
  unmatched_required_count?: number
  filled?: { label?: string; source?: string; method?: string; value?: string }[]
  uploaded?: { label?: string; file?: string }[]
  failed?: { label?: string; error?: string }[]
  unmatched_required?: { label?: string; name?: string; type?: string }[]
  blockers?: { kind?: string; detail?: string }[]
  human_gates?: { kind?: string; label?: string }[]
  reasons?: string[]
  screenshot?: string | null
  submitted?: boolean
}

export interface JobDetail extends Job {
  jd?: string | null
  requirements?: string | null
  crawled_at?: string | null
  form_probe?: FormProbe | null
  last_fill_report?: FillReport | null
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
  default_resume_url?: string | null
  client_resume_root?: string
  master_exists?: boolean
  is_example?: boolean
  chrome_available?: boolean
  can_reveal?: boolean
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
  client_path?: string | null
  pdf_url?: string | null
  download_url?: string | null
  html_url?: string | null
  md_url?: string | null
  txt_url?: string | null
  pdf_error?: string | null
  cover_letter_pdf_error?: string | null
  markdown?: string
  analysis?: ResumeAnalysis
  guard?: ResumeGuard
  updated_at?: string
  cover_letter?: {
    md_file?: string | null
    html_file?: string | null
    pdf_file?: string | null
    pdf_path?: string | null
    client_path?: string | null
    pdf_url?: string | null
    download_url?: string | null
    html_url?: string | null
    md_url?: string | null
    text?: string
    rule_hits?: { phrase: string; rule: string; found?: string }[]
    pdf_result?: { ok?: boolean; error?: string }
  } | null
}

// GET /api/jobs/:ref/packet
export interface MissingFact {
  label: string
  document?: boolean
  type?: string
  options?: string[]
  suggested?: string
  reason?: string
}

export interface MissingArtifact {
  kind: string
  label: string
  reason?: string
}

export interface PacketFieldPlan {
  label: string
  name?: string
  type?: string
  required?: boolean
  action: string
  value?: string
  source?: string
  needs_review?: boolean
  options?: string[]
}

export interface ApplicationPacket {
  ref: string
  stop_reasons?: string[]
  can_prepare?: boolean
  status?: string
  company_paused?: boolean
  company: string
  role: string
  ats?: string | null
  apply_url: string
  onepassword_identity?: string
  identity?: {
    name_mode?: "legal" | "preferred" | string
    onepassword_identity?: string
    full_name?: string
    legal_name?: string
    preferred_name?: string
    email?: string
    phone?: string
    location?: string
  }
  resume?: {
    tailored?: boolean
    filename?: string
    client_path?: string | null
    download_url?: string | null
    pdf_error?: string | null
  }
  cover_letter?: {
    generated?: boolean
    filename?: string | null
    client_path?: string | null
    download_url?: string | null
    text?: string
    pdf_error?: string | null
  }
  field_plan?: PacketFieldPlan[]
  missing_facts: MissingFact[]
  missing_artifacts?: MissingArtifact[]
  pending_ai_reviews?: { label: string; q: string; issues: string[] }[]
  human_gates: { kind: string; label: string; reason: string }[]
  rule_warnings: { label: string; hits: { phrase?: string; rule?: string }[] }[]
  form_probe?: FormProbe | null
  last_fill_report?: FillReport | null
  hand_fill_needed?: boolean
  hand_fill_reasons?: string[]
  blocker_tags?: string[]
  fill_mode?: string
  readiness: {
    score: number
    has_jd: boolean
    has_questions: boolean
    has_tailored_resume: boolean
    has_cover_letter_pdf?: boolean
    has_custom_answers: boolean
    resolved_required: number
    total_required: number
    missing_count: number
    pending_ai_reviews?: number
    rule_warnings: number
    ready_for_autofill: boolean
  }
}

export interface PortalLoginMatch {
  id?: string
  title: string
  vault?: string
  urls?: string[]
  op_hint?: string
}

export interface JobOnePasswordInfo {
  ref: string
  vault: string
  name_mode?: string
  identity?: string
  portal_domain?: string
  needs_login?: boolean
  portal_logins?: {
    available: boolean
    portal_domain?: string
    matches: PortalLoginMatch[]
    reason?: string
  }
  op_status?: {
    installed: boolean
    mode: string
    headless_ready: boolean
    version?: string | null
  }
  client_sync_command?: string
  check_login_command?: string
}

export interface QueueTriage {
  counts: {
    ready: number
    missing_fact: number
    consent_waiting: number
    login_1password: number
    captcha: number
    hand_fill: number
    needs_prep: number
    closed: number
  }
  shared_missing_facts: {
    label: string
    count: number
    refs: string[]
    options?: string[]
    suggested?: string
  }[]
  next_ready: {
    ref: string
    company: string
    role: string
    ats?: string | null
    fit_score?: number | null
    apply_url: string
    posting_url?: string
    has_consent_gates?: boolean
  }[]
  learned_mappings_count: number
}

export interface LearnedMappingsInfo {
  count: number
  mappings: {
    key: string
    label: string
    target_type: "identity" | "fact" | string
    target_key: string
    ats?: string
    hits?: number
    updated_at?: string
  }[]
}

export interface OnePasswordStatus {
  installed: boolean
  binary?: string | null
  version?: string | null
  mode: string
  vault: string
  headless_ready: boolean
  client_sync_command: string
  items: { id?: string; title?: string; vault?: string; updated_at?: string }[]
  error?: string | null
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
