BEGIN;

-- Running upgrade c4e9a1f27b30 -> d8f3b6a2c915

CREATE TABLE event_queue (
    id SERIAL NOT NULL, 
    organization_id INTEGER, 
    candidate_id INTEGER, 
    kind VARCHAR(30) NOT NULL, 
    idempotency_key VARCHAR(250) NOT NULL, 
    payload JSON NOT NULL, 
    status VARCHAR(12) NOT NULL, 
    attempts INTEGER NOT NULL, 
    available_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    locked_until TIMESTAMP WITHOUT TIME ZONE, 
    last_error VARCHAR(500), 
    result JSON, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    processed_at TIMESTAMP WITHOUT TIME ZONE, 
    CONSTRAINT pk_event_queue PRIMARY KEY (id), 
    CONSTRAINT uq_event_queue_idempotency_key UNIQUE (idempotency_key)
);

CREATE INDEX ix_event_queue_candidate_id ON event_queue (candidate_id);

CREATE INDEX ix_event_queue_due ON event_queue (status, available_at);

CREATE TABLE candidate_email_connections (
    id SERIAL NOT NULL, 
    organization_id INTEGER, 
    candidate_id INTEGER NOT NULL, 
    provider VARCHAR(12) NOT NULL, 
    email_address VARCHAR(320) NOT NULL, 
    status VARCHAR(16) NOT NULL, 
    scopes JSON NOT NULL, 
    access_token_enc TEXT, 
    refresh_token_enc TEXT, 
    token_expires_at TIMESTAMP WITHOUT TIME ZONE, 
    consented_by_id INTEGER, 
    consented_at TIMESTAMP WITHOUT TIME ZONE, 
    revoked_at TIMESTAMP WITHOUT TIME ZONE, 
    revoked_by_id INTEGER, 
    subscription_id VARCHAR(300), 
    subscription_secret_hash VARCHAR(64), 
    subscription_expires_at TIMESTAMP WITHOUT TIME ZONE, 
    last_sync_at TIMESTAMP WITHOUT TIME ZONE, 
    last_success_at TIMESTAMP WITHOUT TIME ZONE, 
    last_error VARCHAR(500), 
    consecutive_failures INTEGER NOT NULL, 
    messages_synced INTEGER NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    CONSTRAINT pk_candidate_email_connections PRIMARY KEY (id), 
    CONSTRAINT fk_candidate_email_connections_candidate_id_candidates FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE CASCADE, 
    CONSTRAINT fk_candidate_email_connections_consented_by_id_users FOREIGN KEY(consented_by_id) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT fk_candidate_email_connections_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE, 
    CONSTRAINT fk_candidate_email_connections_revoked_by_id_users FOREIGN KEY(revoked_by_id) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT uq_email_connections_candidate_provider UNIQUE (candidate_id, provider)
);

CREATE INDEX ix_candidate_email_connections_candidate_id ON candidate_email_connections (candidate_id);

CREATE INDEX ix_candidate_email_connections_organization_id ON candidate_email_connections (organization_id);

CREATE TABLE email_sync_checkpoints (
    id SERIAL NOT NULL, 
    connection_id INTEGER NOT NULL, 
    cursor TEXT, 
    initial_sync VARCHAR(12) NOT NULL, 
    backfill_page_token TEXT, 
    backfill_since TIMESTAMP WITHOUT TIME ZONE, 
    last_full_sync_at TIMESTAMP WITHOUT TIME ZONE, 
    last_incremental_at TIMESTAMP WITHOUT TIME ZONE, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    CONSTRAINT pk_email_sync_checkpoints PRIMARY KEY (id), 
    CONSTRAINT fk_email_sync_checkpoints_connection_id_candidate_email_e138 FOREIGN KEY(connection_id) REFERENCES candidate_email_connections (id) ON DELETE CASCADE, 
    CONSTRAINT uq_email_sync_checkpoints_connection_id UNIQUE (connection_id)
);

