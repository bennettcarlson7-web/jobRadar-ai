BEGIN;

-- Running upgrade f6002bd728b8 -> b7c1e2d4a9f0

ALTER TABLE candidates ADD COLUMN role_tracks JSON DEFAULT '["ic"]' NOT NULL;

ALTER TABLE job_matches ADD COLUMN confidence FLOAT;

ALTER TABLE job_matches ADD COLUMN confidence_label VARCHAR(10);

ALTER TABLE job_requirements ADD COLUMN role_track VARCHAR(20);

ALTER TABLE job_sources ADD COLUMN disabled_reason TEXT;

UPDATE alembic_version SET version_num='b7c1e2d4a9f0' WHERE alembic_version.version_num = 'f6002bd728b8';

COMMIT;

