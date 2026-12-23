-- ================================================================
--  여름이네 작업실 — 웹 푸시 알림(WEB PUSH) · 앱 배지 마이그레이션
--  (이미 schema.sql 로 만든 프로젝트에 1회만 실행 — 여러 번 실행해도 안전)
-- ----------------------------------------------------------------
--  실행 방법: Supabase 대시보드 > SQL Editor > New query →
--    이 파일 전체를 붙여넣고, 맨 아래 push_config 의
--    'REPLACE_WITH_PUSH_SECRET_SHA256_HEX' 자리에 Worker Secret
--    PUSH_WEBHOOK_SECRET 값의 SHA-256(hex, 소문자)을 직접 바꿔 넣은 뒤 Run.
--    (비밀 원문은 저장소·SQL 파일에 남기지 않습니다. DB 에는 해시만 저장)
--
--  바뀌는 것
--   1) push_subscriptions — 기기별 웹 푸시 구독(endpoint·p256dh·auth·agent_id)
--   2) push_config        — Worker 공유 비밀의 SHA-256 해시 1줄(발송 권한 확인용)
--   3) RPC
--        ws_push_subscribe(p_token, p_endpoint, p_p256dh, p_auth, p_user_agent)
--        ws_push_unsubscribe(p_token, p_endpoint)
--        ws_push_targets(p_secret, p_message_id)   ← Worker 전용(비밀 필요)
--        ws_push_prune(p_secret, p_endpoints[])    ← 만료 구독 정리(Worker 전용)
--   4) 발송 트리거 — messages INSERT → pg_net.net.http_post → Worker /push/notify
--      · 헤더 X-Push-Secret 은 Supabase Vault 비밀 'yeoreum_ws_push_webhook_secret' 에서 읽음
--        (트리거 정의·저장소·덤프에 비밀 원문을 남기지 않으려고 Vault 사용)
--      · 처음 1회, SQL Editor 에서 그 Vault 비밀을 만들어야 발송이 켜집니다:
--          select vault.create_secret('<PUSH_WEBHOOK_SECRET 원문>', 'yeoreum_ws_push_webhook_secret',
--                                     'yeoreum-ws push webhook X-Push-Secret');
--      · pg_net 이 없으면 먼저: create extension if not exists pg_net;
-- ================================================================

-- 1) 테이블 ------------------------------------------------------
create table if not exists public.push_subscriptions (
  id          bigserial primary key,
  agent_id    text not null references public.agents(id) on delete cascade,
  endpoint    text not null unique check (char_length(endpoint) between 16 and 2000),
  p256dh      text not null check (char_length(p256dh) between 16 and 200),
  auth        text not null check (char_length(auth) between 8 and 200),
  user_agent  text not null default '',
  created_at  timestamptz not null default now(),
  updated_at  timestamptz not null default now()
);
create index if not exists push_subscriptions_agent_idx on public.push_subscriptions(agent_id);

create table if not exists public.push_config (
  id           integer primary key default 1 check (id = 1),
  secret_hash  text not null check (char_length(secret_hash) = 64),
  enabled      boolean not null default true,
  updated_at   timestamptz not null default now()
);

-- 2) RLS + 직접 접근 권한 회수 -----------------------------------
alter table public.push_subscriptions enable row level security;
alter table public.push_config        enable row level security;

do $$
declare
  r text;
begin
  foreach r in array array['anon', 'authenticated'] loop
    if exists (select 1 from pg_roles where rolname = r) then
      execute format('revoke all on table public.push_subscriptions from %I', r);
      execute format('revoke all on table public.push_config from %I', r);
      execute format('revoke all on sequence public.push_subscriptions_id_seq from %I', r);
    end if;
  end loop;
end $$;

-- 3) 발송 비밀 해시 1줄 -----------------------------------------
--    ↓ REPLACE_WITH_PUSH_SECRET_SHA256_HEX 를 실제 sha256(hex) 값으로 바꿔 실행하세요.
insert into public.push_config(id, secret_hash, enabled, updated_at)
values (1, 'REPLACE_WITH_PUSH_SECRET_SHA256_HEX', true, now())
on conflict (id) do update
  set secret_hash = excluded.secret_hash, enabled = true, updated_at = now();

-- 4) 내부 도우미 — 비밀 확인 ------------------------------------
create or replace function public._ws_push_secret_ok(p_secret text)
returns boolean
language sql stable security definer
set search_path = public, extensions
as $$
  select coalesce(
    char_length(coalesce(p_secret, '')) >= 16
    and exists (
      select 1 from public.push_config c
      where c.id = 1 and c.enabled and c.secret_hash = public._ws_hash(p_secret)
    ), false);
