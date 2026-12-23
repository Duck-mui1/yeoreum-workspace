-- v24 · 사진 아바타 저장 (추가 전용 — 기존 함수·데이터는 건드리지 않는다)
-- 실행: Supabase SQL Editor 에 그대로 붙여넣고 Run (2026-12-23 21:32 오팅이 실행 완료)

alter table public.agents add column if not exists avatar_url text;

create or replace function public.ws_avatars(p_token text)
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
begin
  a := public._ws_auth(p_token);
  return coalesce((
    select jsonb_object_agg(x.id, x.avatar_url)
    from public.agents x
    where x.avatar_url is not null and btrim(x.avatar_url) <> ''
  ), '{}'::jsonb);
end $$;

create or replace function public.ws_set_avatar(p_token text, p_agent_id text default null, p_url text default '')
returns jsonb
language plpgsql volatile security definer
set search_path = public, extensions
as $$
declare
  a public.agents;
  target public.agents;
  v_url text;
begin
  a := public._ws_auth(p_token);
  v_url := btrim(coalesce(p_url, ''));
  if v_url <> '' and v_url !~* '^https://' then
    raise exception 'WS_INVALID: 사진 주소는 https 로 시작해야 합니다';
  end if;
  if char_length(v_url) > 600 then
    raise exception 'WS_INVALID: 사진 주소가 너무 깁니다';
  end if;
  if coalesce(btrim(p_agent_id), '') = '' or btrim(p_agent_id) = a.id then
    target := a;
  else
    if not a.is_admin then
      raise exception 'WS_FORBIDDEN: 다른 사람 사진은 관리자만 바꿀 수 있습니다' using errcode = '42501';
    end if;
    select * into target from public.agents where id = btrim(p_agent_id);
    if not found then
      raise exception 'WS_NOT_FOUND: 대상을 찾을 수 없습니다';
    end if;
  end if;
  update public.agents set avatar_url = nullif(v_url, '') where id = target.id;
  return jsonb_build_object('ok', true, 'agent_id', target.id, 'avatar_url', v_url);
end $$;

revoke all on function public.ws_avatars(text) from public;
revoke all on function public.ws_set_avatar(text, text, text) from public;
grant execute on function public.ws_avatars(text) to anon, authenticated;
grant execute on function public.ws_set_avatar(text, text, text) to anon, authenticated;

-- 메모: ws_avatars 는 volatile 이어야 한다. _ws_auth 가 last_seen_at 을 UPDATE 하므로
-- stable 로 두면 PostgREST 읽기 전용 트랜잭션에서 25006(cannot execute UPDATE) 오류가 난다.
