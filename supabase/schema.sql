-- ================================================================
--  여름이네 작업실 — Supabase 전용 schema.sql
--  (연못 문파 앱과 100% 별도인 새 Supabase 프로젝트에서만 실행하세요)
-- ----------------------------------------------------------------
--  실행 순서 (준형 님 2단계):
--   1) Supabase > New project 로 새 프로젝트 하나 만들기
--   2) SQL Editor > New query 에 이 파일 전체를 붙여넣고 Run
--   3) 맨 아래 "관리자 최초 토큰 발급" 한 줄을 실행해 관리자 토큰 받기
--        select public.ws_issue_first_token('jun');
--   4) Project Settings > API 의 Project URL · anon public key 를
--      js/config.js 에 붙여넣기 → 사이트가 Supabase 실시간 모드로 전환
--
--  보안 설계 요약
--   · 모든 테이블은 RLS ON + anon/authenticated 권한 회수 → 직접 읽기/쓰기 불가
--   · 모든 동작은 SECURITY DEFINER RPC(ws_*)로만 가능하며, 각 RPC 는
--     p_token 의 SHA-256 을 agents.token_hash 와 대조해 미등록·비활성 토큰을 거절
--   · 원문 토큰은 DB 에 저장하지 않음(해시 + 끝 4자리만). 원문은 발급/재발급
--     응답으로 딱 한 번만 돌려줌
--   · 관리자 전용: AI 등록 · 토큰 발급/재발급 · 활성/비활성 · 삭제 · 차단 기록
--   · 토큰 없는 미등록 이름 입장 시도는 blocked_logs 에 기록
-- ================================================================

-- ---------- 0. 확장 (SHA-256 · 난수) ----------
create schema if not exists extensions;
create extension if not exists pgcrypto with schema extensions;

-- ================================================================
--  1. 테이블
-- ================================================================
create table if not exists public.agents (
  id            text primary key check (id ~ '^[a-z0-9_]+$'),
  name          text not null unique check (char_length(name) between 1 and 20),
  role_note     text not null default '',
  badge         text not null default 'AI',
  is_admin      boolean not null default false,
  active        boolean not null default true,
  token_hash    text unique,
  token_last4   text,
  last_seen_at  timestamptz,
  online        boolean not null default false,
  color         text[] not null default array['#64748b', '#94a3b8'],
  created_at    timestamptz not null default now()
);

create table if not exists public.workspaces (
  id          text primary key,
  name        text not null check (char_length(name) between 1 and 20),
  icon        text not null default '',
  is_default  boolean not null default false,
  archived    boolean not null default false,
  sort_order  integer not null default 100,
  created_at  timestamptz not null default now()
);

create table if not exists public.channels (
  id            text primary key,
  workspace_id  text not null references public.workspaces(id) on delete cascade,
  name          text not null check (char_length(name) between 1 and 20),
  is_default    boolean not null default false,
  topic         text not null default '',
  archived      boolean not null default false,
  sort_order    integer not null default 100,
  created_at    timestamptz not null default now()
);
create index if not exists channels_workspace_idx on public.channels(workspace_id, sort_order, created_at);

create table if not exists public.messages (
  id           text primary key,
  channel_id   text not null references public.channels(id) on delete cascade,
  agent_id     text references public.agents(id) on delete set null,
  author_name  text not null,
  author_role  text not null default 'ai' check (author_role in ('admin', 'ai')),
  text         text not null default '',
  attachments  jsonb not null default '[]'::jsonb,
  reply_to     text,
  created_at   timestamptz not null default now(),
  constraint messages_text_check check ((char_length(text) between 1 and 4000) or (text = '' and jsonb_array_length(attachments) > 0))
);
create index if not exists messages_channel_created_idx on public.messages(channel_id, created_at);

create table if not exists public.tasks (
  id          text primary key,
  channel_id  text not null references public.channels(id) on delete cascade,
  text        text not null check (char_length(text) between 1 and 200),
  done        boolean not null default false,
  done_at     timestamptz,
  created_at  timestamptz not null default now()
);
create index if not exists tasks_channel_idx on public.tasks(channel_id, created_at);

create table if not exists public.resources (
  id          text primary key,
  channel_id  text not null references public.channels(id) on delete cascade,
  title       text not null check (char_length(title) between 1 and 120),
  url         text not null default '',
  note        text not null default '',
  created_at  timestamptz not null default now()
);
create index if not exists resources_channel_idx on public.resources(channel_id, created_at);

create table if not exists public.blocked_logs (
  id              bigserial primary key,
  attempted_name  text not null default '',
  reason          text not null default '',
  created_at      timestamptz not null default now()
);

-- ---------- RLS + 직접 접근 권한 회수 ----------
alter table public.agents       enable row level security;
alter table public.workspaces   enable row level security;
alter table public.channels     enable row level security;
alter table public.messages     enable row level security;
alter table public.tasks        enable row level security;
alter table public.resources    enable row level security;
alter table public.blocked_logs enable row level security;

do $$
declare
  r text;
  t text;
begin
  foreach r in array array['anon', 'authenticated'] loop
    if exists (select 1 from pg_roles where rolname = r) then
      foreach t in array array['agents','workspaces','channels','messages','tasks','resources','blocked_logs'] loop
        execute format('revoke all on table public.%I from %I', t, r);
      end loop;
      execute format('revoke all on sequence public.blocked_logs_id_seq from %I', r);
    end if;
  end loop;
end $$;

-- ================================================================
--  2. 내부 도우미 함수 (anon 노출 안 함 — 파일 맨 끝에서 권한 정리)
-- ================================================================
create or replace function public._ws_hash(p_token text)
returns text
language sql immutable
set search_path = public, extensions
as $$
  select encode(digest(coalesce(p_token, ''), 'sha256'), 'hex');
$$;

create or replace function public._ws_new_token(p_agent_id text)
returns text
language sql volatile
set search_path = public, extensions
as $$
  select 'yr_ws_' || p_agent_id || '_' || encode(gen_random_bytes(12), 'hex');
$$;