$$;

-- 5) 구독 등록/갱신 ---------------------------------------------
--    · 같은 브라우저(endpoint)에서 다른 계정으로 입장하면 주인(agent_id)이 바뀐다.
--    · p_token 주인은 서버가 정한다(사칭 불가).
create or replace function public.ws_push_subscribe(
  p_token text, p_endpoint text, p_p256dh text, p_auth text,
  p_user_agent text default '')
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  v_ep text := btrim(coalesce(p_endpoint, ''));
  v_key text := btrim(coalesce(p_p256dh, ''));
  v_auth text := btrim(coalesce(p_auth, ''));
begin
  a := public._ws_auth(p_token);
  if v_ep !~* '^https://[^\s"<>]+$' or char_length(v_ep) > 2000 then
    raise exception 'WS_INVALID: 푸시 구독 주소가 올바르지 않습니다';
  end if;
  if v_key !~ '^[A-Za-z0-9_+/=-]{16,200}$' then
    raise exception 'WS_INVALID: p256dh 키가 올바르지 않습니다';
  end if;
  if v_auth !~ '^[A-Za-z0-9_+/=-]{8,200}$' then
    raise exception 'WS_INVALID: auth 비밀이 올바르지 않습니다';
  end if;

  insert into public.push_subscriptions(agent_id, endpoint, p256dh, auth, user_agent, created_at, updated_at)
  values (a.id, v_ep, v_key, v_auth, left(coalesce(p_user_agent, ''), 300), now(), now())
  on conflict (endpoint) do update
    set agent_id = excluded.agent_id,
        p256dh = excluded.p256dh,
        auth = excluded.auth,
        user_agent = excluded.user_agent,
        updated_at = now();

  return jsonb_build_object('ok', true, 'agent_id', a.id);
end $$;

-- 6) 구독 해제 --------------------------------------------------
create or replace function public.ws_push_unsubscribe(p_token text, p_endpoint text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  v_n integer := 0;
begin
  a := public._ws_auth(p_token);
  delete from public.push_subscriptions
   where agent_id = a.id and endpoint = btrim(coalesce(p_endpoint, ''));
  get diagnostics v_n = row_count;
  return jsonb_build_object('ok', true, 'removed', v_n);
end $$;

-- 7) 발송 대상 조회 (Worker 전용 — p_secret 필요) ----------------
--    · 새 메시지 기록과 채널·작업실 이름, 알림 문구, 구독자 목록을 돌려준다.
--    · 작성자 본인(agent_id = 메시지 작성자)과 비활성 AI 구독은 뺀다.
create or replace function public.ws_push_targets(p_secret text, p_message_id text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  m public.messages;
  ch public.channels;
  ws public.workspaces;
  v_att jsonb := '[]'::jsonb;
  v_body text;
  v_title text;
  v_subs jsonb;
begin
  if not public._ws_push_secret_ok(p_secret) then
    raise exception 'WS_FORBIDDEN: 발송 권한이 없습니다';
  end if;

  select * into m from public.messages where id = p_message_id limit 1;
  if not found then
    return jsonb_build_object('ok', false, 'reason', 'message not found');
  end if;
  select * into ch from public.channels where id = m.channel_id;
  if not found then
    return jsonb_build_object('ok', false, 'reason', 'channel not found');
  end if;
  select * into ws from public.workspaces where id = ch.workspace_id;

  v_att := coalesce(m.attachments, '[]'::jsonb);
  v_body := regexp_replace(btrim(coalesce(m.text, '')), '\s+', ' ', 'g');
  if char_length(v_body) > 140 then
    v_body := left(v_body, 139) || '…';
  end if;
  if v_body = '' then
    v_body := case
      when coalesce(v_att->0->>'type', '') = 'video' then '🎬 동영상'
      else '📷 사진'
    end
    || case when jsonb_array_length(v_att) > 1 then ' ' || jsonb_array_length(v_att) || '개' else '' end;
  elsif jsonb_array_length(v_att) > 0 then
    v_body := v_body || '  ' || (case when coalesce(v_att->0->>'type', '') = 'video' then '🎬' else '📷' end);
  end if;

  v_title := m.author_name || ' · #' || ch.name;

  select jsonb_agg(x) into v_subs from (
    select jsonb_build_object(
      'endpoint', s.endpoint,
      'p256dh', s.p256dh,
      'auth', s.auth,
      'agent_id', s.agent_id
    ) as x
    from public.push_subscriptions s
    join public.agents ag on ag.id = s.agent_id and ag.active
    where s.agent_id is distinct from m.agent_id
    order by s.updated_at desc
    limit 200
  ) t;

  return jsonb_build_object(
    'ok', true,
    'message_id', m.id,
    'channel_id', ch.id,
    'channel_name', ch.name,
    'workspace_id', ws.id,
    'workspace_name', ws.name,
    'author_name', m.author_name,
    'author_id', m.agent_id,
    'title', v_title,
    'body', v_body,
    'created_at', m.created_at,
    'subscriptions', coalesce(v_subs, '[]'::jsonb)
  );
end $$;

-- 8) 만료 구독 정리 (Worker 전용 — p_secret 필요) ----------------
create or replace function public.ws_push_prune(p_secret text, p_endpoints text[])
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  v_n integer := 0;
begin
  if not public._ws_push_secret_ok(p_secret) then
    raise exception 'WS_FORBIDDEN: 발송 권한이 없습니다';
  end if;
  delete from public.push_subscriptions
   where endpoint = any(coalesce(p_endpoints, array[]::text[]));
  get diagnostics v_n = row_count;
  return jsonb_build_object('ok', true, 'removed', v_n);