CREATE TABLE email_messages (
    id SERIAL NOT NULL, 
    organization_id INTEGER, 
    candidate_id INTEGER NOT NULL, 
    connection_id INTEGER, 
    provider VARCHAR(12) NOT NULL, 
    provider_message_id VARCHAR(300) NOT NULL, 
    thread_id VARCHAR(300), 
    internet_message_id VARCHAR(500), 
    in_reply_to VARCHAR(500), 
    from_address VARCHAR(320), 
    from_name VARCHAR(200), 
    from_domain VARCHAR(200), 
    subject VARCHAR(500), 
    snippet VARCHAR(500), 
    body_excerpt TEXT, 
    received_at TIMESTAMP WITHOUT TIME ZONE, 
    relevance VARCHAR(12) NOT NULL, 
    status VARCHAR(16) NOT NULL, 
    event_type VARCHAR(40), 
    confidence FLOAT, 
    classifier VARCHAR(20), 
    classification JSON, 
    application_id INTEGER, 
    content_hash VARCHAR(64), 
    added_by_id INTEGER, 
    purged_at TIMESTAMP WITHOUT TIME ZONE, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    CONSTRAINT pk_email_messages PRIMARY KEY (id), 
    CONSTRAINT fk_email_messages_added_by_id_users FOREIGN KEY(added_by_id) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT fk_email_messages_application_id_applications FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE SET NULL, 
    CONSTRAINT fk_email_messages_candidate_id_candidates FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE CASCADE, 
    CONSTRAINT fk_email_messages_connection_id_candidate_email_connections FOREIGN KEY(connection_id) REFERENCES candidate_email_connections (id) ON DELETE SET NULL, 
    CONSTRAINT fk_email_messages_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE, 
    CONSTRAINT uq_email_messages_provider_id UNIQUE (candidate_id, provider, provider_message_id)
);

CREATE INDEX ix_email_messages_application_id ON email_messages (application_id);

CREATE INDEX ix_email_messages_candidate_received ON email_messages (candidate_id, received_at);

CREATE INDEX ix_email_messages_candidate_thread ON email_messages (candidate_id, thread_id);

CREATE INDEX ix_email_messages_internet_id ON email_messages (internet_message_id);

CREATE INDEX ix_email_messages_organization_id ON email_messages (organization_id);

CREATE INDEX ix_email_messages_status ON email_messages (status);

CREATE TABLE follow_up_tasks (
    id SERIAL NOT NULL, 
    organization_id INTEGER, 
    candidate_id INTEGER, 
    application_id INTEGER, 
    kind VARCHAR(30) NOT NULL, 
    title VARCHAR(300) NOT NULL, 
    details TEXT NOT NULL, 
    due_at TIMESTAMP WITHOUT TIME ZONE, 
    priority VARCHAR(8) NOT NULL, 
    owner_id INTEGER, 
    status VARCHAR(10) NOT NULL, 
    source_type VARCHAR(30), 
    source_id INTEGER, 
    draft JSON, 
    dedupe_key VARCHAR(200) NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    completed_at TIMESTAMP WITHOUT TIME ZONE, 
    completed_by_id INTEGER, 
    CONSTRAINT pk_follow_up_tasks PRIMARY KEY (id), 
    CONSTRAINT fk_follow_up_tasks_application_id_applications FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE CASCADE, 
    CONSTRAINT fk_follow_up_tasks_candidate_id_candidates FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE CASCADE, 
    CONSTRAINT fk_follow_up_tasks_completed_by_id_users FOREIGN KEY(completed_by_id) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT fk_follow_up_tasks_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE, 
    CONSTRAINT fk_follow_up_tasks_owner_id_users FOREIGN KEY(owner_id) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT uq_follow_up_tasks_dedupe_key UNIQUE (dedupe_key)
);

CREATE INDEX ix_follow_up_tasks_application_id ON follow_up_tasks (application_id);

CREATE INDEX ix_follow_up_tasks_candidate_id ON follow_up_tasks (candidate_id);

CREATE INDEX ix_follow_up_tasks_org_status_due ON follow_up_tasks (organization_id, status, due_at);

CREATE INDEX ix_follow_up_tasks_owner_id ON follow_up_tasks (owner_id);

CREATE TABLE application_event_matches (
    id SERIAL NOT NULL, 
    email_message_id INTEGER NOT NULL, 
    candidate_id INTEGER NOT NULL, 
    application_id INTEGER, 
    method VARCHAR(30) NOT NULL, 
    score FLOAT NOT NULL, 
    signals JSON NOT NULL, 
    decision VARCHAR(16) NOT NULL, 
    decided_by_id INTEGER, 
    decided_at TIMESTAMP WITHOUT TIME ZONE, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    CONSTRAINT pk_application_event_matches PRIMARY KEY (id), 
    CONSTRAINT fk_application_event_matches_application_id_applications FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE CASCADE, 
    CONSTRAINT fk_application_event_matches_candidate_id_candidates FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE CASCADE, 
    CONSTRAINT fk_application_event_matches_decided_by_id_users FOREIGN KEY(decided_by_id) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT fk_application_event_matches_email_message_id_email_messages FOREIGN KEY(email_message_id) REFERENCES email_messages (id) ON DELETE CASCADE, 
    CONSTRAINT uq_event_matches_message_app UNIQUE (email_message_id, application_id)
);