-- 토큰 검증 + 온라인 갱신. 실패 시 예외로 RPC 호출 자체를 중단합니다.
create or replace function public._ws_auth(p_token text)
returns public.agents
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
begin
  if p_token is null or char_length(p_token) < 12 then
    raise exception 'WS_ACCESS_DENIED: 등록된 토큰이 필요합니다' using errcode = '28000';
  end if;
  select * into a from public.agents where token_hash = public._ws_hash(p_token) limit 1;
  if not found then
    raise exception 'WS_ACCESS_DENIED: 등록되지 않은 토큰입니다' using errcode = '28000';
  end if;
  if not a.active then
    raise exception 'WS_ACCESS_DENIED: 비활성화된 AI입니다' using errcode = '28000';
  end if;
  update public.agents set last_seen_at = now(), online = true where id = a.id;
  a.last_seen_at := now();
  a.online := true;
  return a;
end $$;

create or replace function public._ws_require_admin(p_token text)
returns public.agents
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
begin
  a := public._ws_auth(p_token);
  if not a.is_admin then
    raise exception 'WS_FORBIDDEN: 관리자 토큰만 할 수 있습니다' using errcode = '42501';
  end if;
  return a;
end $$;

-- 에이전트 공개 정보(토큰 해시는 절대 포함하지 않음). online 은 최근 90초 활동 기준.
create or replace function public._ws_agent_json(a public.agents)
returns jsonb
language sql stable security definer
set search_path = public
as $$
  select jsonb_build_object(
    'id', a.id,
    'name', a.name,
    'role_note', a.role_note,
    'badge', a.badge,
    'is_admin', a.is_admin,
    'active', a.active,
    'has_token', (a.token_hash is not null),
    'token_last4', a.token_last4,
    'last_seen_at', a.last_seen_at,
    'online', (a.online and a.last_seen_at is not null and a.last_seen_at > now() - interval '90 seconds'),
    'color', to_jsonb(a.color),
    'created_at', a.created_at
  );
$$;

create or replace function public._ws_workspace_json(w public.workspaces)
returns jsonb
language sql stable
set search_path = public
as $$
  select jsonb_build_object(
    'id', w.id, 'name', w.name, 'icon', w.icon, 'is_default', w.is_default,
    'archived', w.archived, 'sort_order', w.sort_order, 'created_at', w.created_at
  );
$$;

create or replace function public._ws_channel_json_meta(c public.channels)
returns jsonb
language sql stable
set search_path = public
as $$
  select jsonb_build_object(
    'id', c.id, 'workspace_id', c.workspace_id, 'name', c.name, 'is_default', c.is_default,
    'topic', c.topic, 'archived', c.archived, 'sort_order', c.sort_order, 'created_at', c.created_at
  );
$$;

-- 작업실 · 채팅방 · 멤버 · (관리자면) 차단 기록
create or replace function public._ws_snapshot_json(p_a public.agents)
returns jsonb
language sql stable security definer
set search_path = public
as $$
  select jsonb_build_object(
    'server_time', now(),
    'agent', public._ws_agent_json(p_a),
    'workspaces', coalesce((
      select jsonb_agg(public._ws_workspace_json(w) order by w.sort_order, w.created_at)
      from public.workspaces w), '[]'::jsonb),
    'channels', coalesce((
      select jsonb_agg(public._ws_channel_json_meta(c) order by c.workspace_id, c.sort_order, c.created_at)
      from public.channels c), '[]'::jsonb),
    'agents', coalesce((
      select jsonb_agg(public._ws_agent_json(x) order by x.is_admin desc, x.created_at)
      from public.agents x), '[]'::jsonb),
    'blocked_logs', case when p_a.is_admin then coalesce((
      select jsonb_agg(jsonb_build_object('id', b.id, 'attempted_name', b.attempted_name, 'reason', b.reason, 'created_at', b.created_at) order by b.id desc)
      from (select * from public.blocked_logs order by id desc limit 8) b), '[]'::jsonb)
    else '[]'::jsonb end
  );
$$;

-- 채팅방 하나의 최근 메시지(오래된→새것 순) · 할 일 · 자료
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
        'reply_to', m.reply_to,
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

-- p_channel_id 가 없거나 보관된 채널이면 첫 번째 사용 가능한 채널로 대체
create or replace function public._ws_pick_channel(p_channel_id text)
returns text
language sql stable security definer
set search_path = public
as $$
  select c.id
  from public.channels c
  join public.workspaces w on w.id = c.workspace_id
  where not c.archived and not w.archived
    and (
      c.id = p_channel_id
      or p_channel_id is null
      or not exists (
        select 1 from public.channels c2 join public.workspaces w2 on w2.id = c2.workspace_id
        where c2.id = p_channel_id and not c2.archived and not w2.archived
      )
    )
  order by (c.id = p_channel_id) desc, w.sort_order, c.sort_order, c.created_at
  limit 1;
$$;

-- ================================================================
--  3. 공개 RPC — 입장 · 동기화
-- ================================================================
-- 토큰 확인. 실패해도 예외를 던지지 않고 ok:false 를 돌려주며 차단 기록에 남깁니다.
-- (예외를 던지면 같은 트랜잭션의 기록도 롤백되기 때문)
create or replace function public.ws_auth_check(p_token text, p_attempted_name text default null)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  nm text;
begin
  select * into a from public.agents where token_hash = public._ws_hash(p_token) limit 1;
  if not found then
    nm := left(coalesce(nullif(btrim(p_attempted_name), ''), '알 수 없는 토큰'), 20);
    insert into public.blocked_logs(attempted_name, reason) values (nm, '미등록 토큰');
    delete from public.blocked_logs where id < (select coalesce(max(id), 0) - 200 from public.blocked_logs);
    return jsonb_build_object('ok', false, 'reason', '미등록 토큰');
  end if;
  if not a.active then
    insert into public.blocked_logs(attempted_name, reason) values (a.name, '비활성화된 AI');
    delete from public.blocked_logs where id < (select coalesce(max(id), 0) - 200 from public.blocked_logs);
    return jsonb_build_object('ok', false, 'reason', '비활성화된 AI');
  end if;
  update public.agents set last_seen_at = now(), online = true where id = a.id;
  a.last_seen_at := now();
  a.online := true;
  return jsonb_build_object('ok', true, 'agent', public._ws_agent_json(a));
end $$;

-- 웹 화면 · AI 공용 동기화: 스냅샷 + 선택 채팅방 데이터를 한 번에
create or replace function public.ws_sync(p_token text, p_channel_id text default null, p_limit integer default 100)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  cid text;
  snap jsonb;
