BEGIN;

-- Running upgrade b7c1e2d4a9f0 -> c4e9a1f27b30

CREATE TABLE organizations (
    id SERIAL NOT NULL, 
    name VARCHAR(200) NOT NULL, 
    slug VARCHAR(80) NOT NULL, 
    settings JSON NOT NULL, 
    is_active BOOLEAN NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    CONSTRAINT pk_organizations PRIMARY KEY (id), 
    CONSTRAINT uq_organizations_slug UNIQUE (slug)
);

CREATE TABLE audit_events (
    id SERIAL NOT NULL, 
    organization_id INTEGER, 
    actor_id INTEGER, 
    category VARCHAR(20) NOT NULL, 
    action VARCHAR(40) NOT NULL, 
    entity_type VARCHAR(30), 
    entity_id INTEGER, 
    details JSON NOT NULL, 
    at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    CONSTRAINT pk_audit_events PRIMARY KEY (id), 
    CONSTRAINT fk_audit_events_actor_id_users FOREIGN KEY(actor_id) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT fk_audit_events_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE
);

CREATE INDEX ix_audit_events_actor_id ON audit_events (actor_id);

CREATE INDEX ix_audit_events_at ON audit_events (at);

CREATE INDEX ix_audit_events_entity ON audit_events (entity_type, entity_id);

CREATE INDEX ix_audit_events_organization_id ON audit_events (organization_id);

CREATE TABLE notifications (
    id SERIAL NOT NULL, 
    organization_id INTEGER, 
    user_id INTEGER NOT NULL, 
    kind VARCHAR(40) NOT NULL, 
    title VARCHAR(300) NOT NULL, 
    body TEXT NOT NULL, 
    link VARCHAR(300), 
    entity_type VARCHAR(30), 
    entity_id INTEGER, 
    dedupe_key VARCHAR(200) NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    read_at TIMESTAMP WITHOUT TIME ZONE, 
    CONSTRAINT pk_notifications PRIMARY KEY (id), 
    CONSTRAINT fk_notifications_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE, 
    CONSTRAINT fk_notifications_user_id_users FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    CONSTRAINT uq_notifications_dedupe_key UNIQUE (dedupe_key)
);

CREATE INDEX ix_notifications_created_at ON notifications (created_at);

CREATE INDEX ix_notifications_user_unread ON notifications (user_id, read_at);

CREATE TABLE organization_memberships (
    id SERIAL NOT NULL, 
    organization_id INTEGER NOT NULL, 
    user_id INTEGER NOT NULL, 
    role VARCHAR(20) NOT NULL, 
    active BOOLEAN NOT NULL, 
    daily_target INTEGER, 
    preferences JSON NOT NULL, 
    invited_by_id INTEGER, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    CONSTRAINT pk_organization_memberships PRIMARY KEY (id), 
    CONSTRAINT fk_organization_memberships_invited_by_id_users FOREIGN KEY(invited_by_id) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT fk_organization_memberships_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE, 
    CONSTRAINT fk_organization_memberships_user_id_users FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    CONSTRAINT uq_org_memberships_org_user UNIQUE (organization_id, user_id)
);

CREATE INDEX ix_organization_memberships_organization_id ON organization_memberships (organization_id);

CREATE INDEX ix_organization_memberships_user_id ON organization_memberships (user_id);

CREATE TABLE candidate_bidder_assignments (
    id SERIAL NOT NULL, 
    organization_id INTEGER NOT NULL, 
    candidate_id INTEGER NOT NULL, 
    user_id INTEGER NOT NULL, 
    assigned_by_id INTEGER, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    CONSTRAINT pk_candidate_bidder_assignments PRIMARY KEY (id), 
    CONSTRAINT fk_candidate_bidder_assignments_assigned_by_id_users FOREIGN KEY(assigned_by_id) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT fk_candidate_bidder_assignments_candidate_id_candidates FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE CASCADE, 
    CONSTRAINT fk_candidate_bidder_assignments_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE, 
    CONSTRAINT fk_candidate_bidder_assignments_user_id_users FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE, 
    CONSTRAINT uq_candidate_bidder UNIQUE (candidate_id, user_id)
);

CREATE INDEX ix_candidate_bidder_assignments_candidate_id ON candidate_bidder_assignments (candidate_id);

CREATE INDEX ix_candidate_bidder_assignments_organization_id ON candidate_bidder_assignments (organization_id);

CREATE INDEX ix_candidate_bidder_assignments_user_id ON candidate_bidder_assignments (user_id);