CREATE INDEX ix_application_event_matches_application_id ON application_event_matches (application_id);

CREATE INDEX ix_application_event_matches_email_message_id ON application_event_matches (email_message_id);

CREATE TABLE event_review_queue (
    id SERIAL NOT NULL, 
    organization_id INTEGER, 
    candidate_id INTEGER NOT NULL, 
    email_message_id INTEGER, 
    application_id INTEGER, 
    kind VARCHAR(24) NOT NULL, 
    reason VARCHAR(500) NOT NULL, 
    proposal JSON NOT NULL, 
    status VARCHAR(12) NOT NULL, 
    resolution VARCHAR(40), 
    resolved_by_id INTEGER, 
    resolved_at TIMESTAMP WITHOUT TIME ZONE, 
    dedupe_key VARCHAR(200) NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    CONSTRAINT pk_event_review_queue PRIMARY KEY (id), 
    CONSTRAINT fk_event_review_queue_application_id_applications FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE SET NULL, 
    CONSTRAINT fk_event_review_queue_candidate_id_candidates FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE CASCADE, 
    CONSTRAINT fk_event_review_queue_email_message_id_email_messages FOREIGN KEY(email_message_id) REFERENCES email_messages (id) ON DELETE CASCADE, 
    CONSTRAINT fk_event_review_queue_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE, 
    CONSTRAINT fk_event_review_queue_resolved_by_id_users FOREIGN KEY(resolved_by_id) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT uq_event_review_queue_dedupe_key UNIQUE (dedupe_key)
);

CREATE INDEX ix_event_review_org_status ON event_review_queue (organization_id, status);

CREATE INDEX ix_event_review_queue_candidate_id ON event_review_queue (candidate_id);

CREATE TABLE application_status_history (
    id SERIAL NOT NULL, 
    application_id INTEGER NOT NULL, 
    organization_id INTEGER, 
    candidate_id INTEGER, 
    from_status VARCHAR(30), 
    to_status VARCHAR(30) NOT NULL, 
    changed_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    effective_at TIMESTAMP WITHOUT TIME ZONE, 
    event_id INTEGER, 
    actor_id INTEGER, 
    source VARCHAR(20) NOT NULL, 
    reason VARCHAR(500), 
    is_correction BOOLEAN DEFAULT (false) NOT NULL, 
    CONSTRAINT pk_application_status_history PRIMARY KEY (id), 
    CONSTRAINT fk_application_status_history_actor_id_users FOREIGN KEY(actor_id) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT fk_application_status_history_application_id_applications FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE CASCADE, 
    CONSTRAINT fk_application_status_history_candidate_id_candidates FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE CASCADE, 
    CONSTRAINT fk_application_status_history_event_id_application_events FOREIGN KEY(event_id) REFERENCES application_events (id) ON DELETE SET NULL, 
    CONSTRAINT fk_application_status_history_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);

CREATE INDEX ix_application_status_history_candidate_id ON application_status_history (candidate_id);

CREATE INDEX ix_status_history_app ON application_status_history (application_id, changed_at);

CREATE TABLE assessments (
    id SERIAL NOT NULL, 
    application_id INTEGER NOT NULL, 
    organization_id INTEGER, 
    candidate_id INTEGER, 
    kind VARCHAR(60) NOT NULL, 
    platform VARCHAR(100), 
    link VARCHAR(1000), 
    received_at TIMESTAMP WITHOUT TIME ZONE, 
    deadline_at TIMESTAMP WITHOUT TIME ZONE, 
    status VARCHAR(20) NOT NULL, 
    source_event_id INTEGER, 
    notes TEXT, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    CONSTRAINT pk_assessments PRIMARY KEY (id), 
    CONSTRAINT fk_assessments_application_id_applications FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE CASCADE, 
    CONSTRAINT fk_assessments_candidate_id_candidates FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE CASCADE, 
    CONSTRAINT fk_assessments_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE, 
    CONSTRAINT fk_assessments_source_event_id_application_events FOREIGN KEY(source_event_id) REFERENCES application_events (id) ON DELETE SET NULL
);

CREATE INDEX ix_assessments_application_id ON assessments (application_id);

CREATE INDEX ix_assessments_candidate_id ON assessments (candidate_id);

CREATE INDEX ix_assessments_deadline_at ON assessments (deadline_at);

ALTER TABLE application_events ADD COLUMN organization_id INTEGER;

ALTER TABLE application_events ADD COLUMN candidate_id INTEGER;

