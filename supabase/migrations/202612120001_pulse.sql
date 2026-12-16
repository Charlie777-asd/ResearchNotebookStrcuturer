-- Apply to a dedicated Supabase project for STRUCTURA Pulse.
begin;

create table public.structura_pulse_likes (
  owner_id uuid primary key references auth.users(id) on delete cascade,
  created_at timestamptz not null default now()
);

create table public.structura_pulse_ratings (
  owner_id uuid primary key references auth.users(id) on delete cascade,
  rating smallint not null check (rating between 1 and 5),
  updated_at timestamptz not null default now()
);

create table public.structura_pulse_feedback (
  id uuid primary key default gen_random_uuid(),
  owner_id uuid not null references auth.users(id) on delete cascade,
  receipt uuid not null,
  category text not null check (category in (
    'Appreciation', 'Bug Report', 'Research Accuracy', 'Performance', 'UI/UX', 'Feature Request', 'General Feedback'
  )),
  body text not null check (char_length(body) between 10 and 2000),
  display_name text check (char_length(display_name) between 1 and 48),
  visibility text not null check (visibility in ('private', 'public')),
  moderation text not null default 'pending' check (moderation in ('pending', 'approved', 'rejected')),
  issue_status text not null default 'Submitted' check (issue_status in ('Submitted', 'Investigating', 'Planned', 'Resolved', 'Closed')),
  developer_response text check (char_length(developer_response) <= 2000),
  diagnostic_area text check (diagnostic_area in ('home', 'workspace')),
  diagnostic_screen text check (diagnostic_screen in ('narrow', 'wide')),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now(),
  unique (owner_id, receipt),
  check (category not in ('Bug Report', 'Research Accuracy') or visibility = 'private'),
  check (visibility = 'public' or moderation <> 'approved'),
  check ((diagnostic_area is null) = (diagnostic_screen is null))
);

create index structura_pulse_public_newest on public.structura_pulse_feedback (created_at desc, id desc)
  where visibility = 'public' and moderation = 'approved';
create index structura_pulse_public_category on public.structura_pulse_feedback (category, created_at desc, id desc)
  where visibility = 'public' and moderation = 'approved';
create index structura_pulse_feedback_owner on public.structura_pulse_feedback (owner_id, created_at desc);

create table public.structura_pulse_votes (
  feedback_id uuid not null references public.structura_pulse_feedback(id) on delete cascade,
  owner_id uuid not null references auth.users(id) on delete cascade,
  created_at timestamptz not null default now(),
  primary key (feedback_id, owner_id)
);
create index structura_pulse_votes_owner on public.structura_pulse_votes (owner_id);

create table public.structura_pulse_rate_limits (
  owner_id uuid not null references auth.users(id) on delete cascade,
  operation text not null check (operation in ('like', 'vote', 'submit')),
  bucket timestamptz not null,
  used integer not null check (used > 0),
  primary key (owner_id, operation, bucket)
);
create index structura_pulse_rate_expiry on public.structura_pulse_rate_limits (bucket);

-- RPCs are the only browser gateway. Direct reads and writes remain denied even
-- if a database role later receives a table grant by mistake.
do $$
declare
  target text;
begin
  foreach target in array array['likes', 'ratings', 'feedback', 'votes', 'rate_limits'] loop
    execute format('alter table public.%I enable row level security', 'structura_pulse_' || target);
    execute format('revoke all on public.%I from public, anon, authenticated', 'structura_pulse_' || target);
    execute format('create policy pulse_deny_direct on public.%I as restrictive for all to anon, authenticated using (false) with check (false)',
      'structura_pulse_' || target);
  end loop;
end
$$;

create function public.structura_pulse_touch_feedback()
returns trigger language plpgsql set search_path = '' as $$
begin
  new.updated_at := now();
  return new;
end
$$;
create trigger structura_pulse_feedback_updated before update on public.structura_pulse_feedback
for each row execute function public.structura_pulse_touch_feedback();

create function public.structura_pulse_actor()
returns uuid language plpgsql stable set search_path = '' as $$
declare
  actor uuid := auth.uid();
begin
  if actor is null or (auth.jwt()->>'is_anonymous') is distinct from 'true' then
    raise exception using errcode = '42501', message = 'Verify an anonymous Pulse session first.';
  end if;
  return actor;
