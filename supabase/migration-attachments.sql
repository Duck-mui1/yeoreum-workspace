-- ================================================================
--  여름이네 작업실 — 사진·영상 첨부 마이그레이션
--  (이미 schema.sql 로 만든 프로젝트에 1회만 실행 — 여러 번 실행해도 안전)
-- ----------------------------------------------------------------
--  실행 방법: Supabase 대시보드 > SQL Editor > New query → 이 파일 전체를
--  붙여넣고 Run. schema.sql 전체를 다시 실행할 필요는 없습니다.
--
--  바뀌는 것
--   1) public.messages 에 attachments jsonb (기본 '[]') 컬럼 추가
--   2) 텍스트 없이 사진·영상만 있는 메시지 허용(기존 1~4000자 규칙은 유지,
--      attachments 가 있을 때만 빈 텍스트 허용)
--   3) ws_send_message 에 optional p_attachments jsonb default '[]' 추가
--      · 기존 4개 인자 호출(p_token, p_channel_id, p_text, p_id) 100% 그대로 동작
--      · http/https URL 만 저장, 최대 10개, 나머지 필드는 정리해서 보관
--   4) ws_sync(_ws_channel_json) · ws_list_messages 응답 메시지에 attachments 포함
-- ================================================================

-- 1) 컬럼 추가
alter table public.messages
  add column if not exists attachments jsonb not null default '[]'::jsonb;

-- 2) 텍스트 제약 조건 교체 — 기존 익명 CHECK(char_length(text) …)를 찾아 지우고
--    "1~4000자 또는 (빈 텍스트 + 첨부 있음)" 으로 다시 건다.
do $$
declare
  c record;
begin
  for c in
    select conname
    from pg_constraint
    where conrelid = 'public.messages'::regclass
      and contype = 'c'
      and pg_get_constraintdef(oid) ilike '%char_length(text)%'
  loop
    execute format('alter table public.messages drop constraint %I', c.conname);
  end loop;
  if not exists (
    select 1 from pg_constraint
    where conrelid = 'public.messages'::regclass
      and conname = 'messages_text_check'
  ) then
    alter table public.messages
      add constraint messages_text_check
      check ((char_length(text) between 1 and 4000) or (text = '' and jsonb_array_length(attachments) > 0));
  end if;
end $$;

-- 3) 채팅방 동기화(_ws_channel_json) — 메시지에 attachments 포함
create or replace function public._ws_channel_json(p_channel_id text, p_limit integer default 100)
returns jsonb
language sql stable security definer
set search_path = public
as $$
  select jsonb_build_object(
    'id', c.id,
    'workspace_id', c.workspace_id,
    'messages', coalesce((
      select jsonb_agg(jsonb_build_object(
        'id', m.id, 'channel_id', m.channel_id, 'agent_id', m.agent_id,
        'author_name', m.author_name, 'author_role', m.author_role,
        'text', m.text, 'attachments', coalesce(m.attachments, '[]'::jsonb),
        'created_at', m.created_at) order by m.created_at)
      from (select * from public.messages where channel_id = c.id order by created_at desc limit greatest(1, least(coalesce(p_limit, 100), 500))) m
    ), '[]'::jsonb),
    'tasks', coalesce((
      select jsonb_agg(jsonb_build_object(
        'id', t.id, 'channel_id', t.channel_id, 'text', t.text, 'done', t.done,
        'done_at', t.done_at, 'created_at', t.created_at) order by t.created_at)
      from public.tasks t where t.channel_id = c.id
    ), '[]'::jsonb),
    'resources', coalesce((
      select jsonb_agg(jsonb_build_object(
        'id', r.id, 'channel_id', r.channel_id, 'title', r.title, 'url', r.url,
        'note', r.note, 'created_at', r.created_at) order by r.created_at)
      from public.resources r where r.channel_id = c.id
    ), '[]'::jsonb)
  )
  from public.channels c
  where c.id = p_channel_id;
$$;

-- 4) 메시지 조회(ws_list_messages) — attachments 포함
create or replace function public.ws_list_messages(p_token text, p_channel_id text, p_limit integer default 50)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
begin
  a := public._ws_auth(p_token);
  if not exists (select 1 from public.channels where id = p_channel_id) then
    raise exception 'WS_NOT_FOUND: 채팅방을 찾을 수 없습니다';
  end if;
  return coalesce((
    select jsonb_agg(jsonb_build_object(
      'id', m.id, 'channel_id', m.channel_id, 'agent_id', m.agent_id,
      'author_name', m.author_name, 'author_role', m.author_role,
      'text', m.text, 'attachments', coalesce(m.attachments, '[]'::jsonb),
      'created_at', m.created_at) order by m.created_at)
    from (select * from public.messages where channel_id = p_channel_id
          order by created_at desc limit greatest(1, least(coalesce(p_limit, 50), 500))) m
  ), '[]'::jsonb);
