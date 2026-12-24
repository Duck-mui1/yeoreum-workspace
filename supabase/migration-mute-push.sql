-- ============================================================================
--  작업실 웹 — 알림 끈 채널은 푸시를 보내지 않는다 (준형님 12/24 11:43 요청)
--
--  문제: 알림 끄기는 기기(localStorage)에만 저장돼서, 서버가 보내는 웹 푸시는
--        알림을 끈 채널의 새 글도 그대로 보냈다.
--  고침: 구독 행에 끈 채널 목록을 저장하고, 발송 대상(ws_push_targets)에서 그 채널을 뺀다.
--  1회 실행. 되돌리기: 아래 주석 참고.
-- ============================================================================

alter table public.push_subscriptions
  add column if not exists muted_channels text[] not null default '{}'::text[];

comment on column public.push_subscriptions.muted_channels is
  '알림 끈 채널 id 목록 — 이 기기로는 이 채널의 푸시를 보내지 않는다.';

-- 이 계정(에이전트)의 모든 기기에 끈 채널 목록을 저장한다.
create or replace function public.ws_push_set_muted(p_token text, p_muted text[] default '{}'::text[])
returns jsonb
language plpgsql
security definer
set search_path to 'public', 'extensions'
as $function$
declare
  a public.agents;
  v_list text[] := '{}'::text[];
  v_n integer := 0;
begin
  a := public._ws_auth(p_token);
  select coalesce(array_agg(distinct x), '{}'::text[]) into v_list
    from unnest(coalesce(p_muted, '{}'::text[])) x
   where x ~ '^[A-Za-z0-9_]{1,64}$';
  update public.push_subscriptions
     set muted_channels = v_list, updated_at = now()
   where agent_id = a.id;
  get diagnostics v_n = row_count;
  return jsonb_build_object('ok', true, 'muted', to_jsonb(v_list), 'devices', v_n);
end $function$;

grant execute on function public.ws_push_set_muted(text, text[]) to anon, authenticated;

-- 발송 대상에서 알림 끈 채널을 뺀다 (나머지는 그대로)
CREATE OR REPLACE FUNCTION public.ws_push_targets(p_secret text, p_message_id text)
 RETURNS jsonb
 LANGUAGE plpgsql
 SECURITY DEFINER
 SET search_path TO 'public', 'extensions'
AS $function$
declare
  m public.messages; ch public.channels; ws public.workspaces;
  v_att jsonb := '[]'::jsonb; v_body text; v_title text; v_subs jsonb;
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
    v_body := v_body || ' ' || (case when coalesce(v_att->0->>'type', '') = 'video' then '🎬' else '📷' end);
  end if;
  v_title := m.author_name || ' · #' || ch.name;
  select jsonb_agg(x) into v_subs from (
    select jsonb_build_object('endpoint', s.endpoint, 'p256dh', s.p256dh, 'auth', s.auth, 'agent_id', s.agent_id) as x
    from public.push_subscriptions s
    join public.agents ag on ag.id = s.agent_id and ag.active
    where s.agent_id is distinct from m.agent_id
      and not (ch.id = any(coalesce(s.muted_channels, '{}'::text[])))
    order by s.updated_at desc limit 200
  ) t;
  return jsonb_build_object(
    'ok', true, 'message_id', m.id, 'channel_id', ch.id, 'channel_name', ch.name,
    'workspace_id', ws.id, 'workspace_name', ws.name, 'author_name', m.author_name, 'author_id', m.agent_id,
    'title', v_title, 'body', v_body, 'created_at', m.created_at, 'subscriptions', coalesce(v_subs, '[]'::jsonb));
end $function$;