ALTER TABLE application_events ADD COLUMN occurred_at TIMESTAMP WITHOUT TIME ZONE;

ALTER TABLE application_events ADD COLUMN event_type VARCHAR(40) DEFAULT 'status_change' NOT NULL;

ALTER TABLE application_events ADD COLUMN source VARCHAR(20) DEFAULT 'manual' NOT NULL;

ALTER TABLE application_events ADD COLUMN effect VARCHAR(20) DEFAULT 'applied' NOT NULL;

ALTER TABLE application_events ADD COLUMN confidence FLOAT;

ALTER TABLE application_events ADD COLUMN evidence JSON;

ALTER TABLE application_events ADD COLUMN email_message_id INTEGER;

ALTER TABLE application_events ADD COLUMN idempotency_key VARCHAR(200);

CREATE INDEX ix_application_events_app_occurred ON application_events (application_id, occurred_at);

CREATE INDEX ix_application_events_candidate ON application_events (candidate_id, occurred_at);

CREATE INDEX ix_application_events_org_id ON application_events (organization_id, id);

ALTER TABLE application_events ADD CONSTRAINT uq_application_events_idempotency_key UNIQUE (idempotency_key);

ALTER TABLE application_events ADD CONSTRAINT fk_application_events_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE;

ALTER TABLE application_events ADD CONSTRAINT fk_application_events_email_message_id_email_messages FOREIGN KEY(email_message_id) REFERENCES email_messages (id) ON DELETE SET NULL;

ALTER TABLE application_events ADD CONSTRAINT fk_application_events_candidate_id_candidates FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE CASCADE;

ALTER TABLE applications ADD COLUMN draft_stage VARCHAR(20);

ALTER TABLE applications ADD COLUMN canonical_job_key VARCHAR(200);

ALTER TABLE applications ADD COLUMN requisition_id VARCHAR(200);

ALTER TABLE applications ADD COLUMN employer_domain VARCHAR(200);

ALTER TABLE applications ADD COLUMN confirmed_at TIMESTAMP WITHOUT TIME ZONE;

ALTER TABLE applications ADD COLUMN confirmation_evidence JSON DEFAULT '[]' NOT NULL;

ALTER TABLE applications ADD COLUMN status_changed_at TIMESTAMP WITHOUT TIME ZONE;

ALTER TABLE applications ADD COLUMN status_effective_at TIMESTAMP WITHOUT TIME ZONE;

ALTER TABLE applications ADD COLUMN last_activity_at TIMESTAMP WITHOUT TIME ZONE;

ALTER TABLE applications ADD COLUMN next_action VARCHAR(300);

ALTER TABLE applications ADD COLUMN next_action_due_at TIMESTAMP WITHOUT TIME ZONE;

CREATE INDEX ix_applications_bidder_status ON applications (bidder_id, status);

CREATE INDEX ix_applications_candidate_status ON applications (candidate_id, status);

CREATE INDEX ix_applications_last_activity ON applications (organization_id, last_activity_at);

CREATE INDEX ix_applications_requisition ON applications (requisition_id);

ALTER TABLE applications ADD CONSTRAINT uq_applications_candidate_job UNIQUE (candidate_id, canonical_job_key);

ALTER TABLE interviews ADD COLUMN organization_id INTEGER;

ALTER TABLE interviews ADD COLUMN candidate_id INTEGER;

ALTER TABLE interviews ADD COLUMN stage VARCHAR(20) DEFAULT 'other' NOT NULL;

ALTER TABLE interviews ADD COLUMN round INTEGER DEFAULT '1' NOT NULL;

ALTER TABLE interviews ADD COLUMN status VARCHAR(20) DEFAULT 'scheduled' NOT NULL;

ALTER TABLE interviews ADD COLUMN timezone VARCHAR(60);

ALTER TABLE interviews ADD COLUMN duration_minutes INTEGER;

ALTER TABLE interviews ADD COLUMN location VARCHAR(500);

ALTER TABLE interviews ADD COLUMN meeting_link VARCHAR(1000);

ALTER TABLE interviews ADD COLUMN contact JSON;

ALTER TABLE interviews ADD COLUMN history JSON DEFAULT '[]' NOT NULL;

ALTER TABLE interviews ADD COLUMN source_event_id INTEGER;

ALTER TABLE interviews ADD COLUMN created_at TIMESTAMP WITHOUT TIME ZONE;

ALTER TABLE interviews ADD COLUMN updated_at TIMESTAMP WITHOUT TIME ZONE;

ALTER TABLE interviews ALTER COLUMN scheduled_at DROP NOT NULL;

