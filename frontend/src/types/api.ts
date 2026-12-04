// Shapes mirror backend/app/api/serializers.py and the route handlers.

export type ISO = string;

export interface Metric {
  value: number | null;
  n: number | null;
  note: string | null;
  unit: string | null;
}

export interface Me {
  id: number;
  email: string;
  is_admin: boolean;
  auth_mode: "local" | "password";
  display_name?: string | null;
}

export type Workplace = "remote" | "hybrid" | "onsite" | "unknown";
export type DiscoveryClass =
  | "baseline"
  | "new_confirmed"
  | "new_unconfirmed"
  | "discovered_late"
  | "reposted"
  | "manual";
export type Confidence = "high" | "medium" | "low" | "none";
export type Eligibility = "eligible" | "ineligible" | "needs_review";
export type PriorityLabel = "apply_now" | "review" | "consider" | "low" | "ineligible";

export interface Freshness {
  discovery_class: DiscoveryClass;
  published_at: ISO | null;
  published_at_source: string | null;
  published_confidence: Confidence;
  last_published_at: ISO | null;
  source_updated_at: ISO | null;
  first_seen_at: ISO;
  last_seen_at: ISO;
  last_verified_at: ISO;
  closed_at: ISO | null;
  update_count: number;
}

export interface Salary {
  min: number | null;
  max: number | null;
  currency: string | null;
  interval: string | null;
  text: string | null;
}

export interface FeedMatch {
  fit_score: number | null;
  priority_score: number | null;
  priority_label: PriorityLabel;
  eligibility: Eligibility;
  matching_skills: string[];
  missing_required: string[];
  bookmarked: boolean;
  stage: string;
  confidence_label?: ConfidenceLabel | null;
}

export type ConfidenceLabel = "high" | "medium" | "low";
export type RoleTrack = "ic" | "management";

export interface Posting {
  id: number;
  title: string;
  company: { id: number; name: string; priority: number };
  source_kind: string | null;
  location: string;
  workplace_type: Workplace;
  employment_type: string;
  department: string | null;
  apply_url: string;
  status: "open" | "closed";
  is_demo: boolean;
  salary: Salary;
  freshness: Freshness;
  duplicate: {
    canonical_id: number | null;
    reposted_from_id: number | null;
    possible_duplicate_of_id: number | null;
    reason: string | null;
  };
}

export interface FeedItem extends Posting {
  skills: string[];
  role_track?: RoleTrack | null;
  match: FeedMatch | null;
}

export interface FeedResponse {
  total: number;
  items: FeedItem[];
  limit: number;
  offset: number;
  generated_at: ISO;
  pending_analysis: number;
  /** Jobs first seen after `count_new_since`, when that was sent. */
  new_count?: number | null;
}

export interface EligibilityCheck {
  check: string;
  status: "pass" | "fail" | "unknown";
  detail: string;
  material: boolean;
}

export interface MatchDetail {
  id: number;
  stage: string;
  eligibility: Eligibility;
  eligibility_checks: EligibilityCheck[];
  fit_score: number | null;
  components: Record<string, number>;
  matching_skills: string[];
  related_skills: { required: string; candidate_has: string; note: string }[];
  missing_required: string[];
  missing_preferred: string[];
  evidence: {
    experience_id: number;
    title: string;
    company: string;
    relevance: number;
    matched_skills: string[];
    highlights: string[];
  }[];
  gaps: string[];
  explanation: string;
  recommended_action: string;
  embedding_similarity: number | null;
  confidence: number | null;
  confidence_label: ConfidenceLabel | null;
  priority_score: number | null;
  priority_label: PriorityLabel;
  priority_factors: {
    factors?: Record<string, number>;
    freshness_note?: string;
    preference_notes?: string[];
    referral?: boolean;
    weights?: Record<string, number>;
    confidence_reasons?: string[];
    track_note?: string;
  };
  llm_assessment: {
    verdict: string;
    summary: string;
    strengths: string[];
    concerns: string[];
    questions_to_verify: string[];
    note?: string;
  } | null;
  scoring_version: string;
  inputs_hash: string;
  bookmarked: boolean;
  dismissed: boolean;
  referral_available: boolean;
  computed_at: ISO;
}

