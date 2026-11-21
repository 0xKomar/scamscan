create table if not exists public.posts (
  post_id text primary key, text text, author_id text, author_username text, author_name text,
  created_at timestamptz, lang text, url text not null,
  media jsonb not null default '[]'::jsonb, links jsonb not null default '[]'::jsonb,
  mention_id text not null, tagged_by_id text not null, tagged_by_username text,
  tagged_at timestamptz not null, saved_at timestamptz not null default now(),
  notified_at timestamptz, raw jsonb
);
create table if not exists public.bot_state (key text primary key, value text not null, updated_at timestamptz not null default now());
alter table public.posts enable row level security;
alter table public.bot_state enable row level security;
grant select, insert, update on public.posts, public.bot_state to service_role;

-- Analysis results written back by follow-the-fake (python -m ftf.intake.xposts).
alter table public.posts add column if not exists campaign_id text;
alter table public.posts add column if not exists campaign_decision text;
alter table public.posts add column if not exists campaign_summary text;
alter table public.posts add column if not exists analysis jsonb;
alter table public.posts add column if not exists analyzed_at timestamptz;
