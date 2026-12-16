-- Run as database owner after the private migration. No test data is retained.
begin;
do $$
declare
  entry uuid;
  marker text := 'Private feedback test ' || gen_random_uuid()::text;
  client_role text;
begin
  assert (select relrowsecurity from pg_class where oid = 'public.structura_pulse_feedback'::regclass);
  foreach client_role in array array['anon', 'authenticated'] loop
    assert not has_table_privilege(client_role, 'public.structura_pulse_feedback', 'SELECT');
    assert not has_table_privilege(client_role, 'public.structura_pulse_feedback', 'INSERT');
    assert not exists (
      select from pg_proc where pronamespace = 'public'::regnamespace
        and proname ~ '^structura_pulse_' and has_function_privilege(client_role, oid, 'EXECUTE')
    );
  end loop;
  assert has_function_privilege('service_role',
    'public.structura_pulse_private_submit(text,integer,text)', 'EXECUTE');
  entry := public.structura_pulse_private_submit('Reviewer', 4, marker);
  assert entry is not null;
  assert exists (select from public.structura_pulse_feedback where id = entry and
    name = 'Reviewer' and rating = 4 and comment = marker and created_at is not null);
  assert public.structura_pulse_private_submit('Reviewer', 4, marker) is null;
  begin
    perform public.structura_pulse_private_submit('Reviewer', 6, marker);
    raise exception 'Invalid rating accepted';
  exception when check_violation then null;
  end;
end $$;
rollback;