export interface Requirements {
  extractor: string;
  extractor_version: string;
  seniority: string | null;
  role_track?: RoleTrack | null;
  min_years: number | null;
  responsibilities: string[];
  domains: string[];
  remote_scope: string;
  allowed_countries: string[];
  allowed_regions: string[];
  timezone_range: { min: number; max: number } | null;
  work_auth: { countries?: string[]; sponsorship?: string; citizenship_required?: boolean; evidence?: string | null };
  employment_type: string;
  compensation: Record<string, unknown> | null;
  mandatory_qualifications: string[];
  skills: { skill: string; kind: "required" | "preferred"; evidence: string | null }[];
}

export interface JobDetail extends Posting {
  description_html: string;
  description_text: string | null;
  requirements: Requirements | null;
  versions: {
    observed_at: ISO;
    change_type: string;
    changed_fields: string[] | null;
    published_at: ISO | null;
    source_updated_at: ISO | null;
    note: string | null;
  }[];
  duplicates: { id: number; source_kind: string; reason: string | null; apply_url: string }[];
  match?: MatchDetail | null;
  application?: { id: number; status: string } | null;
}

export interface Source {
  id: number;
  company_id: number;
  company_name: string | null;
  kind: string;
  board_token: string;
  feed_url: string;
  region: string;
  enabled: boolean;
  poll_minutes: number;
  status: string;
  baseline_completed_at: ISO | null;
  last_attempt_at: ISO | null;
  last_success_at: ISO | null;
  last_error: string | null;
  consecutive_failures: number;
  next_poll_at: ISO | null;
  disabled_reason?: string | null;
}

export interface Company {
  id: number;
  name: string;
  website: string | null;
  careers_url: string | null;
  industry: string | null;
  headquarters: string | null;
  priority: number;
  notes: string | null;
  is_demo: boolean;
  sources: Source[];
  last_successful_scan: ISO | null;
}

export interface Adapters {
  available: { kind: string; label: string; pollable: boolean; docs_url: string }[];
  planned: { kind: string; reason: string }[];
}

export interface Skill {
  id: number;
  skill: string;
  years: number | null;
  evidence: string | null;
  source: string;
  approved: boolean;
}

export interface Experience {
  id: number;
  company: string;
  title: string;
  start_date: string | null;
  end_date: string | null;
  is_current: boolean;
  location: string | null;
  industry: string | null;
  bullets: string[];
  technologies: string[];
  source: string;
  approved: boolean;
  sort_order: number;
}

export interface WorkAuth {
  country: string;
  status: "citizen" | "permanent_resident" | "work_visa" | "needs_sponsorship";
}

export interface CandidateBase {
  id: number;
  is_demo: boolean;
  label: string;
  full_name: string | null;
  contact: { email?: string; phone?: string; links?: string[] };
  headline: string | null;
  summary: string | null;
  years_experience: number | null;
  current_country: string | null;
  current_city: string | null;
  timezone: string;
  desired_roles: string[];
  target_seniority: string[];
  industries: string[];
  preferred_countries: string[];
  work_arrangements: string[];
  role_tracks?: RoleTrack[];
  employment_types: string[];
  work_authorizations: WorkAuth[];
  salary_min: number | null;
  salary_currency: string | null;
  required_technologies: string[];
  excluded_technologies: string[];
  excluded_companies: string[];
  alert_min_priority: number;
  digest_min_priority: number;
  channels: { email?: string; telegram_chat_id?: string; slack?: boolean };
  created_at: ISO;
  updated_at: ISO;
}

export interface Candidate extends CandidateBase {
  skills: Skill[];
  experiences: Experience[];
}

export interface DraftExperience {
  company: string;
  title: string;
  start_date: string | null;
  end_date: string | null;
  is_current: boolean;
  bullets: string[];
  technologies: string[];
  location: string | null;
}