end
$$;

create function public.structura_pulse_take(p_actor uuid, p_operation text, p_limit integer, p_window text)
returns void language plpgsql set search_path = '' as $$
begin
  insert into public.structura_pulse_rate_limits as rate (owner_id, operation, bucket, used)
    values (p_actor, p_operation, date_trunc(p_window, statement_timestamp()), 1)
  on conflict (owner_id, operation, bucket) do update set used = rate.used + 1 where rate.used < p_limit;
  if not found then
    raise exception using errcode = 'PT429', message = 'Too many Pulse actions. Try again later.';
  end if;
end
$$;

create function public.structura_pulse_stats()
returns jsonb language sql stable security definer set search_path = '' as $$
  select jsonb_build_object(
    'likes', (select count(*) from public.structura_pulse_likes),
    'rating_count', count(*),
    'average_rating', round(avg(rating), 2)
  ) from public.structura_pulse_ratings
$$;

create function public.structura_pulse_public(p_category text default null)
returns jsonb language sql stable security definer set search_path = '' as $$
  with visible as (
    select f.id, f.category, f.body, f.display_name, f.issue_status, f.developer_response, f.created_at
    from public.structura_pulse_feedback f
    where f.visibility = 'public' and f.moderation = 'approved'
      and (p_category is null or f.category = p_category)
    order by f.created_at desc, f.id desc
    limit 40
  ), cards as (
    select v.*, (select count(*) from public.structura_pulse_votes p where p.feedback_id = v.id) as helpful
    from visible v
  )
  select jsonb_build_object('stats', public.structura_pulse_stats(),
    'comments', coalesce((select jsonb_agg(to_jsonb(c) order by c.created_at desc, c.id desc) from cards c), '[]'::jsonb))
$$;

create function public.structura_pulse_state(p_ids uuid[] default '{}')
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare
  actor uuid := public.structura_pulse_actor();
begin
  if coalesce(cardinality(p_ids), 0) > 40 then
    raise exception using errcode = '22023', message = 'Request up to 40 visible comments.';
  end if;
  return jsonb_build_object(
    'liked', exists (select 1 from public.structura_pulse_likes l where l.owner_id = actor),
    'voted', coalesce((
      select jsonb_agg(v.feedback_id)
      from public.structura_pulse_votes v
      join public.structura_pulse_feedback f on f.id = v.feedback_id
      where v.owner_id = actor and v.feedback_id = any(p_ids)
        and f.visibility = 'public' and f.moderation = 'approved'
    ), '[]'::jsonb)
  );
end
$$;

create function public.structura_pulse_like(p_liked boolean)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  actor uuid := public.structura_pulse_actor();
begin
  if p_liked is null then raise exception using errcode = '22023', message = 'Choose like or unlike.'; end if;
  perform public.structura_pulse_take(actor, 'like', 20, 'minute');
  if p_liked then
    insert into public.structura_pulse_likes (owner_id) values (actor) on conflict do nothing;
  else
    delete from public.structura_pulse_likes l where l.owner_id = actor;
  end if;
  return jsonb_build_object('liked', p_liked, 'stats', public.structura_pulse_stats());
end
$$;

create function public.structura_pulse_vote(p_feedback uuid, p_helpful boolean)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  actor uuid := public.structura_pulse_actor();
begin
  if p_helpful is null then raise exception using errcode = '22023', message = 'Choose a vote state.'; end if;
  perform 1 from public.structura_pulse_feedback f
    where f.id = p_feedback and f.visibility = 'public' and f.moderation = 'approved' for share;
  if not found then raise exception using errcode = '42501', message = 'This comment is unavailable.'; end if;
  perform public.structura_pulse_take(actor, 'vote', 30, 'minute');
  if p_helpful then
    insert into public.structura_pulse_votes (feedback_id, owner_id) values (p_feedback, actor) on conflict do nothing;
  else
    delete from public.structura_pulse_votes v where v.feedback_id = p_feedback and v.owner_id = actor;
  end if;
  return jsonb_build_object('voted', p_helpful, 'helpful',
    (select count(*) from public.structura_pulse_votes v where v.feedback_id = p_feedback));
end
$$;

