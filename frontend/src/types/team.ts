// Team edition API shapes (backend: app/api/routes_team.py and app/api/routes_work.py).
import type { Application, ISO, JobDetail, Material } from "./api";

export type Role = "manager" | "bidder" | "reviewer" | "candidate";

export interface TeamMe {
  user: { id: number; email: string; display_name: string; is_super_admin: boolean };
  organization: { id: number; name: string } | null;
  role: Role | "none";
  permissions: string[];
  nav: string[];
  organizations: { id: number; name: string; role: Role }[];
  candidate_id: number | null;
  unread_notifications: number;
}

export interface Member {
  user_id: number;
  email: string;
  display_name: string;
  role: Role;
  active: boolean;
  daily_target: number | null;
  open_assignments: number;
  candidate_ids: number[];
  created_at: ISO;
}

export type AssignmentStatus =
  | "unassigned"
  | "assigned"
  | "claimed"
  | "in_progress"
  | "awaiting_review"
  | "ready_to_apply"
  | "completed"
  | "released"
  | "expired";

export interface Assignment {
  id: number;
  status: AssignmentStatus;
  mode: string;
  candidate_id: number;
  candidate: { label: string; internal_ref: string | null } | null;
  posting_id: number;
  title: string;
  company: string;
  apply_url: string;
  published_at: ISO | null;
  published_confidence: string;
  first_seen_at: ISO;
  job_status: string;
  location: string;
  bidder_id: number | null;
  bidder: string | null;
  priority_score: number | null;
  fit_score: number | null;
  priority_label: string | null;
  eligibility: string | null;
  confidence_label: string | null;
  application_id: number | null;
  assigned_at: ISO | null;
  claim_expires_at: ISO | null;
  completed_at: ISO | null;
  due_at: ISO | null;
  released_reason: string | null;
  updated_at: ISO;
}

export interface AssignmentDetail {
  assignment: Assignment;
  job: JobDetail;
  match: {
    eligibility: string;
    eligibility_checks: { check: string; status: string; detail: string }[];
    fit_score: number | null;
    confidence: number | null;
    confidence_label: string | null;
    priority_label: string;
    priority_score: number | null;
    explanation: string;
    matching_skills: string[];
    missing_required: string[];
    missing_preferred: string[];
    evidence: { requirement?: string; candidate_fact?: string; [k: string]: unknown }[];
    gaps: string[];
    recommended_action: string;
  } | null;
  candidate: { id: number; label: string; internal_ref: string | null; headline: string | null; permissions: string[] };
  recommended_resume: { id: number; name: string; category: string } | null;
  materials: TeamMaterial[];
  application: TeamApplication | null;
  history: { at: ISO; action: string; actor_id: number | null; details: Record<string, unknown> }[];
}

export interface TeamMaterial extends Material {
  version: number;
  parent_id: number | null;
  is_draft: boolean;
  application_id: number | null;
}

export interface QualityDimension {
  score: number;
  reason: string;
}

export interface TeamApplication extends Application {
  organization_id: number | null;
  bidder_id: number | null;
  bidder?: string | null;
  candidate_label?: string | null;
  reviewer_id: number | null;
  cover_letter_id: number | null;
  origin: "jobradar" | "external";
  match_snapshot: { fit_score: number | null; confidence_label: string | null; priority_label: string | null;
    eligibility: string | null; missing_required: string[] } | null;
  submission: { method: string; reference: string | null; note: string | null; confirmed_by: number | null;
    submitted_at: ISO; confirmed_at: ISO } | null;
  quality_score: number | null;
  quality: {
    total?: number;
    dimensions?: Record<string, QualityDimension>;
    review_reasons?: string[];
    override?: { score: number; reason: string };
  } | null;
  review_status: "required" | "not_required" | "approved" | "changes_requested" | null;
  rework_count: number;
  duplicate_attempts: number;
  recruiter_response_at: ISO | null;
  first_interview_at: ISO | null;
  last_review?: { decision: string; score: number | null; comments: string | null; at: ISO; reviewer: string | null } | null;
}

export interface Workspace {
  items: Assignment[];
  available: Assignment[];
  urgent: Assignment[];
  deadlines: Assignment[];
  counts: Record<string, number>;
  today: { submitted: number; target: number };
}

export interface TeamMetric {
  value: number | null;
  n: number | null;
  definition: string;
  unit: string | null;
}

export interface BidderRow {
  bidder_id: number;
  name: string;
  assigned_candidates: number;
  assigned_opportunities: number;
  completed_applications: number;
  verified_submissions: number;
  awaiting_review: number;
  quality_score: number | null;
  avg_completion_hours: number | null;
  recruiter_responses: number;
  interviews: number;
  response_rate: number | null;
  cohort_size: number;
  rework_rate: number | null;
  duplicate_attempts: number;
  daily_target: number;
  performance: {
    score: number | null;
    components: Record<string, { score: number | null; why: string }>;
    weights: Record<string, number>;
    note: string;
  };
}

export interface CandidateRow {
  candidate_id: number;
  label: string;
  internal_ref: string | null;
  authorization_status: string;
  active: boolean;
  assigned_bidders: string[];
  readiness: number;
  qualified_opportunities: number;
  applications_submitted: number;
  recruiter_responses: number;
  interviews: number;
  offers: number;
  pipeline: Record<string, number>;
}

export interface Breakdown {
  key: string;
  submitted: number;
  quality: number | null;
  cohort: number;
  responses: number;
  response_rate: number | null;
}

export interface Overview {
  range: { start: ISO; end: ISO };
  kpis: Record<string, TeamMetric>;
  pipeline: Record<string, number>;
  bidders: BidderRow[];
  candidates: CandidateRow[];
  breakdowns: Record<string, Breakdown[]>;
  role_families?: string[];
  submissions_per_day?: { date: string; count: number }[];
  period?: string;
}

export interface TeamCandidate {
  id: number;
  label: string;
  internal_ref: string | null;
  headline: string | null;
  authorization_status: "pending" | "authorized" | "revoked";
  active: boolean;
  daily_target: number | null;
  user_id: number | null;
  consent_note: string | null;
  readiness: number;
  missing: string[];
  bidder_ids: number[];
  skills_count: number;
  experience_count: number;
}

export interface InAppNotification {
  id: number;
  kind: string;
  title: string;
  body: string;
  link: string | null;
  created_at: ISO;
  read_at: ISO | null;
}

export interface Policy {
  auto_assign: boolean;
  pool_min_priority: string;
  pool_max_age_days: number;
  claim_ttl_hours: number;
  stale_after_hours: number;
  max_open_per_bidder: number;
  daily_target_default: number;
  review: { first_applications: number; low_confidence: boolean; missing_mandatory: boolean; sample_percent: number;
    after_rejection: boolean };
  quality_weights: Record<string, number>;
  low_quality_threshold: number;
  performance_weights: Record<string, number>;
  response_cohort_days: number;
  min_sample: number;
}

export interface JobCandidateMatch {
  candidate_id: number;
  label: string;
  internal_ref: string | null;
  eligibility: string;
  fit_score: number | null;
  confidence_label: string | null;
  priority_label: string;
  priority_score: number | null;
  missing_required: string[];
  application: { id: number; status: string } | null;
  assignment: { id: number; status: string; bidder_id: number | null } | null;
}

export type { Application };