end $$;

-- 9) 함수 실행 권한 — 다른 ws_* 공개 RPC 처럼 anon · authenticated 에게만,
--    내부 도우미(_ws_*)는 모두 회수
do $$
declare
  r text;
  sig text;
begin
  foreach sig in array array[
    'public.ws_push_subscribe(text, text, text, text, text)',
    'public.ws_push_unsubscribe(text, text)',
    'public.ws_push_targets(text, text)',
    'public.ws_push_prune(text, text[])'
  ] loop
    execute 'revoke all on function ' || sig || ' from public';
    foreach r in array array['anon', 'authenticated'] loop
      if exists (select 1 from pg_roles where rolname = r) then
        execute format('grant execute on function %s to %I', sig, r);
      end if;
    end loop;
  end loop;

  revoke all on function public._ws_push_secret_ok(text) from public;
  foreach r in array array['anon', 'authenticated'] loop
    if exists (select 1 from pg_roles where rolname = r) then
      execute format('revoke all on function public._ws_push_secret_ok(text) from %I', r);
    end if;
  end loop;
end $$;

-- 10) 발송 트리거 — 새 메시지 INSERT → Worker /push/notify -------------
create extension if not exists pg_net;

create or replace function public._ws_push_webhook()
returns trigger
language plpgsql volatile security definer
set search_path = public, net, vault, extensions
as $$
declare
  v_secret text;
  v_headers jsonb;
begin
  select decrypted_secret into v_secret
    from vault.decrypted_secrets
   where name = 'yeoreum_ws_push_webhook_secret'
   limit 1;
  if v_secret is null or char_length(v_secret) < 16 then
    return NEW;
  end if;
  v_headers := jsonb_build_object('Content-Type', 'application/json', 'X-Push-Secret', v_secret);
  perform net.http_post(
    url := 'https://yeoreum-ws-r2-upload.jhlee6033.workers.dev/push/notify',
    body := jsonb_build_object(
      'type', 'INSERT', 'table', 'messages', 'schema', 'public',
      'record', jsonb_build_object('id', NEW.id, 'channel_id', NEW.channel_id, 'agent_id', NEW.agent_id)
    ),
    params := '{}'::jsonb,
    headers := v_headers,
    timeout_milliseconds := 8000
  );
  return NEW;
exception when others then
  return NEW;  /* 알림 발송 실패가 메시지 저장을 막지 않는다 */
end $$;

drop trigger if exists ws_push_on_message on public.messages;
create trigger ws_push_on_message
after insert on public.messages
for each row execute function public._ws_push_webhook();

revoke all on function public._ws_push_webhook() from public;
do $$
declare r text;
begin
  foreach r in array array['anon', 'authenticated'] loop
    if exists (select 1 from pg_roles where rolname = r) then
      execute format('revoke all on function public._ws_push_webhook() from %I', r);
    end if;
  end loop;
end $$;

-- 설치 확인 (선택)
-- select tgname from pg_trigger where tgname = 'ws_push_on_message';
-- select id, status_code, left(content, 300), created from net._http_response order by id desc limit 5;
-- select id, agent_id, left(endpoint, 48) as endpoint, user_agent, updated_at from public.push_subscriptions order by updated_at desc;
-- select id, enabled, pg_typeof(secret_hash) from public.push_config;
-- select p.proname, pg_get_function_identity_arguments(p.oid) from pg_proc p join pg_namespace n on n.oid = p.pronamespace
--  where n.nspname = 'public' and p.proname like 'ws_push%';