CREATE INDEX ix_interviews_candidate_id ON interviews (candidate_id);

CREATE INDEX ix_interviews_scheduled_at ON interviews (scheduled_at);

ALTER TABLE interviews ADD CONSTRAINT fk_interviews_source_event_id_application_events FOREIGN KEY(source_event_id) REFERENCES application_events (id) ON DELETE SET NULL;

ALTER TABLE interviews ADD CONSTRAINT fk_interviews_candidate_id_candidates FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE CASCADE;

ALTER TABLE interviews ADD CONSTRAINT fk_interviews_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE;

UPDATE applications SET status = 'draft', draft_stage = 'shortlisted' WHERE status = 'discovered';

UPDATE applications SET status = 'draft', draft_stage = 'shortlisted' WHERE status = 'shortlisted';

UPDATE applications SET status = 'draft', draft_stage = 'shortlisted' WHERE status = 'assigned';

UPDATE applications SET status = 'draft', draft_stage = 'preparing' WHERE status = 'preparing';

UPDATE applications SET status = 'draft', draft_stage = 'awaiting_review' WHERE status = 'awaiting_review';

UPDATE applications SET status = 'submitted' WHERE status = 'applied';

UPDATE applications SET status = 'screening_requested' WHERE status = 'screening';

UPDATE applications SET status = 'offer_received' WHERE status = 'offer';

UPDATE application_events SET from_status = 'draft' WHERE from_status = 'discovered';

UPDATE application_events SET from_status = 'draft' WHERE from_status = 'shortlisted';

UPDATE application_events SET from_status = 'draft' WHERE from_status = 'assigned';

UPDATE application_events SET from_status = 'draft' WHERE from_status = 'preparing';

UPDATE application_events SET from_status = 'draft' WHERE from_status = 'awaiting_review';

UPDATE application_events SET from_status = 'submitted' WHERE from_status = 'applied';

UPDATE application_events SET from_status = 'screening_requested' WHERE from_status = 'screening';

UPDATE application_events SET from_status = 'offer_received' WHERE from_status = 'offer';

UPDATE application_events SET to_status = 'draft' WHERE to_status = 'discovered';

UPDATE application_events SET to_status = 'draft' WHERE to_status = 'shortlisted';

UPDATE application_events SET to_status = 'draft' WHERE to_status = 'assigned';

UPDATE application_events SET to_status = 'draft' WHERE to_status = 'preparing';

UPDATE application_events SET to_status = 'draft' WHERE to_status = 'awaiting_review';

UPDATE application_events SET to_status = 'submitted' WHERE to_status = 'applied';

UPDATE application_events SET to_status = 'screening_requested' WHERE to_status = 'screening';

UPDATE application_events SET to_status = 'offer_received' WHERE to_status = 'offer';

UPDATE applications SET status_changed_at = updated_at, last_activity_at = updated_at, status_effective_at = COALESCE(applied_at, updated_at);

UPDATE applications SET canonical_job_key = 'posting:' || CAST(COALESCE((SELECT jp.canonical_id FROM job_postings jp WHERE jp.id = applications.posting_id), posting_id) AS TEXT) WHERE posting_id IS NOT NULL;

UPDATE applications SET canonical_job_key = 'app:' || CAST(id AS TEXT) WHERE canonical_job_key IS NULL OR EXISTS (SELECT 1 FROM applications b WHERE b.candidate_id = applications.candidate_id AND b.canonical_job_key = applications.canonical_job_key AND b.id < applications.id);

UPDATE application_events SET occurred_at = at, organization_id = (SELECT a.organization_id FROM applications a WHERE a.id = application_events.application_id), candidate_id = (SELECT a.candidate_id FROM applications a WHERE a.id = application_events.application_id);

UPDATE interviews SET organization_id = (SELECT a.organization_id FROM applications a WHERE a.id = interviews.application_id), candidate_id = (SELECT a.candidate_id FROM applications a WHERE a.id = interviews.application_id);

INSERT INTO application_status_history (application_id, organization_id, candidate_id, from_status, to_status, changed_at, effective_at, event_id, actor_id, source, reason, is_correction) SELECT e.application_id, a.organization_id, a.candidate_id, e.from_status, e.to_status, e.at, e.at, e.id, e.actor_id, 'import', e.note, false FROM application_events e JOIN applications a ON a.id = e.application_id WHERE e.from_status IS NULL OR e.from_status <> e.to_status;

UPDATE alembic_version SET version_num='d8f3b6a2c915' WHERE alembic_version.version_num = 'c4e9a1f27b30';

COMMIT;

