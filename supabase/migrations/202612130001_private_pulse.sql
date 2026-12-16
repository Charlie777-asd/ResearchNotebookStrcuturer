-- Standalone for new projects, additive on top of 202612120001_pulse.sql.
begin;
create table if not exists public.structura_pulse_feedback (
  id uuid primary key default gen_random_uuid(),
  created_at timestamptz not null default now()
);
alter table public.structura_pulse_feedback
  add column if not exists name text check (char_length(btrim(name)) between 1 and 48),
  add column if not exists rating integer check (rating between 1 and 5),
  add column if not exists comment text check (char_length(btrim(comment)) between 10 and 2000);

-- Retain legacy owner, display_name, body, moderation, and all existing rows.
do $$
declare
  old_rpc regprocedure;
begin
  if exists (select 1 from information_schema.columns where table_schema = 'public'
      and table_name = 'structura_pulse_feedback' and column_name = 'owner_id') then
    alter table public.structura_pulse_feedback
      alter column owner_id drop not null, alter column body drop not null,
      alter column receipt set default gen_random_uuid(),
      alter column category set default 'General Feedback',
      alter column visibility set default 'private';
  end if;
  -- Retire old security-definer browser routes, including the public feed.
  for old_rpc in select oid::regprocedure from pg_proc
      where pronamespace = 'public'::regnamespace and proname ~ '^structura_pulse_'
  loop
    execute format('revoke execute on function %s from public, anon, authenticated', old_rpc);
  end loop;
end $$;

alter table public.structura_pulse_feedback enable row level security;
revoke all on public.structura_pulse_feedback from public, anon, authenticated;
drop policy if exists pulse_deny_direct on public.structura_pulse_feedback;
create policy pulse_deny_direct on public.structura_pulse_feedback as restrictive
  for all to anon, authenticated using (false) with check (false);
create index if not exists structura_pulse_recent on public.structura_pulse_feedback(created_at desc);

create or replace function public.structura_pulse_private_submit(p_name text, p_rating integer, p_comment text)
returns uuid language plpgsql security definer set search_path = '' as $$
declare
  inserted uuid;
begin
  if p_name is null or p_rating is null or p_comment is null then
    raise exception 'Missing feedback fields';
  end if;
  -- Serialize matching requests across Flask workers, including retries after a lost response.
  perform pg_advisory_xact_lock(hashtextextended(lower(p_name) || p_rating::text || p_comment, 0));
  if exists (select 1 from public.structura_pulse_feedback
      where created_at >= now() - interval '5 minutes' and lower(name) = lower(p_name)
        and rating = p_rating and comment = p_comment) then
    return null;
  end if;
  insert into public.structura_pulse_feedback (name, rating, comment)
    values (p_name, p_rating, p_comment) returning id into inserted;
  return inserted;
end $$;
revoke all on function public.structura_pulse_private_submit(text, integer, text) from public, anon, authenticated;
grant execute on function public.structura_pulse_private_submit(text, integer, text) to service_role;
commit;