CREATE TABLE application_reviews (
    id SERIAL NOT NULL, 
    organization_id INTEGER, 
    application_id INTEGER NOT NULL, 
    reviewer_id INTEGER, 
    kind VARCHAR(20) NOT NULL, 
    decision VARCHAR(20) NOT NULL, 
    scores JSON NOT NULL, 
    score FLOAT, 
    reasons JSON NOT NULL, 
    comments TEXT, 
    evidence JSON NOT NULL, 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    CONSTRAINT pk_application_reviews PRIMARY KEY (id), 
    CONSTRAINT fk_application_reviews_application_id_applications FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE CASCADE, 
    CONSTRAINT fk_application_reviews_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE, 
    CONSTRAINT fk_application_reviews_reviewer_id_users FOREIGN KEY(reviewer_id) REFERENCES users (id) ON DELETE SET NULL
);

CREATE INDEX ix_application_reviews_application_id ON application_reviews (application_id);

CREATE TABLE job_assignments (
    id SERIAL NOT NULL, 
    organization_id INTEGER NOT NULL, 
    candidate_id INTEGER NOT NULL, 
    posting_id INTEGER NOT NULL, 
    match_id INTEGER, 
    application_id INTEGER, 
    bidder_id INTEGER, 
    status VARCHAR(20) NOT NULL, 
    mode VARCHAR(10) NOT NULL, 
    priority_score FLOAT, 
    fit_score FLOAT, 
    assigned_by_id INTEGER, 
    assigned_at TIMESTAMP WITHOUT TIME ZONE, 
    claimed_at TIMESTAMP WITHOUT TIME ZONE, 
    claim_expires_at TIMESTAMP WITHOUT TIME ZONE, 
    started_at TIMESTAMP WITHOUT TIME ZONE, 
    completed_at TIMESTAMP WITHOUT TIME ZONE, 
    due_at TIMESTAMP WITHOUT TIME ZONE, 
    released_reason VARCHAR(300), 
    created_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    updated_at TIMESTAMP WITHOUT TIME ZONE NOT NULL, 
    CONSTRAINT pk_job_assignments PRIMARY KEY (id), 
    CONSTRAINT fk_job_assignments_application_id_applications FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE SET NULL, 
    CONSTRAINT fk_job_assignments_assigned_by_id_users FOREIGN KEY(assigned_by_id) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT fk_job_assignments_bidder_id_users FOREIGN KEY(bidder_id) REFERENCES users (id) ON DELETE SET NULL, 
    CONSTRAINT fk_job_assignments_candidate_id_candidates FOREIGN KEY(candidate_id) REFERENCES candidates (id) ON DELETE CASCADE, 
    CONSTRAINT fk_job_assignments_match_id_job_matches FOREIGN KEY(match_id) REFERENCES job_matches (id) ON DELETE SET NULL, 
    CONSTRAINT fk_job_assignments_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE, 
    CONSTRAINT fk_job_assignments_posting_id_job_postings FOREIGN KEY(posting_id) REFERENCES job_postings (id) ON DELETE CASCADE
);

CREATE INDEX ix_job_assignments_bidder_status ON job_assignments (bidder_id, status);

CREATE INDEX ix_job_assignments_candidate_id ON job_assignments (candidate_id);

CREATE INDEX ix_job_assignments_org_status ON job_assignments (organization_id, status);

CREATE INDEX ix_job_assignments_posting_id ON job_assignments (posting_id);

CREATE UNIQUE INDEX uq_job_assignments_active ON job_assignments (candidate_id, posting_id) WHERE status IN ('unassigned', 'assigned', 'claimed', 'in_progress', 'awaiting_review', 'ready_to_apply');

ALTER TABLE application_events ADD COLUMN actor_id INTEGER;

ALTER TABLE application_events ADD COLUMN details JSON;

ALTER TABLE application_events ADD CONSTRAINT fk_application_events_actor_id_users FOREIGN KEY(actor_id) REFERENCES users (id) ON DELETE SET NULL;

ALTER TABLE application_materials ADD COLUMN approved_by_id INTEGER;

ALTER TABLE application_materials ADD COLUMN application_id INTEGER;

ALTER TABLE application_materials ADD COLUMN version INTEGER DEFAULT '1' NOT NULL;

ALTER TABLE application_materials ADD COLUMN parent_id INTEGER;

ALTER TABLE application_materials ADD COLUMN created_by_id INTEGER;

CREATE INDEX ix_application_materials_application_id ON application_materials (application_id);

