-- Follow the Fake database schema for Postgres (Supabase).
-- Generated from ftf/storage/sql.py; SQLite creates the same tables automatically.
-- Apply manually after review (CLAUDE.md, Database): psql "$FTF_DATABASE_URL" -f ftf/storage/schema.sql

CREATE TABLE IF NOT EXISTS campaigns (
	run_id VARCHAR NOT NULL, 
	level VARCHAR NOT NULL, 
	id VARCHAR NOT NULL, 
	size INTEGER NOT NULL, 
	score FLOAT NOT NULL, 
	confidence VARCHAR NOT NULL, 
	families JSON NOT NULL, 
	PRIMARY KEY (run_id, level, id)
);

CREATE TABLE IF NOT EXISTS materials (
	id VARCHAR NOT NULL, 
	source VARCHAR NOT NULL, 
	parent VARCHAR, 
	title TEXT NOT NULL, 
	domain VARCHAR, 
	observed_at VARCHAR, 
	record JSON NOT NULL, 
	first_seen_run VARCHAR, 
	last_seen_run VARCHAR, 
	updated_at VARCHAR NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS ix_materials_source ON materials (source);
CREATE INDEX IF NOT EXISTS ix_materials_domain ON materials (domain);

CREATE TABLE IF NOT EXISTS memberships (
	run_id VARCHAR NOT NULL, 
	level VARCHAR NOT NULL, 
	material_id VARCHAR NOT NULL, 
	campaign_id VARCHAR NOT NULL, 
	PRIMARY KEY (run_id, level, material_id)
);
CREATE INDEX IF NOT EXISTS ix_memberships_material_id ON memberships (material_id);

CREATE TABLE IF NOT EXISTS runs (
	id VARCHAR NOT NULL, 
	created_at VARCHAR NOT NULL, 
	status VARCHAR NOT NULL, 
	params JSON NOT NULL, 
	stages JSON NOT NULL, 
	PRIMARY KEY (id)
);
CREATE INDEX IF NOT EXISTS ix_runs_created_at ON runs (created_at);

-- Server-side access only (service role), like the X bot's tables.
alter table public.materials enable row level security;
alter table public.runs enable row level security;
alter table public.campaigns enable row level security;
alter table public.memberships enable row level security;