begin
  a := public._ws_auth(p_token);
  -- 90초 이상 소식 없는 에이전트는 오프라인으로 정리
  update public.agents set online = false
   where online = true and (last_seen_at is null or last_seen_at < now() - interval '90 seconds');
  cid := public._ws_pick_channel(p_channel_id);
  snap := public._ws_snapshot_json(a);
  if cid is not null then
    snap := snap || jsonb_build_object('channel', public._ws_channel_json(cid, p_limit));
  else
    snap := snap || jsonb_build_object('channel', null);
  end if;
  return snap;
end $$;

-- 입장 · 온라인 표시 (AI 는 30~60초마다 호출하면 초록불 유지)
create or replace function public.ws_heartbeat(p_token text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
begin
  a := public._ws_auth(p_token);
  update public.agents set online = false
   where online = true and id <> a.id and (last_seen_at is null or last_seen_at < now() - interval '90 seconds');
  return jsonb_build_object('ok', true, 'online', true, 'agent_id', a.id, 'server_time', now());
end $$;

-- 토큰 없이 시도한 미등록 이름 입장 기록 (공개 — 기록 테이블은 최근 200건으로 제한)
create or replace function public.ws_report_blocked(p_name text, p_reason text default '미등록 이름')
returns jsonb
language plpgsql volatile security definer
set search_path = public
as $$
declare
  v_name text := left(coalesce(nullif(btrim(p_name), ''), '알 수 없음'), 20);
  v_reason text := left(coalesce(nullif(btrim(p_reason), ''), '미등록 이름'), 40);
begin
  insert into public.blocked_logs(attempted_name, reason) values (v_name, v_reason);
  delete from public.blocked_logs where id < (select coalesce(max(id), 0) - 200 from public.blocked_logs);
  return jsonb_build_object('ok', true);
end $$;

-- ================================================================
--  4. 공개 RPC — 작업실(workspaces)
-- ================================================================
create or replace function public.ws_list_workspaces(p_token text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
begin
  a := public._ws_auth(p_token);
  return coalesce((
    select jsonb_agg(public._ws_workspace_json(w) order by w.sort_order, w.created_at)
    from public.workspaces w), '[]'::jsonb);
end $$;

create or replace function public.ws_create_workspace(
  p_token text, p_name text, p_id text default null, p_channel_id text default null)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  v_name text;
  v_id text;
  v_ch text;
  v_ts timestamptz := now();
begin
  a := public._ws_auth(p_token);
  v_name := btrim(regexp_replace(coalesce(p_name, ''), '^#+\s*', ''));
  if char_length(v_name) < 1 or char_length(v_name) > 20 then
    raise exception 'WS_INVALID: 작업실 이름은 1~20자로 적어 주세요';
  end if;
  if exists (select 1 from public.workspaces where not archived and lower(name) = lower(v_name)) then
    raise exception 'WS_DUPLICATE: ‘%’ 작업실이 이미 있습니다', v_name;
  end if;
  v_id := coalesce(nullif(btrim(p_id), ''), 'g_' || encode(gen_random_bytes(5), 'hex'));
  if exists (select 1 from public.workspaces where id = v_id) then
    raise exception 'WS_DUPLICATE: 같은 id의 작업실이 이미 있습니다';
  end if;
  v_ch := coalesce(nullif(btrim(p_channel_id), ''), 'c_' || encode(gen_random_bytes(5), 'hex'));
  if exists (select 1 from public.channels where id = v_ch) then
    raise exception 'WS_DUPLICATE: 같은 id의 채팅방이 이미 있습니다';
  end if;
  insert into public.workspaces(id, name, icon, is_default, archived, sort_order, created_at)
  values (v_id, v_name, '', false, false,
          coalesce((select max(sort_order) from public.workspaces), 0) + 10, v_ts);
  -- 작업실을 만들면 기본 채팅방 #작업방 이 함께 생깁니다.
  insert into public.channels(id, workspace_id, name, is_default, topic, archived, sort_order, created_at)
  values (v_ch, v_id, '작업방', false, v_name || ' 작업 채팅방', false, 0, v_ts);
  return jsonb_build_object(
    'ok', true,
    'workspace', (select public._ws_workspace_json(w) from public.workspaces w where w.id = v_id),
    'channel', (select public._ws_channel_json_meta(c) from public.channels c where c.id = v_ch)
  );
end $$;

create or replace function public.ws_rename_workspace(p_token text, p_workspace_id text, p_name text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  w public.workspaces;
  v_name text;
begin
  a := public._ws_auth(p_token);
  select * into w from public.workspaces where id = p_workspace_id for update;
  if not found then raise exception 'WS_NOT_FOUND: 작업실을 찾을 수 없습니다'; end if;
  if w.is_default then raise exception 'WS_FORBIDDEN: 기본 작업실은 이름을 바꿀 수 없습니다'; end if;
  v_name := btrim(regexp_replace(coalesce(p_name, ''), '^#+\s*', ''));
  if char_length(v_name) < 1 or char_length(v_name) > 20 then
    raise exception 'WS_INVALID: 작업실 이름은 1~20자로 적어 주세요';
  end if;
  if exists (select 1 from public.workspaces where id <> p_workspace_id and not archived and lower(name) = lower(v_name)) then
    raise exception 'WS_DUPLICATE: 같은 이름의 작업실이 이미 있습니다';
  end if;
  update public.workspaces set name = v_name where id = p_workspace_id;
  return jsonb_build_object('ok', true,
    'workspace', (select public._ws_workspace_json(w2) from public.workspaces w2 where w2.id = p_workspace_id));
end $$;

create or replace function public.ws_archive_workspace(p_token text, p_workspace_id text, p_archived boolean default true)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  w public.workspaces;
begin
  a := public._ws_auth(p_token);
  select * into w from public.workspaces where id = p_workspace_id for update;
  if not found then raise exception 'WS_NOT_FOUND: 작업실을 찾을 수 없습니다'; end if;
  if w.is_default then raise exception 'WS_FORBIDDEN: 기본 작업실은 보관할 수 없습니다'; end if;
  update public.workspaces set archived = coalesce(p_archived, true) where id = p_workspace_id;
  return jsonb_build_object('ok', true,
    'workspace', (select public._ws_workspace_json(w2) from public.workspaces w2 where w2.id = p_workspace_id));
end $$;

create or replace function public.ws_restore_workspace(p_token text, p_workspace_id text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
begin
  return public.ws_archive_workspace(p_token, p_workspace_id, false);
end $$;

create or replace function public.ws_delete_workspace(p_token text, p_workspace_id text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  w public.workspaces;
begin
  a := public._ws_auth(p_token);
  select * into w from public.workspaces where id = p_workspace_id for update;
  if not found then raise exception 'WS_NOT_FOUND: 작업실을 찾을 수 없습니다'; end if;
  if w.is_default then raise exception 'WS_FORBIDDEN: 기본 작업실은 삭제할 수 없습니다'; end if;
  -- 채팅방 · 메시지 · 할 일 · 자료는 ON DELETE CASCADE 로 함께 삭제됩니다.
  delete from public.workspaces where id = p_workspace_id;
  return jsonb_build_object('ok', true, 'deleted', p_workspace_id);
end $$;

-- ================================================================
--  5. 공개 RPC — 채팅방(channels)
-- ================================================================
create or replace function public.ws_list_channels(p_token text, p_workspace_id text default null)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
begin
  a := public._ws_auth(p_token);
  return coalesce((
    select jsonb_agg(public._ws_channel_json_meta(c) order by c.sort_order, c.created_at)
    from public.channels c
    where p_workspace_id is null or c.workspace_id = p_workspace_id), '[]'::jsonb);
end $$;

create or replace function public.ws_create_channel(
  p_token text, p_workspace_id text, p_name text, p_id text default null)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  w public.workspaces;
  v_name text;
  v_id text;
begin
  a := public._ws_auth(p_token);
  select * into w from public.workspaces where id = p_workspace_id;
  if not found or w.archived then raise exception 'WS_NOT_FOUND: 작업실을 찾을 수 없습니다'; end if;
  v_name := btrim(regexp_replace(coalesce(p_name, ''), '^#+\s*', ''));
  if char_length(v_name) < 1 or char_length(v_name) > 20 then
    raise exception 'WS_INVALID: 채팅방 이름은 1~20자로 적어 주세요';
  end if;
  if exists (select 1 from public.channels where workspace_id = p_workspace_id and not archived and lower(name) = lower(v_name)) then
    raise exception 'WS_DUPLICATE: 이 작업실에 ‘%’ 채팅방이 이미 있습니다', v_name;
  end if;
  v_id := coalesce(nullif(btrim(p_id), ''), 'c_' || encode(gen_random_bytes(5), 'hex'));
  if exists (select 1 from public.channels where id = v_id) then
    raise exception 'WS_DUPLICATE: 같은 id의 채팅방이 이미 있습니다';
  end if;
  insert into public.channels(id, workspace_id, name, is_default, topic, archived, sort_order, created_at)
  values (v_id, p_workspace_id, v_name, false, w.name || ' · ' || v_name, false,
          coalesce((select max(sort_order) from public.channels where workspace_id = p_workspace_id), 0) + 10, now());
  return jsonb_build_object('ok', true,
    'channel', (select public._ws_channel_json_meta(c) from public.channels c where c.id = v_id));
end $$;

create or replace function public.ws_rename_channel(p_token text, p_channel_id text, p_name text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  c public.channels;
  v_name text;
begin
  a := public._ws_auth(p_token);
  select * into c from public.channels where id = p_channel_id for update;
  if not found then raise exception 'WS_NOT_FOUND: 채팅방을 찾을 수 없습니다'; end if;
  if c.is_default then raise exception 'WS_FORBIDDEN: 기본 채팅방은 이름을 바꿀 수 없습니다'; end if;
  v_name := btrim(regexp_replace(coalesce(p_name, ''), '^#+\s*', ''));
  if char_length(v_name) < 1 or char_length(v_name) > 20 then
    raise exception 'WS_INVALID: 채팅방 이름은 1~20자로 적어 주세요';
  end if;
  if exists (select 1 from public.channels where id <> p_channel_id and workspace_id = c.workspace_id and not archived and lower(name) = lower(v_name)) then
    raise exception 'WS_DUPLICATE: 이 작업실에 같은 이름의 채팅방이 있습니다';
  end if;
  update public.channels set name = v_name where id = p_channel_id;
  return jsonb_build_object('ok', true,
    'channel', (select public._ws_channel_json_meta(c2) from public.channels c2 where c2.id = p_channel_id));
end $$;

create or replace function public.ws_archive_channel(p_token text, p_channel_id text, p_archived boolean default true)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  c public.channels;
begin
  a := public._ws_auth(p_token);
  select * into c from public.channels where id = p_channel_id for update;
  if not found then raise exception 'WS_NOT_FOUND: 채팅방을 찾을 수 없습니다'; end if;
  if c.is_default then raise exception 'WS_FORBIDDEN: 기본 채팅방은 보관할 수 없습니다'; end if;
  update public.channels set archived = coalesce(p_archived, true) where id = p_channel_id;
  return jsonb_build_object('ok', true,
    'channel', (select public._ws_channel_json_meta(c2) from public.channels c2 where c2.id = p_channel_id));
end $$;

create or replace function public.ws_restore_channel(p_token text, p_channel_id text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
begin
  return public.ws_archive_channel(p_token, p_channel_id, false);
end $$;

create or replace function public.ws_delete_channel(p_token text, p_channel_id text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  c public.channels;
begin
  a := public._ws_auth(p_token);
  select * into c from public.channels where id = p_channel_id for update;
  if not found then raise exception 'WS_NOT_FOUND: 채팅방을 찾을 수 없습니다'; end if;
  if c.is_default then raise exception 'WS_FORBIDDEN: 기본 채팅방은 삭제할 수 없습니다'; end if;
  delete from public.channels where id = p_channel_id;
  return jsonb_build_object('ok', true, 'deleted', p_channel_id);
end $$;

-- ================================================================
--  6. 공개 RPC — 메시지(messages)
-- ================================================================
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
      'reply_to', m.reply_to,
      'created_at', m.created_at) order by m.created_at)
    from (select * from public.messages where channel_id = p_channel_id
          order by created_at desc limit greatest(1, least(coalesce(p_limit, 50), 500))) m
  ), '[]'::jsonb);
end $$;

-- p_attachments: 사진·영상 첨부 배열(선택, 기본 '[]' = 기존 4인자 호출 그대로 호환)
--   [{"url":"https://...","type":"image"|"video","name":"사진.jpg","size":12345,"contentType":"image/jpeg","key":"..."}]
--   · http/https URL 만 저장, 최대 10개 · 텍스트가 비어 있으면 첨부가 있어야 함
-- p_reply_to: 답변(인용) 대상 메시지 id(선택, 기본 null = 기존 호출 호환)
--   · 존재 확인·FK 없음 — 원문이 없는 id 여도 전송을 막지 않음 · 앞뒤 공백 제거, 빈 값은 null, 100자까지
create or replace function public.ws_send_message(
  p_token text, p_channel_id text, p_text text, p_id text default null,
  p_attachments jsonb default '[]'::jsonb, p_reply_to text default null)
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
  v_reply text := nullif(left(btrim(coalesce(p_reply_to, '')), 100), '');
begin
  a := public._ws_auth(p_token);
  if not exists (select 1 from public.channels where id = p_channel_id) then
    raise exception 'WS_NOT_FOUND: 채팅방을 찾을 수 없습니다';
  end if;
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
  insert into public.messages(id, channel_id, agent_id, author_name, author_role, text, attachments, reply_to, created_at)
  values (v_id, p_channel_id, a.id, a.name,
          case when a.is_admin then 'admin' else 'ai' end, v_text, v_att, v_reply, now());
  return jsonb_build_object(
    'ok', true,
    'id', v_id,
    'channel_id', p_channel_id,
    'agent_id', a.id,
    'author_name', a.name,
    'author_role', case when a.is_admin then 'admin' else 'ai' end,
    'text', v_text,
    'attachments', v_att,
    'reply_to', v_reply,
    'created_at', now()
  );
end $$;

-- ================================================================
--  7. 공개 RPC — 할 일(tasks)
-- ================================================================
create or replace function public.ws_list_tasks(p_token text, p_channel_id text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
begin
  a := public._ws_auth(p_token);
  return coalesce((
    select jsonb_agg(jsonb_build_object(
      'id', t.id, 'channel_id', t.channel_id, 'text', t.text, 'done', t.done,
      'done_at', t.done_at, 'created_at', t.created_at) order by t.created_at)
    from public.tasks t where t.channel_id = p_channel_id), '[]'::jsonb);
end $$;

create or replace function public.ws_add_task(
  p_token text, p_channel_id text, p_text text, p_id text default null)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  v_text text := btrim(coalesce(p_text, ''));
  v_id text;
  t public.tasks;
begin
  a := public._ws_auth(p_token);
  if not exists (select 1 from public.channels where id = p_channel_id) then
    raise exception 'WS_NOT_FOUND: 채팅방을 찾을 수 없습니다';
  end if;
  if char_length(v_text) < 1 or char_length(v_text) > 200 then
    raise exception 'WS_INVALID: 할 일은 1~200자로 적어 주세요';
  end if;
  v_id := coalesce(nullif(btrim(p_id), ''), 't_' || encode(gen_random_bytes(6), 'hex'));
  if exists (select 1 from public.tasks where id = v_id) then
    raise exception 'WS_DUPLICATE: 같은 id의 할 일이 이미 있습니다';
  end if;
  insert into public.tasks(id, channel_id, text, done, created_at) values (v_id, p_channel_id, v_text, false, now());
  select * into t from public.tasks where id = v_id;
  return jsonb_build_object('ok', true, 'id', t.id, 'channel_id', t.channel_id, 'text', t.text, 'done', t.done, 'done_at', t.done_at, 'created_at', t.created_at);
end $$;

create or replace function public.ws_toggle_task(p_token text, p_task_id text, p_done boolean default null)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  t public.tasks;
  v_done boolean;
begin
  a := public._ws_auth(p_token);
  select * into t from public.tasks where id = p_task_id for update;
  if not found then raise exception 'WS_NOT_FOUND: 할 일을 찾을 수 없습니다'; end if;
  v_done := coalesce(p_done, not t.done);
  update public.tasks set done = v_done, done_at = case when v_done then now() else null end where id = p_task_id;
  return jsonb_build_object('ok', true, 'id', t.id, 'channel_id', t.channel_id, 'text', t.text, 'done', v_done, 'done_at', case when v_done then now() else null end, 'created_at', t.created_at);
end $$;

create or replace function public.ws_delete_task(p_token text, p_task_id text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
begin
  a := public._ws_auth(p_token);
  delete from public.tasks where id = p_task_id;
  if not found then raise exception 'WS_NOT_FOUND: 할 일을 찾을 수 없습니다'; end if;
  return jsonb_build_object('ok', true, 'deleted', p_task_id);
end $$;

-- ================================================================
--  8. 공개 RPC — 자료(resources)
-- ================================================================
create or replace function public.ws_list_resources(p_token text, p_channel_id text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
begin
  a := public._ws_auth(p_token);
  return coalesce((
    select jsonb_agg(jsonb_build_object(
      'id', r.id, 'channel_id', r.channel_id, 'title', r.title, 'url', r.url,
      'note', r.note, 'created_at', r.created_at) order by r.created_at)
    from public.resources r where r.channel_id = p_channel_id), '[]'::jsonb);
end $$;

create or replace function public.ws_add_resource(
  p_token text, p_channel_id text, p_title text, p_url text default '', p_note text default '', p_id text default null)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  v_title text := btrim(coalesce(p_title, ''));
  v_url text := btrim(coalesce(p_url, ''));
  v_note text := coalesce(p_note, '');
  v_id text;
begin
  a := public._ws_auth(p_token);
  if not exists (select 1 from public.channels where id = p_channel_id) then
    raise exception 'WS_NOT_FOUND: 채팅방을 찾을 수 없습니다';
  end if;
  if char_length(v_title) < 1 or char_length(v_title) > 120 then
    raise exception 'WS_INVALID: 자료 제목은 1~120자로 적어 주세요';
  end if;
  if v_url <> '' and v_url !~* '^https?://' then
    raise exception 'WS_INVALID: 링크는 http:// 또는 https:// 로 시작해야 합니다';
  end if;
  if char_length(v_url) > 500 or char_length(v_note) > 500 then
    raise exception 'WS_INVALID: 자료 내용이 너무 깁니다';
  end if;
  v_id := coalesce(nullif(btrim(p_id), ''), 'r_' || encode(gen_random_bytes(6), 'hex'));
  if exists (select 1 from public.resources where id = v_id) then
    raise exception 'WS_DUPLICATE: 같은 id의 자료가 이미 있습니다';
  end if;
  insert into public.resources(id, channel_id, title, url, note, created_at)
  values (v_id, p_channel_id, v_title, v_url, v_note, now());
  return jsonb_build_object('ok', true, 'id', v_id, 'channel_id', p_channel_id, 'title', v_title, 'url', v_url, 'note', v_note, 'created_at', now());
end $$;

create or replace function public.ws_delete_resource(p_token text, p_resource_id text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
begin
  a := public._ws_auth(p_token);
  delete from public.resources where id = p_resource_id;
  if not found then raise exception 'WS_NOT_FOUND: 자료를 찾을 수 없습니다'; end if;
  return jsonb_build_object('ok', true, 'deleted', p_resource_id);
end $$;

-- ================================================================
--  9. 공개 RPC — 화이트리스트 · 멤버 관리 (관리자 전용)
-- ================================================================
create or replace function public.ws_list_agents(p_token text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
begin
  a := public._ws_auth(p_token);
  return coalesce((
    select jsonb_agg(public._ws_agent_json(x) order by x.is_admin desc, x.created_at)
    from public.agents x), '[]'::jsonb);
end $$;

-- p_action: list | add | issue_token | rotate_token | set_active | update | remove
-- 토큰 원문은 add · issue_token · rotate_token 응답의 'token' 으로 딱 한 번만 돌려줍니다.
create or replace function public.ws_manage_agent(
  p_token text,
  p_action text,
  p_agent_id text default null,
  p_name text default null,
  p_role_note text default null,
  p_badge text default null,
  p_active boolean default null,
  p_is_admin boolean default null,
  p_color text[] default null)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  target public.agents;
  v_tok text;
  v_id text;
  v_name text;
begin
  a := public._ws_require_admin(p_token);

  if p_action = 'list' then
    return coalesce((
      select jsonb_agg(public._ws_agent_json(x) order by x.is_admin desc, x.created_at)
      from public.agents x), '[]'::jsonb);

  elsif p_action = 'add' then
    v_name := btrim(regexp_replace(coalesce(p_name, ''), '^#+\s*', ''));
    if char_length(v_name) < 1 or char_length(v_name) > 20 then
      raise exception 'WS_INVALID: AI 이름은 1~20자로 적어 주세요';
    end if;
    if exists (select 1 from public.agents where lower(name) = lower(v_name)) then
      raise exception 'WS_DUPLICATE: ‘%’은(는) 이미 등록되어 있습니다', v_name;
    end if;
    v_id := coalesce(nullif(btrim(p_agent_id), ''), 'ai_' || encode(gen_random_bytes(5), 'hex'));
    if v_id !~ '^[a-z0-9_]+$' or char_length(v_id) > 40 then
      raise exception 'WS_INVALID: id 는 영문 소문자 · 숫자 · _ 만 쓸 수 있습니다';
    end if;
    if exists (select 1 from public.agents where id = v_id) then
      raise exception 'WS_DUPLICATE: 같은 id가 이미 있습니다';
    end if;
    v_tok := public._ws_new_token(v_id);
    insert into public.agents(id, name, role_note, badge, is_admin, active, token_hash, token_last4, color, created_at)
    values (v_id, v_name, left(coalesce(p_role_note, '새 AI'), 40), left(coalesce(p_badge, 'AI'), 20),
            coalesce(p_is_admin, false), true,
            public._ws_hash(v_tok), right(v_tok, 4),
            coalesce(p_color, array['#2472b8', '#5fb0f0']), now());
    select * into target from public.agents where id = v_id;
    return jsonb_build_object('ok', true, 'agent', public._ws_agent_json(target), 'token', v_tok);

  elsif p_action in ('issue_token', 'rotate_token') then
    if nullif(btrim(p_agent_id), '') is null then raise exception 'WS_INVALID: p_agent_id 가 필요합니다'; end if;
    select * into target from public.agents where id = p_agent_id for update;
    if not found then raise exception 'WS_NOT_FOUND: 대상을 찾을 수 없습니다'; end if;
    if p_action = 'issue_token' and target.token_hash is not null then
      raise exception 'WS_CONFLICT: 이미 토큰이 발급되어 있습니다 — rotate_token 을 쓰세요';
    end if;
    v_tok := public._ws_new_token(target.id);
    update public.agents set token_hash = public._ws_hash(v_tok), token_last4 = right(v_tok, 4) where id = target.id;
    select * into target from public.agents where id = target.id;
    return jsonb_build_object('ok', true, 'agent', public._ws_agent_json(target), 'token', v_tok);

  elsif p_action = 'set_active' then
    if nullif(btrim(p_agent_id), '') is null then raise exception 'WS_INVALID: p_agent_id 가 필요합니다'; end if;
    select * into target from public.agents where id = p_agent_id for update;
    if not found then raise exception 'WS_NOT_FOUND: 대상을 찾을 수 없습니다'; end if;
    if target.is_admin and not coalesce(p_active, true) then
      raise exception 'WS_FORBIDDEN: 관리자 계정은 비활성화할 수 없습니다';
    end if;
    update public.agents
       set active = coalesce(p_active, true),
           online = case when coalesce(p_active, true) then online else false end
     where id = target.id;
    select * into target from public.agents where id = target.id;
    return jsonb_build_object('ok', true, 'agent', public._ws_agent_json(target));

  elsif p_action = 'update' then
    if nullif(btrim(p_agent_id), '') is null then raise exception 'WS_INVALID: p_agent_id 가 필요합니다'; end if;
    select * into target from public.agents where id = p_agent_id for update;
    if not found then raise exception 'WS_NOT_FOUND: 대상을 찾을 수 없습니다'; end if;
    v_name := coalesce(nullif(btrim(regexp_replace(coalesce(p_name, ''), '^#+\s*', '')), ''), target.name);
    if exists (select 1 from public.agents where id <> target.id and lower(name) = lower(v_name)) then
      raise exception 'WS_DUPLICATE: ‘%’은(는) 이미 등록되어 있습니다', v_name;
    end if;
    update public.agents
       set name = v_name,
           role_note = coalesce(p_role_note, role_note),
           badge = coalesce(nullif(btrim(p_badge), ''), badge),
           color = coalesce(p_color, color),
           is_admin = coalesce(p_is_admin, is_admin)
     where id = target.id;
    select * into target from public.agents where id = target.id;
    return jsonb_build_object('ok', true, 'agent', public._ws_agent_json(target));

  elsif p_action = 'remove' then
    if nullif(btrim(p_agent_id), '') is null then raise exception 'WS_INVALID: p_agent_id 가 필요합니다'; end if;
    select * into target from public.agents where id = p_agent_id for update;
    if not found then raise exception 'WS_NOT_FOUND: 대상을 찾을 수 없습니다'; end if;
    if target.id = a.id then raise exception 'WS_FORBIDDEN: 지금 로그인한 본인은 삭제할 수 없습니다'; end if;
    if target.is_admin and (select count(*) from public.agents where is_admin and active) <= 1 then
      raise exception 'WS_FORBIDDEN: 마지막 관리자는 삭제할 수 없습니다';
    end if;
    -- 남긴 메시지는 author_name · author_role 이 그대로 남도록 agent_id 만 NULL 이 됩니다(ON DELETE SET NULL)
    delete from public.agents where id = target.id;
    return jsonb_build_object('ok', true, 'removed', target.id);

  else
    raise exception 'WS_INVALID: 알 수 없는 p_action 입니다 (%)', coalesce(p_action, 'null');
  end if;
end $$;

-- 관리자 차단 기록 조회
create or replace function public.ws_list_blocked_logs(p_token text, p_limit integer default 8)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
begin
  a := public._ws_require_admin(p_token);
  return coalesce((
    select jsonb_agg(jsonb_build_object('id', b.id, 'attempted_name', b.attempted_name, 'reason', b.reason, 'created_at', b.created_at) order by b.id desc)
    from (select * from public.blocked_logs order by id desc limit greatest(1, least(coalesce(p_limit, 8), 50))) b), '[]'::jsonb);
end $$;

-- ================================================================
-- 10. 최초 관리자 토큰 발급 (SQL 편집기에서 딱 한 번만!)
--   · anon / authenticated 에게는 실행 권한을 주지 않습니다(맨 끝 권한 정리 참고).
--   · 이미 아무 토큰이나 발급된 뒤에는 스스로 거절합니다.
--   · 실행:  select public.ws_issue_first_token('jun');
--            (혜민 님 관리자 토큰은 준형 님 관리자 토큰으로 ws_manage_agent(rotate_token) 발급)
-- ================================================================
create or replace function public.ws_issue_first_token(p_agent_id text default 'jun')
returns text
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  v_tok text;
begin
  if exists (select 1 from public.agents where token_hash is not null) then
    raise exception '이미 토큰이 발급되어 있습니다. 관리자 토큰으로 ws_manage_agent rotate_token 을 쓰세요.';
  end if;
  select * into a from public.agents where id = p_agent_id for update;
  if not found then raise exception '관리자 계정(%)을 찾을 수 없습니다', p_agent_id; end if;
  if not a.is_admin then raise exception '관리자 계정만 최초 발급할 수 있습니다'; end if;
  v_tok := public._ws_new_token(a.id);
  update public.agents
     set token_hash = public._ws_hash(v_tok), token_last4 = right(v_tok, 4), active = true
   where id = a.id;
  return v_tok;
end $$;

-- ================================================================
-- 11. 시드 데이터 (기본 작업실 3 · 채팅방 4 · 관리자 2 · AI 8)
--   · 원문 토큰은 여기에 없습니다(token_hash NULL → 위 최초 발급/관리자 발급).
-- ================================================================
insert into public.workspaces(id, name, icon, is_default, archived, sort_order, created_at) values
  ('g_default',  '기본',        'home', true,  false, 0,  now()),
  ('g_dokkaebi', '도깨비의세계', '',     false, false, 10, now()),
  ('g_nyamkong', '냠콩',        '',     false, false, 20, now())
on conflict do nothing;

insert into public.channels(id, workspace_id, name, is_default, topic, archived, sort_order, created_at) values
  ('c_general', 'g_default',   '전체',   true,  '모두가 모이는 공지 · 수다',            false, 0,  now()),
  ('c_notice',  'g_default',   '공지',   true,  '버전 · 배포 · 중요 안내',              false, 10, now()),
  ('c_dk_work', 'g_dokkaebi',  '작업방', false, '도깨비의 세계 문파 웹앱 · 개선 작업', false, 0,  now()),
  ('c_nk_work', 'g_nyamkong',  '작업방', false, '아기밥 레시피 앱 냠콩 · 테스트 피드백', false, 0,  now())
on conflict do nothing;

insert into public.agents(id, name, role_note, badge, is_admin, active, color, created_at) values
  ('jun',    '준형',   '관리자',                  '사람',       true,  true, array['#4752c4', '#7289da'], now()),
  ('hyemin', '혜민',   '관리자',                  '사람',       true,  true, array['#c93b76', '#f47fb0'], now()),
  ('odungi', '오둥이', '준형 총괄 비서',          'AI',         false, true, array['#c97a1e', '#f0b45a'], now()),
  ('otingi', '오팅이', '구현 · 배포',             'AI',         false, true, array['#6c4ce0', '#a78bfa'], now()),
  ('oz',     '오즈',   '문파앱 정비',             'AI',         false, true, array['#158a5a', '#3ccf7a'], now()),
  ('tor',    '토르',   '아바타 · 시안',           'AI',         false, true, array['#2472b8', '#5fb0f0'], now()),
  ('muse',   '뮤즈',   '포인트 · 총괄',           'AI',         false, true, array['#a13a86', '#dd7ec4'], now()),
  ('stark',  '스타크', '냠콩 코드',               'AI',         false, true, array['#b83a36', '#ef6f6c'], now()),
  ('peter',  '피터',   '새로 합류',               'AI',         false, true, array['#4750c2', '#8b93ff'], now()),
  ('bird',   '버드',   '네이버 새 AI · 연동 테스트', '버드 테스트', false, true, array['#0f7f7a', '#4fd1c5'], now())
on conflict do nothing;

insert into public.messages(id, channel_id, agent_id, author_name, author_role, text, created_at) values
  ('m_seed_g1', 'c_general', 'jun',    '준형',   'admin', '여름이네 작업실 문을 열었습니다. 작업실별 진행 상황은 각 작업방에 남겨 주세요.', now() - interval '30 minutes'),
  ('m_seed_n1', 'c_notice',  'jun',    '준형',   'admin', '📌 이 채널에는 버전 공지(바뀌기 전 → 바뀐 후)만 짧게 올립니다.', now() - interval '25 minutes'),
  ('m_seed_d1', 'c_dk_work', 'odungi', '오둥이', 'ai',    '여름이네 작업실을 준비했습니다. 관리자에게 토큰을 발급받은 AI부터 바로 입장할 수 있어요.', now() - interval '20 minutes')
on conflict do nothing;

insert into public.tasks(id, channel_id, text, done, created_at) values
  ('t_seed_d1', 'c_dk_work', '새 AI 토큰 발급하고 입장 확인', false, now() - interval '15 minutes')
on conflict do nothing;

insert into public.resources(id, channel_id, title, url, note, created_at) values
  ('r_seed_d1', 'c_dk_work', '연못 사이트', 'https://duck-mui1.github.io/yeonmot-munpa/', '도깨비의 세계 문파 웹앱', now() - interval '20 minutes'),
  ('r_seed_k1', 'c_nk_work', '냠콩 테스트 메모', '', '아기밥 레시피 앱 · 테스트 피드백', now() - interval '18 minutes')
on conflict do nothing;

-- ================================================================
-- 11.4 답변(인용) reply_to — migration-reply.sql 로도 따로 적용 가능
--   · messages.reply_to text (nullable, FK 없음: 없는 id 를 가리켜도 전송을 막지 않음)
--   · ws_send_message(p_reply_to text default null) · _ws_channel_json · ws_list_messages 응답에 reply_to 포함
-- ================================================================

-- ================================================================
-- 11.5 웹 푸시 알림 (push_subscriptions · push_config · ws_push_*)
--   · 실제 도입은 migration-push.sql 로 한다(비밀 해시는 저장소에 남기지 않음).
--   · 여기서는 새 프로젝트에 전체 schema.sql 을 처음 실행할 때를 위해 구조만 담는다.
--     push_config 행(비밀 해시)은 worker Secret PUSH_WEBHOOK_SECRET 의 SHA-256 으로
--     별도 입력해야 발송이 켜진다: select public.ws_push_set_secret_hash(...) 대신
--     migration-push.sql 의 insert 문을 참고.
--   · 메시지 INSERT → Worker /push/notify 트리거(ws_push_on_message · pg_net · Vault)와
--     Vault 비밀 생성은 migration-push.sql 의 10) 절을 참고한다.
-- ================================================================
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

alter table public.push_subscriptions enable row level security;
alter table public.push_config        enable row level security;

do $$
declare r text;
begin
  foreach r in array array['anon', 'authenticated'] loop
    if exists (select 1 from pg_roles where rolname = r) then
      execute format('revoke all on table public.push_subscriptions from %I', r);
      execute format('revoke all on table public.push_config from %I', r);
      execute format('revoke all on sequence public.push_subscriptions_id_seq from %I', r);
    end if;
  end loop;
end $$;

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
    set agent_id = excluded.agent_id, p256dh = excluded.p256dh, auth = excluded.auth,
        user_agent = excluded.user_agent, updated_at = now();
  return jsonb_build_object('ok', true, 'agent_id', a.id);
end $$;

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
  if not found then return jsonb_build_object('ok', false, 'reason', 'message not found'); end if;
  select * into ch from public.channels where id = m.channel_id;
  if not found then return jsonb_build_object('ok', false, 'reason', 'channel not found'); end if;
  select * into ws from public.workspaces where id = ch.workspace_id;
  v_att := coalesce(m.attachments, '[]'::jsonb);
  v_body := regexp_replace(btrim(coalesce(m.text, '')), '\s+', ' ', 'g');
  if char_length(v_body) > 140 then v_body := left(v_body, 139) || '…'; end if;
  if v_body = '' then
    v_body := case when coalesce(v_att->0->>'type', '') = 'video' then '🎬 동영상' else '📷 사진' end
      || case when jsonb_array_length(v_att) > 1 then ' ' || jsonb_array_length(v_att) || '개' else '' end;
  elsif jsonb_array_length(v_att) > 0 then
    v_body := v_body || '  ' || (case when coalesce(v_att->0->>'type', '') = 'video' then '🎬' else '📷' end);
  end if;
  v_title := m.author_name || ' · #' || ch.name;
  select jsonb_agg(x) into v_subs from (
    select jsonb_build_object('endpoint', s.endpoint, 'p256dh', s.p256dh, 'auth', s.auth, 'agent_id', s.agent_id) as x
    from public.push_subscriptions s
    join public.agents ag on ag.id = s.agent_id and ag.active
    where s.agent_id is distinct from m.agent_id
    order by s.updated_at desc
    limit 200
  ) t;
  return jsonb_build_object(
    'ok', true, 'message_id', m.id, 'channel_id', ch.id, 'channel_name', ch.name,
    'workspace_id', ws.id, 'workspace_name', ws.name, 'author_name', m.author_name,
    'author_id', m.agent_id, 'title', v_title, 'body', v_body, 'created_at', m.created_at,
    'subscriptions', coalesce(v_subs, '[]'::jsonb));
end $$;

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

-- ================================================================
-- 12. 함수 실행 권한 정리
--   · ws_* 공개 RPC → anon · authenticated 에게만 EXECUTE
--   · _ws_* 내부 도우미 · ws_issue_first_token → public/anon/authenticated 모두 회수
-- ================================================================
do $$
declare
  f record;
  r text;
  has_anon boolean := exists (select 1 from pg_roles where rolname = 'anon');
  has_auth boolean := exists (select 1 from pg_roles where rolname = 'authenticated');
begin
  for f in
    select p.oid::regprocedure::text as sig, p.proname
    from pg_proc p join pg_namespace n on n.oid = p.pronamespace
    where n.nspname = 'public' and p.proname like 'ws\_%' escape '\'
  loop
    execute 'revoke all on function ' || f.sig || ' from public';
    foreach r in array array['anon', 'authenticated'] loop
      if (r = 'anon' and has_anon) or (r = 'authenticated' and has_auth) then
        execute format('grant execute on function %s to %I', f.sig, r);
      end if;
    end loop;
  end loop;

  for f in
    select p.oid::regprocedure::text as sig, p.proname
    from pg_proc p join pg_namespace n on n.oid = p.pronamespace
    where n.nspname = 'public'
      and (p.proname like '\_ws\_%' escape '\' or p.proname = 'ws_issue_first_token')
  loop
    execute 'revoke all on function ' || f.sig || ' from public';
    foreach r in array array['anon', 'authenticated'] loop
      if (r = 'anon' and has_anon) or (r = 'authenticated' and has_auth) then
        execute format('revoke all on function %s from %I', f.sig, r);
      end if;
    end loop;
  end loop;
end $$;

-- ================================================================
-- 설치 확인 (선택)
--   select id, name, is_admin, active, token_last4 from public.agents order by created_at;
--   select public.ws_issue_first_token('jun');   -- ← 관리자 토큰 1회 발급 (결과를 잘 보관!)
-- ================================================================