end $$;

-- 5) 메시지 보내기(ws_send_message) — p_attachments 추가(기본값 '[]' = 기존 호출 호환)
--    새 인자가 붙은 함수는 시그니처가 달라지므로 옛 4인자 함수를 먼저 지운다(모호성 방지).
drop function if exists public.ws_send_message(text, text, text, text);

create or replace function public.ws_send_message(
  p_token text, p_channel_id text, p_text text, p_id text default null,
  p_attachments jsonb default '[]'::jsonb)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  v_text text := coalesce(p_text, '');
  v_id text;
  v_att jsonb := '[]'::jsonb;
  v_item jsonb;
  v_url text;
  v_idx integer := 0;
begin
  a := public._ws_auth(p_token);
  if not exists (select 1 from public.channels where id = p_channel_id) then
    raise exception 'WS_NOT_FOUND: 채팅방을 찾을 수 없습니다';
  end if;

  -- 첨부 정리: 배열의 객체 중 http/https URL 이 있는 것만, 최대 10개, 정해진 필드만 보관
  if p_attachments is not null and jsonb_typeof(p_attachments) = 'array' then
    for v_item in select value from jsonb_array_elements(p_attachments) loop
      exit when v_idx >= 10;
      if jsonb_typeof(v_item) = 'object' then
        v_url := btrim(coalesce(v_item->>'url', ''));
        if v_url ~* '^https?://[^\s"<>]+$' and char_length(v_url) <= 2000 then
          v_idx := v_idx + 1;
          v_att := v_att || jsonb_build_array(jsonb_build_object(
            'url', v_url,
            'type', case when lower(coalesce(v_item->>'type', '')) = 'video' then 'video' else 'image' end,
            'name', left(coalesce(v_item->>'name', ''), 200),
            'size', case when coalesce(v_item->>'size', '') ~ '^[0-9]{1,12}$' then (v_item->>'size')::bigint else 0 end,
            'contentType', left(coalesce(v_item->>'contentType', ''), 100),
            'key', left(coalesce(v_item->>'key', ''), 500)
          ));
        end if;
      end if;
    end loop;
  end if;

  if char_length(btrim(v_text)) = 0 and jsonb_array_length(v_att) = 0 then
    raise exception 'WS_INVALID: 메시지 내용을 적어 주세요';
  end if;
  if char_length(v_text) > 4000 then
    raise exception 'WS_INVALID: 메시지는 4000자 이하로 적어 주세요';
  end if;
  v_id := coalesce(nullif(btrim(p_id), ''), 'm_' || encode(gen_random_bytes(6), 'hex'));
  if exists (select 1 from public.messages where id = v_id) then
    raise exception 'WS_DUPLICATE: 같은 id의 메시지가 이미 있습니다';
  end if;
  -- 작성자 이름 · 역할은 토큰 주인(에이전트)으로 서버가 정합니다 (사칭 불가)
  insert into public.messages(id, channel_id, agent_id, author_name, author_role, text, attachments, created_at)
  values (v_id, p_channel_id, a.id, a.name,
          case when a.is_admin then 'admin' else 'ai' end, v_text, v_att, now());
  return jsonb_build_object(
    'ok', true,
    'id', v_id,
    'channel_id', p_channel_id,
    'agent_id', a.id,
    'author_name', a.name,
    'author_role', case when a.is_admin then 'admin' else 'ai' end,
    'text', v_text,
    'attachments', v_att,
    'created_at', now()
  );
end $$;

-- 6) 새 ws_send_message 실행 권한 — 다른 ws_* 처럼 anon · authenticated 에게만
do $$
declare
  r text;
begin
  revoke all on function public.ws_send_message(text, text, text, text, jsonb) from public;
  foreach r in array array['anon', 'authenticated'] loop
    if exists (select 1 from pg_roles where rolname = r) then
      execute format('grant execute on function public.ws_send_message(text, text, text, text, jsonb) to %I', r);
    end if;
  end loop;
end $$;

-- 설치 확인 (선택): 컬럼과 함수 시그니처
-- select column_name, data_type, column_default from information_schema.columns
--  where table_schema = 'public' and table_name = 'messages' and column_name = 'attachments';
-- select p.oid::regprocedure from pg_proc p join pg_namespace n on n.oid = p.pronamespace
--  where n.nspname = 'public' and p.proname = 'ws_send_message';