export interface ResumeDocument {
  id: number;
  filename: string;
  kind: string;
  size_bytes: number;
  sha256: string;
  uploaded_at: ISO;
  review_status: "pending" | "applied" | "discarded";
  extraction: {
    full_name: string | null;
    contact: Record<string, unknown>;
    headline: string | null;
    summary: string | null;
    skills: { skill: string; evidence: string }[];
    experiences: DraftExperience[];
    education: string[];
    certifications: string[];
    years_experience: number | null;
    warnings: string[];
  } | null;
}

export interface ResumeVersion {
  id: number;
  name: string;
  category: string;
  summary: string;
  skills: string[];
  experience_ids: number[];
  education: string[];
  certifications: string[];
  source_document_id: number | null;
  created_at: ISO;
}

export interface ResumeContent {
  name?: string;
  contact?: Record<string, unknown>;
  headline?: string;
  summary?: string;
  skills?: string[];
  experience?: {
    experience_id: number;
    title: string;
    company: string;
    start_date: string | null;
    end_date: string | null;
    is_current: boolean;
    location: string | null;
    bullets: string[];
  }[];
  education?: string[];
  certifications?: string[];
  body?: string;
  answers?: { question: string; answer: string; source: string | null; needs_input: boolean }[];
}

export interface Material {
  id: number;
  candidate_id: number;
  posting_id: number | null;
  resume_version_id: number | null;
  kind: "tailored_resume" | "cover_letter" | "screening_answers" | "outreach_draft" | "interview_prep";
  original: ResumeContent;
  content: ResumeContent;
  verification: { passed?: boolean; issues?: string[]; note?: string; master_ranking?: unknown[] };
  flagged_gaps: string[];
  generator: string;
  status: "draft" | "approved" | "rejected";
  approved_at: ISO | null;
  created_at: ISO;
}

export interface Application {
  id: number;
  candidate_id: number;
  posting_id: number | null;
  company_name: string;
  job_title: string;
  status: string;
  resume_version_id: number | null;
  material_id: number | null;
  application_url: string | null;
  job_published_at: ISO | null;
  applied_at: ISO | null;
  follow_up_at: ISO | null;
  recruiter: { name?: string; email?: string; notes?: string };
  referral_source: string | null;
  source_kind: string | null;
  notes: string | null;
  created_at: ISO;
  updated_at: ISO;
  events: { from: string | null; to: string; at: ISO; note: string | null; actor_id?: number | null;
    occurred_at?: ISO; event_type?: string; source?: string; effect?: string }[];
  interviews: { id: number; scheduled_at: ISO | null; kind: string; notes: string | null; stage?: string; status?: string }[];
  draft_stage?: string | null;
  phase?: string;
  confirmed_at?: ISO | null;
  last_activity_at?: ISO | null;
  next_action?: string | null;
  next_action_due_at?: ISO | null;
  requisition_id?: string | null;
}

export interface Autofill {
  apply_url: string | null;
  note: string;
  fields: Record<string, unknown>;
  material_id: number | null;
}

export interface AlertPayload {
  company: string;
  title: string;
  location: string;
  workplace_type: string;
  published_at: ISO | null;
  published_confidence: Confidence;
  first_seen_at: ISO;
  discovery_class: DiscoveryClass;
  salary: string | null;
  fit_score: number | null;
  priority_score: number | null;
  priority_label: PriorityLabel;
  eligibility: Eligibility;
  matching_skills: string[];
  gaps: string[];
  apply_url: string;
  posting_id: number;
  is_demo: boolean;
}

export interface Alert {
  id: number;
  candidate_id: number;
  posting_id: number;
  kind: "immediate" | "digest";
  priority_score: number;
  payload: AlertPayload;
  created_at: ISO;
  read_at: ISO | null;
}

export interface Delivery {
  id: number;
  alert_id: number | null;
  channel: string;
  status: string;
  attempts: number;
  last_error: string | null;
  subject: string;
  sent_at: ISO | null;
  next_attempt_at: ISO | null;
  created_at: ISO;
}