create function public.structura_pulse_submit(
  p_receipt uuid, p_category text, p_body text, p_display_name text,
  p_rating integer, p_public boolean, p_diagnostic_area text, p_diagnostic_screen text
)
returns jsonb language plpgsql security definer set search_path = '' as $$
declare
  actor uuid := public.structura_pulse_actor();
  text_body text := btrim(p_body, E' \t\n\r');
  name_text text := nullif(btrim(p_display_name), '');
  chosen_visibility text;
  receipt_id uuid;
begin
  if p_receipt is null or p_category is null or p_category not in
    ('Appreciation', 'Bug Report', 'Research Accuracy', 'Performance', 'UI/UX', 'Feature Request', 'General Feedback')
    or text_body is null or char_length(text_body) not between 10 and 2000
    or char_length(p_body) > 2000
    or translate(text_body, E'\n\r\t', '') ~ '[[:cntrl:]]'
    or (name_text is not null and (char_length(name_text) > 48 or name_text ~ '[[:cntrl:]]'))
    or (p_rating is not null and p_rating not between 1 and 5)
    or ((p_diagnostic_area is null) <> (p_diagnostic_screen is null))
    or (p_diagnostic_area is not null and p_diagnostic_area not in ('home', 'workspace'))
    or (p_diagnostic_screen is not null and p_diagnostic_screen not in ('narrow', 'wide')) then
    raise exception using errcode = '22023', message = 'Check the category, message, optional name, rating and diagnostics.';
  end if;

  select f.id, f.visibility into receipt_id, chosen_visibility from public.structura_pulse_feedback f
    where f.owner_id = actor and f.receipt = p_receipt;
  if found then return jsonb_build_object('id', receipt_id, 'visibility', chosen_visibility); end if;

  perform public.structura_pulse_take(actor, 'submit', 3, 'hour');
  chosen_visibility := case when p_public and p_category not in ('Bug Report', 'Research Accuracy') then 'public' else 'private' end;
  insert into public.structura_pulse_feedback as f
    (owner_id, receipt, body, category, display_name, visibility, diagnostic_area, diagnostic_screen)
    values (actor, p_receipt, text_body, p_category, name_text, chosen_visibility, p_diagnostic_area, p_diagnostic_screen)
    on conflict (owner_id, receipt) do nothing returning f.id into receipt_id;
  if receipt_id is null then
    select f.id, f.visibility into receipt_id, chosen_visibility from public.structura_pulse_feedback f
      where f.owner_id = actor and f.receipt = p_receipt;
  elsif p_rating is not null then
    insert into public.structura_pulse_ratings as r (owner_id, rating) values (actor, p_rating)
      on conflict (owner_id) do update set rating = excluded.rating, updated_at = now();
  end if;
  return jsonb_build_object('id', receipt_id, 'visibility', chosen_visibility);
end
$$;

create function public.structura_pulse_mine()
returns jsonb language plpgsql stable security definer set search_path = '' as $$
declare
  actor uuid := public.structura_pulse_actor();
begin
  return coalesce((select jsonb_agg(to_jsonb(own) order by own.created_at desc)
    from (select f.id, f.category, f.body, f.visibility, f.moderation, f.issue_status, f.developer_response, f.created_at
      from public.structura_pulse_feedback f where f.owner_id = actor
      order by f.created_at desc limit 20) own), '[]'::jsonb);
end
$$;

revoke all on function public.structura_pulse_touch_feedback(), public.structura_pulse_actor(),
  public.structura_pulse_take(uuid,text,integer,text), public.structura_pulse_stats(), public.structura_pulse_public(text),
  public.structura_pulse_state(uuid[]), public.structura_pulse_like(boolean), public.structura_pulse_vote(uuid,boolean),
  public.structura_pulse_submit(uuid,text,text,text,integer,boolean,text,text), public.structura_pulse_mine()
  from public, anon, authenticated;
grant execute on function public.structura_pulse_stats(), public.structura_pulse_public(text) to anon, authenticated;
grant execute on function public.structura_pulse_state(uuid[]), public.structura_pulse_like(boolean),
  public.structura_pulse_vote(uuid,boolean), public.structura_pulse_submit(uuid,text,text,text,integer,boolean,text,text),
  public.structura_pulse_mine() to authenticated;

commit;