ALTER TABLE application_materials ADD CONSTRAINT fk_application_materials_parent_id_application_materials FOREIGN KEY(parent_id) REFERENCES application_materials (id) ON DELETE SET NULL;

ALTER TABLE application_materials ADD CONSTRAINT fk_application_materials_created_by_id_users FOREIGN KEY(created_by_id) REFERENCES users (id) ON DELETE SET NULL;

ALTER TABLE application_materials ADD CONSTRAINT fk_application_materials_approved_by_id_users FOREIGN KEY(approved_by_id) REFERENCES users (id) ON DELETE SET NULL;

ALTER TABLE application_materials ADD CONSTRAINT fk_application_materials_application FOREIGN KEY(application_id) REFERENCES applications (id) ON DELETE SET NULL;

ALTER TABLE applications ADD COLUMN organization_id INTEGER;

ALTER TABLE applications ADD COLUMN company_id INTEGER;

ALTER TABLE applications ADD COLUMN bidder_id INTEGER;

ALTER TABLE applications ADD COLUMN reviewer_id INTEGER;

ALTER TABLE applications ADD COLUMN cover_letter_id INTEGER;

ALTER TABLE applications ADD COLUMN origin VARCHAR(12) DEFAULT 'jobradar' NOT NULL;

ALTER TABLE applications ADD COLUMN match_snapshot JSON;

ALTER TABLE applications ADD COLUMN discovered_at TIMESTAMP WITHOUT TIME ZONE;

ALTER TABLE applications ADD COLUMN assigned_at TIMESTAMP WITHOUT TIME ZONE;

ALTER TABLE applications ADD COLUMN recruiter_response_at TIMESTAMP WITHOUT TIME ZONE;

ALTER TABLE applications ADD COLUMN first_interview_at TIMESTAMP WITHOUT TIME ZONE;

ALTER TABLE applications ADD COLUMN outcome VARCHAR(30);

ALTER TABLE applications ADD COLUMN submission JSON;

ALTER TABLE applications ADD COLUMN quality_score FLOAT;

ALTER TABLE applications ADD COLUMN quality JSON;

ALTER TABLE applications ADD COLUMN review_status VARCHAR(20);

ALTER TABLE applications ADD COLUMN rework_count INTEGER DEFAULT '0' NOT NULL;

ALTER TABLE applications ADD COLUMN duplicate_attempts INTEGER DEFAULT '0' NOT NULL;

CREATE INDEX ix_applications_bidder_id ON applications (bidder_id);

CREATE INDEX ix_applications_org_status ON applications (organization_id, status);

ALTER TABLE applications ADD CONSTRAINT fk_applications_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE;

ALTER TABLE applications ADD CONSTRAINT fk_applications_cover_letter_id_application_materials FOREIGN KEY(cover_letter_id) REFERENCES application_materials (id) ON DELETE SET NULL;

ALTER TABLE applications ADD CONSTRAINT fk_applications_reviewer_id_users FOREIGN KEY(reviewer_id) REFERENCES users (id) ON DELETE SET NULL;

ALTER TABLE applications ADD CONSTRAINT fk_applications_company_id_companies FOREIGN KEY(company_id) REFERENCES companies (id) ON DELETE SET NULL;

ALTER TABLE applications ADD CONSTRAINT fk_applications_bidder_id_users FOREIGN KEY(bidder_id) REFERENCES users (id) ON DELETE SET NULL;

ALTER TABLE candidates ADD COLUMN organization_id INTEGER;

ALTER TABLE candidates ADD COLUMN user_id INTEGER;

ALTER TABLE candidates ADD COLUMN internal_ref VARCHAR(40);

ALTER TABLE candidates ADD COLUMN authorization_status VARCHAR(12) DEFAULT 'pending' NOT NULL;

ALTER TABLE candidates ADD COLUMN consent_at TIMESTAMP WITHOUT TIME ZONE;

ALTER TABLE candidates ADD COLUMN consent_note TEXT;

ALTER TABLE candidates ADD COLUMN consent_revoked_at TIMESTAMP WITHOUT TIME ZONE;

ALTER TABLE candidates ADD COLUMN active BOOLEAN DEFAULT (true) NOT NULL;

ALTER TABLE candidates ADD COLUMN daily_target INTEGER;

ALTER TABLE candidates ADD COLUMN education JSON DEFAULT '[]' NOT NULL;

ALTER TABLE candidates ADD COLUMN certifications JSON DEFAULT '[]' NOT NULL;

ALTER TABLE candidates ADD COLUMN preferred_companies JSON DEFAULT '[]' NOT NULL;

