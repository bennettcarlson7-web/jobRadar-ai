// Application tracking API types (backend/app/api/routes_tracking.py and routes_mail.py).
type ISO = string;

export interface Rate {
  value: number | null;
  n: number;
  note: string | null;
}

export interface FeedEvent {
  id: number;
  application_id: number;
  candidate_id: number | null;
  candidate: string;
  job_title: string;
  company_name: string;
  event_type: string;
  from: string | null;
  to: string;
  effect: "applied" | "recorded" | "superseded";
  source: string;
  confidence: number | null;
  occurred_at: ISO;
  recorded_at: ISO;
  actor: string | null;
  note: string | null;
}

export interface Connection {
  id: number;
  candidate_id: number;
  candidate?: string;
  provider: "gmail" | "outlook";
  email: string;
  status: "active" | "needs_reauth" | "error" | "revoked";
  last_sync_at: ISO | null;
  last_success_at: ISO | null;
  last_error: string | null;
  push: boolean;
  subscription_expires_at: ISO | null;
  messages_synced: number;
  consented_at?: ISO | null;
  revoked_at?: ISO | null;
  scopes?: string[];
}

export interface Health {
  last_sync_at: ISO | null;
  connections: Connection[];
  queue: { pending: number; failed_retrying: number; dead: number };
  healthy: boolean;
}

export interface Counts {
  open_tasks: number;
  my_tasks: number;
  open_reviews: number;
}

export interface Kpis {
  active_candidates: number;
  active_bidders: number;
  submitted_today: number;
  submitted_this_week: number;
  submitted_in_range: number;
  confirmed: number;
  recruiter_responses: number;
  upcoming_interviews: number;
  pending_assessments: number;
  offers: number;
  rejections: number;
  avg_response_hours: number | null;
  response_rate: Rate;
  interview_conversion: Rate;
  pipeline: Record<string, number>;
}

export interface Dashboard {
  filters: { start: ISO; end: ISO };
  kpis: Kpis;
  feed: FeedEvent[];
  cursor: number;
  health: Health;
  counts: Counts;
  statuses: { key: string; label: string }[];
}

export interface Live {
  cursor: number;
  events: FeedEvent[];
  counts: Counts;
  last_sync_at: ISO | null;
  healthy: boolean;
  server_time: ISO;
}

export interface TrackedRow {
  id: number;
  candidate_id: number;
  candidate: string;
  bidder_id: number | null;
  bidder: string | null;
  company_name: string;
  job_title: string;
  status: string;
  draft_stage: string | null;
  application_url: string | null;
  source: string | null;
  origin: string;
  requisition_id: string | null;
  applied_at: ISO | null;
  confirmed_at: ISO | null;
  last_activity_at: ISO | null;
  next_action: string | null;
  next_action_due_at: ISO | null;
  next_interview_at: ISO | null;
  outcome: string | null;
  resume_version_id: number | null;
  has_confirmation: boolean;
}

export interface BidderPerf {
  user_id: number;
  name: string;
  verified_submissions: number;
  qualified_applications: number;
  applications_per_day: number;
  preparation_quality: number | null;
  recruiter_responses: number;
  response_rate: Rate;
  interview_conversion: Rate;
  median_hours_to_submit: number | null;
  rework: number;
  corrections: number;
  duplicates_prevented: number;
}

export interface CandidateDetail {
  candidate: { id: number; label: string; internal_ref: string | null; headline: string | null;
    authorization_status: string; active: boolean; timezone: string };
  readiness: { score: number; missing: string[] };
  bidders: { user_id: number; name: string | null }[];
  metrics: {
    applications_today: number; confirmed_total: number; pending_responses: number; interviews_scheduled: number;
    technical_assessments: number; offers: number; rejections: number; response_rate: Rate;
    interview_conversion: Rate; total_submitted: number;
  };
  timeline: FeedEvent[];
  permissions: string[];
  is_own_profile: boolean;
}

export interface TimelineEvent {
  id: number;
  from: string | null;
  to: string;
  at: ISO;
  occurred_at: ISO;
  note: string | null;
  actor_id: number | null;
  actor: string | null;
  candidate: string | null;
  details: Record<string, unknown> | null;
  event_type: string;
  source: string;
  effect: string;
  confidence: number | null;
  evidence: { kind: string; subject?: string; from?: string; received_at?: string; field?: string; quote?: string; email_message_id?: number }[];
  email: { id: number; subject: string | null; from: string | null; received_at: ISO | null; provider: string; purged: boolean } | null;
}