export interface Dashboard {
  jobs_discovered_today: Metric;
  jobs_discovered_24h: Metric;
  high_priority_24h: Metric;
  average_detection_minutes: Metric;
  applications_today: Metric;
  eligibility: { eligible: number; needs_review: number; ineligible: number };
  priority: Record<string, number>;
  jobs_published_24h?: Metric;
  next_actions?: NextAction[];
  source_problems?: SourceProblem[];
  notifications?: NotificationSummary;
}

export interface NextAction {
  posting_id: number;
  title: string;
  company: string;
  priority_label: PriorityLabel;
  fit_score: number | null;
  eligibility: Eligibility;
  confidence_label: ConfidenceLabel | null;
  recommended_action: string | null;
}

export interface SourceProblem {
  source_id: number;
  company: string;
  kind: string;
  status: string;
  failures: number;
  reason: string | null;
}

export interface NotificationSummary {
  channels: { channel: string; on_profile: boolean; server_ready: boolean }[];
  active: string[];
  last_7_days: Record<string, number>;
  last_problem: string | null;
  unread_alerts: number;
}

export interface Analytics {
  window_days: number;
  dashboard: Dashboard;
  applications_per_day: { date: string; count: number }[];
  avg_posting_to_application_hours: Metric;
  recruiter_response_rate: Metric;
  interview_conversion_rate: Metric;
  offer_conversion_rate: Metric;
  by_source: { source: string; new_jobs: number; applied: number; responses: number; interviews: number }[];
  by_resume_version: { resume_version: string; applied: number; responses: number; interviews: number }[];
  ai: {
    budget: {
      tokens_today: number;
      daily_token_budget: number;
      cost_month_usd: number;
      monthly_cost_cap_usd: number;
      exhausted: boolean;
    };
    by_purpose: { purpose: string; calls: number; tokens: number; cost_usd: number; cache_hits: number }[];
  };
  source_failure_rates: {
    source_id: number;
    kind: string;
    board: string;
    runs: number;
    failed: number;
    failure_rate: number | null;
  }[];
}

export interface Health {
  time: ISO;
  mode: {
    env: string;
    auth_mode: string;
    bind: string;
    local_only: boolean;
    scheduler_in_api: boolean;
    database: string;
    platform?: "vercel" | "self-hosted";
    storage?: string;
    job_scope?: "all" | "remote_us";
  };
  sources: { total: number; by_status: Record<string, number> };
  runs_24h: Record<string, number>;
  postings: { open: number; pending_analysis: number; analysis_failed: number };
  ai: {
    provider: string;
    model: string | null;
    configured: boolean;
    embedding_provider: string;
    budget: Analytics["ai"]["budget"];
    note: string | null;
  };
  channels: { email: boolean; telegram: boolean; slack: boolean };
}

export interface SettingsResponse {
  values: Record<string, unknown>;
  defaults: Record<string, unknown>;
}

export interface SavedSearch {
  id: number;
  name: string;
  filters: Record<string, unknown>;
}

export interface SourceRun {
  id: number;
  started_at: ISO;
  finished_at: ISO | null;
  status: string;
  is_baseline: boolean;
  fetched: number;
  new: number;
  updated: number;
  closed: number;
  reposted: number;
  duplicates: number;
  http_requests: number;
  duration_ms: number | null;
  error: string | null;
}

export interface RefreshResult {
  starter_added: number;
  refreshed: boolean;
  sources: number;
  failed: number;
  new_jobs: number;
  remaining: number;
  sources_total: number;
  pending_analysis: number;
  analysis_progress?: number;
  matching?: { analyzed: number; matched: number; alerts: number; failed: number };
  last_checked_at: string | null;
}

/** What uploading a CV added to the profile. */
export interface AutofillResult {
  filled_fields: string[];
  added_skills: number;
  added_experiences: number;
  created_resume_version: string | null;
  still_needed: string[];
  warnings: string[];
  applied: boolean;
}

export interface ResumeUploadResult extends ResumeDocument {
  autofill: AutofillResult | null;
  candidate: Candidate;
}

export interface Readiness {
  score: number;
  ready: boolean;
  checks: { key: string; done: boolean; label: string; detail: string }[];
  pending_document: { id: number; filename: string; skills: number; experiences: number } | null;
}