ALTER TABLE candidates ADD COLUMN preferred_technologies JSON DEFAULT '[]' NOT NULL;

ALTER TABLE candidates ADD COLUMN desired_regions JSON DEFAULT '[]' NOT NULL;

ALTER TABLE candidates ADD COLUMN working_hours JSON;

CREATE INDEX ix_candidates_organization_id ON candidates (organization_id);

CREATE INDEX ix_candidates_user_id ON candidates (user_id);

ALTER TABLE candidates ADD CONSTRAINT fk_candidates_user_id_users FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE SET NULL;

ALTER TABLE candidates ADD CONSTRAINT fk_candidates_organization_id_organizations FOREIGN KEY(organization_id) REFERENCES organizations (id) ON DELETE CASCADE;

ALTER TABLE feed_events ADD COLUMN organization_id INTEGER;

CREATE INDEX ix_feed_events_organization_id ON feed_events (organization_id);

ALTER TABLE notification_deliveries ADD COLUMN user_id INTEGER;

ALTER TABLE notification_deliveries ADD COLUMN notification_id INTEGER;

ALTER TABLE notification_deliveries ALTER COLUMN candidate_id DROP NOT NULL;

CREATE INDEX ix_notification_deliveries_user_id ON notification_deliveries (user_id);

ALTER TABLE notification_deliveries ADD CONSTRAINT fk_notification_deliveries_user_id_users FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE;

ALTER TABLE notification_deliveries ADD CONSTRAINT fk_notification_deliveries_notification_id_notifications FOREIGN KEY(notification_id) REFERENCES notifications (id) ON DELETE CASCADE;

ALTER TABLE users ADD COLUMN display_name VARCHAR(120);

ALTER TABLE users ADD COLUMN is_active BOOLEAN DEFAULT (true) NOT NULL;

INSERT INTO organizations (name, slug, settings, is_active, created_at) SELECT 'My team', 'default', '{}'::json, TRUE, CURRENT_TIMESTAMP WHERE EXISTS (SELECT 1 FROM users) OR EXISTS (SELECT 1 FROM candidates);

INSERT INTO organization_memberships (organization_id, user_id, role, active, preferences, created_at) SELECT o.id, u.id, 'manager', TRUE, '{}'::json, CURRENT_TIMESTAMP FROM users u CROSS JOIN organizations o WHERE o.slug = 'default';

UPDATE candidates SET organization_id = (SELECT id FROM organizations WHERE slug = 'default'), authorization_status = 'authorized', consent_at = created_at, consent_note = 'Profile created by the account holder' WHERE organization_id IS NULL;

UPDATE candidates SET internal_ref = 'CAND-' || LPAD(CAST(id AS TEXT), 4, '0') WHERE internal_ref IS NULL;

UPDATE applications SET organization_id = (SELECT id FROM organizations WHERE slug = 'default') WHERE organization_id IS NULL;

UPDATE feed_events SET organization_id = (SELECT id FROM organizations WHERE slug = 'default') WHERE owner_id IS NOT NULL;

UPDATE applications SET company_id = (SELECT p.company_id FROM job_postings p WHERE p.id = applications.posting_id) WHERE posting_id IS NOT NULL;

UPDATE applications SET origin = 'external' WHERE posting_id IS NULL;

UPDATE applications SET status = 'preparing' WHERE status = 'resume_preparation';

UPDATE application_events SET to_status = 'preparing' WHERE to_status = 'resume_preparation';

UPDATE application_events SET from_status = 'preparing' WHERE from_status = 'resume_preparation';

UPDATE applications SET status = 'screening' WHERE status = 'recruiter_screening';

UPDATE application_events SET to_status = 'screening' WHERE to_status = 'recruiter_screening';

UPDATE application_events SET from_status = 'screening' WHERE from_status = 'recruiter_screening';

UPDATE applications SET status = 'technical_interview' WHERE status = 'technical_assessment';

UPDATE application_events SET to_status = 'technical_interview' WHERE to_status = 'technical_assessment';

UPDATE application_events SET from_status = 'technical_interview' WHERE from_status = 'technical_assessment';

UPDATE applications SET status = 'final_interview' WHERE status = 'interview';

UPDATE application_events SET to_status = 'final_interview' WHERE to_status = 'interview';

UPDATE application_events SET from_status = 'final_interview' WHERE from_status = 'interview';

UPDATE alembic_version SET version_num='c4e9a1f27b30' WHERE alembic_version.version_num = 'b7c1e2d4a9f0';

COMMIT;