export interface InterviewRound {
  id: number;
  application_id: number;
  scheduled_at: ISO | null;
  kind: string;
  stage: string;
  round: number;
  status: string;
  timezone: string | null;
  duration_minutes: number | null;
  location: string | null;
  meeting_link: string | null;
  contact: { name?: string; email?: string; phone?: string } | null;
  notes: string | null;
  history: { at: string; change?: string; from?: string | null; to?: string | null }[];
}

export interface AssessmentItem {
  id: number;
  kind: string;
  platform: string | null;
  link: string | null;
  received_at: ISO | null;
  deadline_at: ISO | null;
  status: string;
  notes: string | null;
}

export interface Timeline {
  application: {
    id: number; candidate_id: number; candidate: string | null; company_name: string; job_title: string;
    status: string; status_label: string; draft_stage: string | null; bidder_id: number | null; bidder: string | null;
    application_url: string | null; source: string | null; posting_id: number | null; canonical_job_key: string | null;
    requisition_id: string | null; employer_domain: string | null; resume_version_id: number | null;
    applied_at: ISO | null; confirmed_at: ISO | null;
    submission: { method: string; reference: string | null; submitted_at: ISO; confirmed_by: number | null } | null;
    confirmation_evidence: { kind: string; ref?: string | number; at?: string; subject?: string }[];
    outcome: string | null; last_activity_at: ISO | null; next_action: string | null; next_action_due_at: ISO | null;
    status_effective_at: ISO | null;
  };
  timeline: TimelineEvent[];
  status_history: { from: string | null; to: string; changed_at: ISO; effective_at: ISO | null; source: string;
    reason: string | null; is_correction: boolean; actor: string | null }[];
  interviews: InterviewRound[];
  assessments: AssessmentItem[];
  allowed_next: string[];
  order: string[];
  terminal: string[];
  can_work: boolean;
  can_correct: boolean;
}

export interface ReviewItem {
  id: number;
  kind: "unmatched" | "ambiguous" | "low_confidence" | "external_confirmation" | "conflict";
  reason: string;
  status: string;
  resolution: string | null;
  candidate_id: number;
  candidate: string | null;
  application_id: number | null;
  proposal: { event_type?: string; target_status?: string | null; employer?: string | null; job_title?: string | null;
    reference?: string | null; needs_submission?: boolean };
  created_at: ISO;
  email: { id: number; subject: string | null; from: string | null; from_name: string | null; received_at: ISO | null;
    excerpt: string; event_type: string | null; confidence: number | null; classifier: string | null; provider: string } | null;
  options: { application_id: number; label: string; status: string; score: number | null }[];
}

export interface Task {
  id: number;
  kind: string;
  kind_label: string;
  title: string;
  details: string;
  due_at: ISO | null;
  priority: "high" | "normal" | "low";
  owner_id: number | null;
  owner: string | null;
  status: "open" | "done" | "dismissed";
  candidate_id: number | null;
  candidate: string | null;
  application_id: number | null;
  draft: { subject: string; body: string; grounded_on: string[]; note: string } | null;
  created_at: ISO;
  completed_at: ISO | null;
}

export interface MailStatus {
  encryption: boolean;
  providers: { gmail: boolean; outlook: boolean };
  push: { gmail: boolean; outlook: boolean };
  initial_sync_days: number;
  retention_days: number;
}

export const EVENT_LABELS: Record<string, string> = {
  created: "Application recorded",
  status_change: "Status changed",
  correction: "Status corrected",
  duplicate_attempt: "Duplicate attempt blocked",
  submission_details: "Submission details",
  application_confirmation: "Confirmation received",
  recruiter_response: "Recruiter response",
  screening_request: "Screening requested",
  interview_invitation: "Interview invitation",
  interview_confirmation: "Interview confirmed",
  assessment_request: "Assessment received",
  interview_reschedule: "Interview rescheduled",
  interview_cancellation: "Interview cancelled",
  final_interview: "Final interview",
  offer: "Offer received",
  rejection: "Rejection received",
  follow_up: "Follow-up",
  unknown: "Email (unclassified)",
  note: "Note",
  recruiter_contact: "Recruiter contact",
  follow_up_sent: "Follow-up sent",
  interview_added: "Interview added",
  assessment_updated: "Assessment updated",
};

export function eventLabel(t: string): string {
  return EVENT_LABELS[t] ?? (t.startsWith("interview_") ? `Interview ${t.slice(10).replace(/_/g, " ")}` : t.replace(/_/g, " "));
}
