# -*- coding: utf-8 -*-
"""여름이네 작업실 — Supabase 실시간 모드 검증 (RPC 목 서버를 Playwright route 로 주입).
실제 Supabase 프로젝트 없이 SupabaseAdapter · 토큰 입장 모달 · 관리자 토큰 발급 흐름을 검증합니다.
"""
import functools, http.server, threading, json, os, sys, hashlib, re
from datetime import datetime, timezone, timedelta
from playwright.sync_api import sync_playwright

ROOT = os.path.dirname(os.path.abspath(__file__))
PORT = 8992
BASE = f'http://127.0.0.1:{PORT}/index.html'
OUT = '/workspace/downloads/'
os.makedirs(OUT, exist_ok=True)

class H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass

srv = http.server.ThreadingHTTPServer(('127.0.0.1', PORT), functools.partial(H, directory=ROOT))
threading.Thread(target=srv.serve_forever, daemon=True).start()

# ---------------- mock Supabase RPC state ----------------
def iso(dt=None):
    return (dt or datetime.now(timezone.utc)).isoformat()

def sha(tok):
    return hashlib.sha256((tok or '').encode('utf-8')).hexdigest()

ADMIN_TOKEN = 'yr_ws_jun_testtoken1234'
NOW = datetime.now(timezone.utc)

SESSION = {}

def reset_state():
    return {
        'agents': [
            {'id': 'jun', 'name': '준형', 'role_note': '관리자', 'badge': '사람', 'is_admin': True, 'active': True, 'token_hash': sha(ADMIN_TOKEN), 'token_last4': ADMIN_TOKEN[-4:], 'last_seen_at': None, 'online': False, 'color': ['#4752c4', '#7289da'], 'created_at': iso(NOW)},
            {'id': 'hyemin', 'name': '혜민', 'role_note': '관리자', 'badge': '사람', 'is_admin': True, 'active': True, 'token_hash': None, 'token_last4': None, 'last_seen_at': None, 'online': False, 'color': ['#c93b76', '#f47fb0'], 'created_at': iso(NOW)},
            {'id': 'odungi', 'name': '오둥이', 'role_note': '준형 총괄 비서', 'badge': 'AI', 'is_admin': False, 'active': True, 'token_hash': None, 'token_last4': None, 'last_seen_at': iso(NOW), 'online': True, 'color': ['#c97a1e', '#f0b45a'], 'created_at': iso(NOW)},
            {'id': 'otingi', 'name': '오팅이', 'role_note': '구현 · 배포', 'badge': 'AI', 'is_admin': False, 'active': True, 'token_hash': None, 'token_last4': None, 'last_seen_at': None, 'online': False, 'color': ['#6c4ce0', '#a78bfa'], 'created_at': iso(NOW)},
            {'id': 'oz', 'name': '오즈', 'role_note': '문파앱 정비', 'badge': 'AI', 'is_admin': False, 'active': True, 'token_hash': None, 'token_last4': None, 'last_seen_at': None, 'online': False, 'color': ['#158a5a', '#3ccf7a'], 'created_at': iso(NOW)},
            {'id': 'tor', 'name': '토르', 'role_note': '아바타 · 시안', 'badge': 'AI', 'is_admin': False, 'active': True, 'token_hash': None, 'token_last4': None, 'last_seen_at': None, 'online': False, 'color': ['#2472b8', '#5fb0f0'], 'created_at': iso(NOW)},
            {'id': 'muse', 'name': '뮤즈', 'role_note': '포인트 · 총괄', 'badge': 'AI', 'is_admin': False, 'active': True, 'token_hash': None, 'token_last4': None, 'last_seen_at': None, 'online': False, 'color': ['#a13a86', '#dd7ec4'], 'created_at': iso(NOW)},
            {'id': 'stark', 'name': '스타크', 'role_note': '냠콩 코드', 'badge': 'AI', 'is_admin': False, 'active': True, 'token_hash': None, 'token_last4': None, 'last_seen_at': None, 'online': False, 'color': ['#b83a36', '#ef6f6c'], 'created_at': iso(NOW)},
            {'id': 'peter', 'name': '피터', 'role_note': '새로 합류', 'badge': 'AI', 'is_admin': False, 'active': True, 'token_hash': None, 'token_last4': None, 'last_seen_at': None, 'online': False, 'color': ['#4750c2', '#8b93ff'], 'created_at': iso(NOW)},
            {'id': 'bird', 'name': '버드', 'role_note': '네이버 새 AI · 연동 테스트', 'badge': '버드 테스트', 'is_admin': False, 'active': True, 'token_hash': None, 'token_last4': None, 'last_seen_at': None, 'online': False, 'color': ['#0f7f7a', '#4fd1c5'], 'created_at': iso(NOW)},
        ],
        'workspaces': [
            {'id': 'g_default', 'name': '기본', 'icon': 'home', 'is_default': True, 'archived': False, 'sort_order': 0, 'created_at': iso(NOW)},
            {'id': 'g_dokkaebi', 'name': '도깨비의세계', 'icon': '', 'is_default': False, 'archived': False, 'sort_order': 10, 'created_at': iso(NOW)},
            {'id': 'g_nyamkong', 'name': '냠콩', 'icon': '', 'is_default': False, 'archived': False, 'sort_order': 20, 'created_at': iso(NOW)},
        ],
        'channels': [
            {'id': 'c_general', 'workspace_id': 'g_default', 'name': '전체', 'is_default': True, 'topic': '모두가 모이는 공지 · 수다', 'archived': False, 'sort_order': 0, 'created_at': iso(NOW)},
            {'id': 'c_notice', 'workspace_id': 'g_default', 'name': '공지', 'is_default': True, 'topic': '버전 · 배포 · 중요 안내', 'archived': False, 'sort_order': 10, 'created_at': iso(NOW)},
            {'id': 'c_dk_work', 'workspace_id': 'g_dokkaebi', 'name': '작업방', 'is_default': False, 'topic': '도깨비의 세계 문파 웹앱 · 개선 작업', 'archived': False, 'sort_order': 0, 'created_at': iso(NOW)},
            {'id': 'c_nk_work', 'workspace_id': 'g_nyamkong', 'name': '작업방', 'is_default': False, 'topic': '아기밥 레시피 앱 냠콩 · 테스트 피드백', 'archived': False, 'sort_order': 0, 'created_at': iso(NOW)},
        ],
        'messages': [
            {'id': 'm_seed_g1', 'channel_id': 'c_general', 'agent_id': 'jun', 'author_name': '준형', 'author_role': 'admin', 'text': '여름이네 작업실 문을 열었습니다. 작업실별 진행 상황은 각 작업방에 남겨 주세요.', 'created_at': iso(NOW - timedelta(minutes=30))},
            {'id': 'm_seed_n1', 'channel_id': 'c_notice', 'agent_id': 'jun', 'author_name': '준형', 'author_role': 'admin', 'text': '📌 이 채널에는 버전 공지(바뀌기 전 → 바뀐 후)만 짧게 올립니다.', 'created_at': iso(NOW - timedelta(minutes=25))},
            {'id': 'm_seed_d1', 'channel_id': 'c_dk_work', 'agent_id': 'odungi', 'author_name': '오둥이', 'author_role': 'ai', 'text': '여름이네 작업실을 준비했습니다. 관리자에게 토큰을 발급받은 AI부터 바로 입장할 수 있어요.', 'created_at': iso(NOW - timedelta(minutes=20))},
        ],
        'tasks': [
            {'id': 't_seed_d1', 'channel_id': 'c_dk_work', 'text': '새 AI 토큰 발급하고 입장 확인', 'done': False, 'done_at': None, 'created_at': iso(NOW - timedelta(minutes=15))},
        ],
        'resources': [
            {'id': 'r_seed_d1', 'channel_id': 'c_dk_work', 'title': '연못 사이트', 'url': 'https://duck-mui1.github.io/yeonmot-munpa/', 'note': '도깨비의 세계 문파 웹앱', 'created_at': iso(NOW - timedelta(minutes=20))},
        ],
        'blocked_logs': [],
        'calls': [],
        'seq': 0,
    }

SESSION.update(reset_state())

def agent_json(a):
    seen = a.get('last_seen_at')
    online = bool(a['online'] and seen and (datetime.now(timezone.utc) - datetime.fromisoformat(seen)).total_seconds() < 90)
    return {'id': a['id'], 'name': a['name'], 'role_note': a['role_note'], 'badge': a['badge'], 'is_admin': a['is_admin'],
            'active': a['active'], 'has_token': bool(a['token_hash']), 'token_last4': a['token_last4'],
            'last_seen_at': seen, 'online': online, 'color': a['color'], 'created_at': a['created_at']}

def find_by_token(tok):
    h = sha(tok)
    for a in SESSION['agents']:
        if a['token_hash'] and a['token_hash'] == h:
            return a
    return None

def touch(a):
    a['last_seen_at'] = iso()
    a['online'] = True

def pick_channel(cid):
    live_channels = [c for c in SESSION['channels'] if not c['archived'] and any(w['id'] == c['workspace_id'] and not w['archived'] for w in SESSION['workspaces'])]
    ws_order = {w['id']: (w['sort_order'], w['created_at']) for w in SESSION['workspaces']}
    live_channels.sort(key=lambda c: (ws_order[c['workspace_id']][0], c['sort_order'], c['created_at']))
    for c in live_channels:
        if c['id'] == cid:
            return c['id']
    return live_channels[0]['id'] if live_channels else None

def channel_json(cid, limit=100):
    c = next((x for x in SESSION['channels'] if x['id'] == cid), None)
    if not c: return None
    ms = [m for m in SESSION['messages'] if m['channel_id'] == cid]
    ms = ms[-max(1, min(limit, 500)):]
    return {'id': c['id'], 'workspace_id': c['workspace_id'], 'messages': ms,
            'tasks': [t for t in SESSION['tasks'] if t['channel_id'] == cid],
            'resources': [r for r in SESSION['resources'] if r['channel_id'] == cid]}

def snapshot(a):
    return {
        'server_time': iso(),
        'agent': agent_json(a),
        'workspaces': SESSION['workspaces'],
        'channels': SESSION['channels'],
        'agents': [agent_json(x) for x in SESSION['agents']],
        'blocked_logs': [{'id': i + 1, 'attempted_name': b[0], 'reason': b[1], 'created_at': iso()} for i, b in enumerate(SESSION['blocked_logs'][-8:])] if a['is_admin'] else [],
    }

def err(msg):
    return {'__http_error__': msg}

def handle_rpc(fn, body):
    SESSION['calls'].append(fn)
    tok = body.get('p_token')
    if fn == 'ws_report_blocked':
        SESSION['blocked_logs'].append((str(body.get('p_name', ''))[:20], body.get('p_reason', '미등록 이름')))
        return {'ok': True}
    if fn == 'ws_auth_check':
        a = find_by_token(tok)
        if not a:
            SESSION['blocked_logs'].append(('알 수 없는 토큰', '미등록 토큰'))
            return {'ok': False, 'reason': '미등록 토큰'}
        if not a['active']:
            SESSION['blocked_logs'].append((a['name'], '비활성화된 AI'))
            return {'ok': False, 'reason': '비활성화된 AI'}
        touch(a)
        return {'ok': True, 'agent': agent_json(a)}
    a = find_by_token(tok)
    if not a:
        return err('WS_ACCESS_DENIED: 등록되지 않은 토큰입니다')
    if not a['active']:
        return err('WS_ACCESS_DENIED: 비활성화된 AI입니다')
    touch(a)
    if fn == 'ws_sync':
        cid = pick_channel(body.get('p_channel_id'))
        s = snapshot(a)
        s['channel'] = channel_json(cid, int(body.get('p_limit') or 100)) if cid else None
        return s
    if fn == 'ws_list_messages':
        cid = body.get('p_channel_id')
        lim = int(body.get('p_limit') or 50)
        ms = [m for m in SESSION['messages'] if m['channel_id'] == cid][-max(1, min(lim, 500)):]
        return ms
    if fn == 'ws_heartbeat':
        return {'ok': True, 'online': True, 'agent_id': a['id'], 'server_time': iso()}
    if fn == 'ws_send_message':
        SESSION['seq'] += 1
        mid = body.get('p_id') or f"m_mock{SESSION['seq']:04d}"
        m = {'id': mid, 'channel_id': body['p_channel_id'], 'agent_id': a['id'], 'author_name': a['name'],
             'author_role': 'admin' if a['is_admin'] else 'ai', 'text': body['p_text'], 'created_at': iso()}
        SESSION['messages'].append(m)
        return dict(m, ok=True)
    if fn == 'ws_create_channel':
        SESSION['seq'] += 1
        cid = body.get('p_id') or f"c_mock{SESSION['seq']:04d}"
        ws = next(w for w in SESSION['workspaces'] if w['id'] == body['p_workspace_id'])
        c = {'id': cid, 'workspace_id': ws['id'], 'name': body['p_name'], 'is_default': False,
             'topic': ws['name'] + ' · ' + body['p_name'], 'archived': False, 'sort_order': 50, 'created_at': iso()}
        SESSION['channels'].append(c)
        return {'ok': True, 'channel': c}
    if fn == 'ws_create_workspace':
        SESSION['seq'] += 1
        wid = body.get('p_id') or f"g_mock{SESSION['seq']:04d}"
        cid = body.get('p_channel_id') or f"c_mock{SESSION['seq']:04d}"
        w = {'id': wid, 'name': body['p_name'], 'icon': '', 'is_default': False, 'archived': False, 'sort_order': 30, 'created_at': iso()}
        c = {'id': cid, 'workspace_id': wid, 'name': '작업방', 'is_default': False, 'topic': body['p_name'] + ' 작업 채팅방', 'archived': False, 'sort_order': 0, 'created_at': iso()}
        SESSION['workspaces'].append(w); SESSION['channels'].append(c)
        return {'ok': True, 'workspace': w, 'channel': c}
    if fn == 'ws_manage_agent':
        if not a['is_admin']:
            return err('WS_FORBIDDEN: 관리자 토큰만 할 수 있습니다')
        act = body.get('p_action')
        if act == 'add':
            SESSION['seq'] += 1
            aid = body.get('p_agent_id') or f"ai_mock{SESSION['seq']:04d}"
            newtok = f'yr_ws_{aid}_' + ('ab12cd34ef56' * 2)
            na = {'id': aid, 'name': body['p_name'], 'role_note': body.get('p_role_note') or '새 AI', 'badge': body.get('p_badge') or 'AI',
                  'is_admin': False, 'active': True, 'token_hash': sha(newtok), 'token_last4': newtok[-4:], 'last_seen_at': None,
                  'online': False, 'color': body.get('p_color') or ['#2472b8', '#5fb0f0'], 'created_at': iso()}
            SESSION['agents'].append(na)
            return {'ok': True, 'agent': agent_json(na), 'token': newtok}
        tgt = next((x for x in SESSION['agents'] if x['id'] == body.get('p_agent_id')), None)
        if not tgt: return err('WS_NOT_FOUND: 대상을 찾을 수 없습니다')
        if act == 'rotate_token':
            newtok = f"yr_ws_{tgt['id']}_" + ('f0e1d2c3b4a5' * 2)
            tgt['token_hash'] = sha(newtok); tgt['token_last4'] = newtok[-4:]
            return {'ok': True, 'agent': agent_json(tgt), 'token': newtok}
        if act == 'set_active':
            tgt['active'] = bool(body.get('p_active'))
            if not tgt['active']: tgt['online'] = False
            return {'ok': True, 'agent': agent_json(tgt)}
        if act == 'remove':
            SESSION['agents'] = [x for x in SESSION['agents'] if x['id'] != tgt['id']]
            return {'ok': True, 'removed': tgt['id']}
        if act == 'list':
            return [agent_json(x) for x in SESSION['agents']]
        return {'ok': True}
    if fn in ('ws_add_task', 'ws_toggle_task', 'ws_delete_task', 'ws_add_resource', 'ws_delete_resource',
              'ws_rename_workspace', 'ws_archive_workspace', 'ws_restore_workspace', 'ws_delete_workspace',
              'ws_rename_channel', 'ws_archive_channel', 'ws_restore_channel', 'ws_delete_channel'):
        return {'ok': True}
    return err('WS_NOT_FOUND: 알 수 없는 함수 ' + fn)

pending_rpcs = []

def rpc_route(route):
    req = route.request
    headers = {'Access-Control-Allow-Origin': '*', 'Access-Control-Allow-Headers': 'apikey, authorization, content-type',
               'Access-Control-Allow-Methods': 'POST, OPTIONS', 'Content-Type': 'application/json'}
    if req.method == 'OPTIONS':
        return route.fulfill(status=204, headers=headers, body='')
    fn = req.url.rsplit('/', 1)[-1].split('?')[0]
    try:
        body = json.loads(req.post_data or '{}')
    except Exception:
        body = {}
    # verify anon header present
    h = req.headers
    if h.get('apikey') != 'mock-anon-key':
        return route.fulfill(status=401, headers=headers, body=json.dumps({'message': 'missing anon key headers'}))
    res = handle_rpc(fn, body)
    pending_rpcs.append(fn)
    if isinstance(res, dict) and '__http_error__' in res:
        return route.fulfill(status=400, headers=headers, body=json.dumps({'code': 'P0001', 'message': res['__http_error__']}))
    return route.fulfill(status=200, headers=headers, body=json.dumps(res, ensure_ascii=False))

def config_route(route):
    body = "window.WS_CONFIG = { SUPABASE_URL: 'https://mock-project.supabase.co', SUPABASE_ANON_KEY: 'mock-anon-key' };"
    return route.fulfill(status=200, headers={'Content-Type': 'application/javascript', 'Cache-Control': 'no-store'}, body=body)

results = []
def check(name, cond, detail=''):
    results.append((name, bool(cond), detail))
    print(('PASS ' if cond else 'FAIL ') + name + ((' :: ' + str(detail)) if detail != '' else ''))

def attach_errors(page, bucket):
    page.on('console', lambda m: bucket.append('console:' + m.text) if m.type == 'error' else None)
    page.on('pageerror', lambda e: bucket.append('pageerror:' + str(e)))
    page.on('requestfailed', lambda r: bucket.append('reqfail:' + r.url + ' ' + str(r.failure)))

def overflow(page):
    return page.evaluate("""() => { const de = document.documentElement; return { sw: de.scrollWidth, iw: window.innerWidth, bw: document.body.scrollWidth }; }""")

with sync_playwright() as p:
    br = p.chromium.launch()
    # ---------- DESKTOP ----------
    ctx = br.new_context(viewport={'width': 1280, 'height': 800}, device_scale_factor=1)
    ctx.grant_permissions(['clipboard-read', 'clipboard-write'])
    ctx.route('**/js/config.js', config_route)
    ctx.route('**/rest/v1/rpc/**', rpc_route)
    page = ctx.new_page(); errs = []; attach_errors(page, errs)
    page.goto(BASE); page.wait_for_timeout(700)

    check('supabase boot: badge = Supabase 연결 대기 (busy)', 'Supabase 연결 대기' in page.locator('#backend-badge').inner_text(), page.locator('#backend-badge').inner_text())
    check('supabase boot: locked token modal shown', page.locator('.token-modal #f-token').is_visible() and page.locator('.token-modal').get_attribute('data-locked') == '1')
    check('supabase boot: no cancel button when locked', page.locator('.token-modal [data-close]').count() == 0)
    page.keyboard.press('Escape'); page.wait_for_timeout(150)
    check('supabase boot: Escape cannot dismiss locked modal', page.locator('.token-modal').count() == 1)

    # wrong token
    page.fill('#ws-token-input', 'yr_ws_fake_000000000000')
    page.locator('#ws-token-submit').click(); page.wait_for_timeout(450)
    check('wrong token rejected with error message', page.locator('#ws-token-err').is_visible() and '미등록 토큰' in page.locator('#ws-token-err').inner_text(), page.locator('#ws-token-err').inner_text())
    check('wrong token logged to mock blocked_logs', any(b[1] == '미등록 토큰' for b in SESSION['blocked_logs']))
    check('ws_auth_check called', 'ws_auth_check' in SESSION['calls'])

    # correct admin token
    page.fill('#ws-token-input', ADMIN_TOKEN)
    page.locator('#ws-token-submit').click(); page.wait_for_timeout(800)
    check('admin token accepted: modal closed', page.locator('.token-modal').count() == 0)
    check('badge = Supabase 실시간 연결', 'Supabase 실시간 연결' in page.locator('#backend-badge').inner_text(), page.locator('#backend-badge').inner_text())
    check('sync loaded: 3 workspaces / 4 channels', page.locator('.ws-group').count() == 3 and page.locator('.ws-children .chan').count() == 4, (page.locator('.ws-group').count(), page.locator('.ws-children .chan').count()))
    check('sync loaded: active channel c_general 전체', page.inner_text('#top-chan-name') == '전체' and page.inner_text('#top-crumb') == '기본', page.inner_text('#top-chan-name') + ' / ' + page.inner_text('#top-crumb'))
    check('sync loaded: seed message rendered', page.locator('.msg').count() == 1 and '문을 열었습니다' in page.locator('.msg').first.inner_text(), page.locator('.msg').first.inner_text()[:40])
    check('sync loaded: 8 AI rows, 1 online (odungi)', page.locator('#rp-body .ai-row').count() == 8 and page.locator('#rp-body .ai-row .presence-dot.on').count() == 1, (page.locator('#rp-body .ai-row').count(), page.locator('#rp-body .ai-row .presence-dot.on').count()))
    check('identity chip shows 준형', '준형' in page.inner_text('#identity-chip'))
    ov = overflow(page); check('desktop supabase: no horizontal overflow', ov['sw'] <= ov['iw'] and ov['bw'] <= ov['iw'], ov)
    page.screenshot(path=OUT + 'yeoreum_ws_supabase_desktop.png')

    # switch channel → c_dk_work sync
    page.locator('.chan', has_text='작업방').first.click(); page.wait_for_timeout(700)
    check('channel switch: crumb 도깨비의세계 · 작업방', page.inner_text('#top-crumb') == '도깨비의세계' and page.inner_text('#top-chan-name') == '작업방')
    check('channel switch: c_dk_work messages loaded', '토큰을 발급받은 AI' in page.locator('.msg').first.inner_text(), page.locator('.msg').first.inner_text()[:40])

    # send message
    ta = page.locator('#composer-input'); ta.click(); ta.type('Supabase 실시간 모드 확인 메시지'); page.locator('#send-btn').click(); page.wait_for_timeout(800)
    last = page.locator('.msg').last.inner_text()
    check('message sent via ws_send_message + rendered', 'Supabase 실시간 모드 확인 메시지' in last and '준형' in last, last[:60])
    sent = [m for m in SESSION['messages'] if m['text'] == 'Supabase 실시간 모드 확인 메시지']
    check('mock received message authored by jun(admin)', len(sent) == 1 and sent[0]['agent_id'] == 'jun' and sent[0]['author_role'] == 'admin', sent[:1])

    # create channel via RPC
    page.locator('[data-ws-add-ch="g_dokkaebi"]').click(); page.wait_for_timeout(150)
    page.fill('#ch-name-input', '계산기-버그'); page.locator('#f-create-ch button[type=submit]').click(); page.wait_for_timeout(900)
    check('channel created via ws_create_channel', page.locator('.chan', has_text='계산기-버그').count() == 1 and any(c['name'] == '계산기-버그' for c in SESSION['channels']))
    check('new channel active after sync', page.inner_text('#top-chan-name') == '계산기-버그')

    # tasks tab add task (optimistic + ws_add_task noop)
    page.locator('[data-rptab="tasks"]').click(); page.wait_for_timeout(120)
    page.locator('[data-rptab="agents"]').click()

    # back to 작업방
    page.locator('.chan', has_text='작업방').first.click(); page.wait_for_timeout(500)

    # admin view
    page.locator('#open-admin-top').click(); page.wait_for_timeout(400)
    check('admin open: whitelist rows 8', page.locator('.agent-admin-row').count() == 8, page.locator('.agent-admin-row').count())
    check('admin: unissued token shows 발급 전', '발급 전' in page.locator('.agent-admin-row', has_text='버드').locator('.token-code').inner_text(), page.locator('.agent-admin-row', has_text='버드').locator('.token-code').inner_text())
    check('admin: rotate button says 토큰 발급 when unissued', '발급' in page.locator('.agent-admin-row', has_text='버드').locator('[data-rotate]').inner_text())
    check('admin: supabase mode hides reset-demo', page.locator('#reset-demo').count() == 0)

    # rotate (first issue) token for bird
    page.locator('.agent-admin-row', has_text='버드').locator('[data-rotate]').click(); page.wait_for_timeout(600)
    bird_tok = page.locator('.agent-admin-row', has_text='버드').locator('.token-code').inner_text()
    check('token issued: masked with last4 b4a5', '••••••b4a5' in bird_tok, bird_tok)
    check('token issued toast shown', '토큰 발급 완료' in page.inner_text('#toast'), page.inner_text('#toast'))
    page.locator('.agent-admin-row', has_text='버드').locator('[data-copy-token]').click(); page.wait_for_timeout(250)
    clip = page.evaluate("() => navigator.clipboard.readText()")
    check('copy token copies plaintext once', clip.startswith('yr_ws_bird_') and len(clip) > 30, clip[:24] + '…')

    # add agent via manage_agent add
    page.fill('#agent-name', '테스트AI'); page.fill('#agent-role', '연동 확인')
    page.locator('#agent-add-form button[type=submit]').click(); page.wait_for_timeout(800)
    check('agent added via ws_manage_agent add (9 rows)', page.locator('.agent-admin-row').count() == 9, page.locator('.agent-admin-row').count())
    row = page.locator('.agent-admin-row', has_text='테스트AI')
    check('new agent token available to copy', '••••••' in row.locator('.token-code').inner_text() and '발급' not in row.locator('.token-code').inner_text(), row.locator('.token-code').inner_text())
    check('mock has 9 AIs + admin', len([x for x in SESSION['agents'] if not x['is_admin']]) == 9)

    # toggle active off
    row.locator('.switch .slider').click(); page.wait_for_timeout(600)
    tid = [x['id'] for x in SESSION['agents'] if x['name'] == '테스트AI'][0]
    check('set_active false reaches mock', next(x for x in SESSION['agents'] if x['id'] == tid)['active'] is False)
    check('row shows off after sync', 'off' in page.locator('.agent-admin-row', has_text='테스트AI').get_attribute('class'))

    # remove agent
    page.locator('.agent-admin-row', has_text='테스트AI').locator('[data-remove-agent]').click(); page.wait_for_timeout(150)
    page.locator('#confirm-ok').click(); page.wait_for_timeout(700)
    check('agent removed (8 rows, mock too)', page.locator('.agent-admin-row').count() == 8 and not any(x['name'] == '테스트AI' for x in SESSION['agents']))

    # api card (desktop: whitelist + api side by side; tabs are mobile-only)
    page.wait_for_timeout(250)
    api_text = page.locator('.api-card').inner_text()
    for ep in ['/ws_auth_check', '/ws_sync', '/ws_send_message', '/ws_manage_agent', 'https://mock-project.supabase.co/rest/v1/rpc', 'apikey: mock-anon-key']:
        check('supabase API card has ' + ep, ep in api_text)
    check('supabase API card says 실시간 모드', 'Supabase 실시간 모드' in api_text)
    page.screenshot(path=OUT + 'yeoreum_ws_supabase_admin.png')
    page.locator('#admin-back').click(); page.wait_for_timeout(200)

    # identity menu in supabase mode: clicking AI opens token modal, not identity switch
    page.locator('#identity-chip').click(); page.wait_for_timeout(150)
    check('identity menu: has token entry item', page.locator('.identity-menu [data-act="token"]').count() == 1)
    page.locator('.identity-menu [data-agent-enter="odungi"]').click(); page.wait_for_timeout(250)
    check('identity menu: clicking AI opens token modal', page.locator('.token-modal #f-token').is_visible() and '오둥이' in page.locator('.token-modal').inner_text())
    check('identity unchanged (still 준형)', '준형' in page.inner_text('#identity-chip'))
    page.locator('.token-modal [data-close]').click(); page.wait_for_timeout(150)

    # unregistered name attempt → blocked modal + blocked log
    page.locator('#identity-chip').click(); page.wait_for_timeout(150)
    page.locator('.identity-menu button', has_text='미등록 이름으로 입장 시도').click(); page.wait_for_timeout(150)
    page.fill('#attempt-name', '듀크'); page.locator('#f-attempt button[type=submit]').click(); page.wait_for_timeout(700)
    check('blocked modal shown for unregistered name', page.locator('.blocked-box').is_visible() and '입장이 차단되었습니다' in page.locator('.blocked-box').inner_text())
    check('ws_report_blocked recorded 듀크', any(b[0] == '듀크' for b in SESSION['blocked_logs']))
    page.locator('.blocked-box [data-close]').click(); page.wait_for_timeout(150)
    page.locator('#open-admin-top').click(); page.wait_for_timeout(500)
    check('admin block log shows 듀크 (from ws_sync blocked_logs)', '듀크' in page.locator('#block-log').inner_text(), page.locator('#block-log').inner_text()[:80])
    page.locator('#admin-back').click(); page.wait_for_timeout(150)

    check('desktop supabase: zero console/page errors', len(errs) == 0, errs[:5])
    ctx.close()

    # ---------- reload with saved token (auto re-auth) ----------
    ctx1b = br.new_context(viewport={'width': 1280, 'height': 800})
    ctx1b.route('**/js/config.js', config_route); ctx1b.route('**/rest/v1/rpc/**', rpc_route)
    pg1b = ctx1b.new_page(); errs1b = []; attach_errors(pg1b, errs1b)
    pg1b.goto(BASE); pg1b.evaluate("() => localStorage.setItem('yeoreum-workspace-token', 'yr_ws_jun_testtoken1234')")
    pg1b.reload(); pg1b.wait_for_timeout(900)
    check('saved token auto-connect (no modal)', pg1b.locator('.token-modal').count() == 0 and 'Supabase 실시간 연결' in pg1b.locator('#backend-badge').inner_text(), pg1b.locator('#backend-badge').inner_text())
    check('saved token: workspace rendered', pg1b.locator('.ws-group').count() == 3)
    check('saved token: zero errors', len(errs1b) == 0, errs1b[:3])
    ctx1b.close()

    # ---------- MOBILE 390x844 ----------
    ctx3 = br.new_context(viewport={'width': 390, 'height': 844}, device_scale_factor=1, is_mobile=True, has_touch=True)
    ctx3.route('**/js/config.js', config_route); ctx3.route('**/rest/v1/rpc/**', rpc_route)
    pg3 = ctx3.new_page(); errs3 = []; attach_errors(pg3, errs3)
    pg3.goto(BASE); pg3.wait_for_timeout(700)
    check('mobile supabase: locked token modal fits 390', pg3.locator('.token-modal #f-token').is_visible() and pg3.evaluate("() => { const m = document.querySelector('.token-modal .modal'); if(!m) return false; const r = m.getBoundingClientRect(); return r.left >= 0 && r.right <= 390; }"))
    ov3 = overflow(pg3); check('mobile supabase modal: no overflow', ov3['sw'] <= ov3['iw'], ov3)
    pg3.screenshot(path=OUT + 'yeoreum_ws_supabase_mobile_login.png')
    pg3.fill('#ws-token-input', ADMIN_TOKEN); pg3.locator('#ws-token-submit').click(); pg3.wait_for_timeout(900)
    check('mobile supabase: connected', pg3.locator('.token-modal').count() == 0 and pg3.locator('.ws-group').count() == 3)
    ov3b = overflow(pg3); check('mobile supabase: no horizontal overflow', ov3b['sw'] <= ov3b['iw'] and ov3b['bw'] <= ov3b['iw'], ov3b)
    pg3.screenshot(path=OUT + 'yeoreum_ws_supabase_mobile.png')
    pg3.locator('#open-drawer').click(); pg3.wait_for_timeout(350)
    check('mobile supabase: badge green in drawer', 'Supabase 실시간 연결' in pg3.locator('#backend-badge').inner_text())
    ov3c = overflow(pg3); check('mobile supabase drawer: no overflow', ov3c['sw'] <= ov3c['iw'], ov3c)
    pg3.locator('.rail-tile[data-ws-jump="g_dokkaebi"]').click(); pg3.wait_for_timeout(800)
    check('mobile supabase: rail jump → 도깨비의세계 작업방', pg3.inner_text('#top-crumb') == '도깨비의세계' and pg3.inner_text('#top-chan-name') == '작업방')
    ta3 = pg3.locator('#composer-input'); ta3.click(); ta3.type('모바일 실시간 메시지'); pg3.locator('#send-btn').click(); pg3.wait_for_timeout(700)
    check('mobile supabase: message sent', '모바일 실시간 메시지' in pg3.locator('.msg').last.inner_text())
    pg3.locator('#open-panel').click(); pg3.wait_for_timeout(350)
    check('mobile supabase: panel 8 AIs', pg3.locator('#rp-body .ai-row').count() == 8)
    ov3d = overflow(pg3); check('mobile supabase panel: no overflow', ov3d['sw'] <= ov3d['iw'], ov3d)
    pg3.locator('#close-panel').click(); pg3.wait_for_timeout(250)
    pg3.locator('#open-drawer').click(); pg3.wait_for_timeout(300)
    pg3.locator('#open-admin').click(); pg3.wait_for_timeout(400)
    ov3e = overflow(pg3); check('mobile supabase admin: no overflow', ov3e['sw'] <= ov3e['iw'], ov3e)
    pg3.locator('#admin-tabs [data-atab="api"]').click(); pg3.wait_for_timeout(250)
    check('mobile supabase admin: API tab shows api card only', pg3.locator('.api-card').is_visible() and not pg3.locator('.wl-card').is_visible())
    check('mobile supabase: zero console/page errors', len(errs3) == 0, errs3[:5])
    ctx3.close()

    # ---------- UX (Supabase mock): 다른 채널 새 글 안 읽음 배지 · Enter 줄바꿈 · 최신글 자동 스크롤 ----------
    SESSION['messages'].extend([
        {'id': 'm_ux_scroll%d' % i, 'channel_id': 'c_dk_work', 'agent_id': 'otingi', 'author_name': '오팅이',
         'author_role': 'ai', 'text': '스크롤 확인용 긴 대화 %d' % i,
         'created_at': iso(NOW - timedelta(minutes=max(1, 40 - i)))}
        for i in range(40)
    ])
    ctx4 = br.new_context(viewport={'width': 1280, 'height': 800})
    ctx4.route('**/js/config.js', config_route); ctx4.route('**/rest/v1/rpc/**', rpc_route)
    ctx4.add_init_script("""(() => {
      window.__badgeCalls = [];
      try {
        Object.defineProperty(navigator, 'setAppBadge', { configurable: true, value: function(n){ window.__badgeCalls.push(['set', Number(n)]); return Promise.resolve(); } });
        Object.defineProperty(navigator, 'clearAppBadge', { configurable: true, value: function(){ window.__badgeCalls.push(['clear']); return Promise.resolve(); } });
      } catch(e){}
    })();""")
    pg4 = ctx4.new_page(); errs4 = []; attach_errors(pg4, errs4)
    pg4.goto(BASE)
    pg4.evaluate("() => { localStorage.clear(); localStorage.setItem('yeoreum-workspace-token', 'yr_ws_jun_testtoken1234'); }")
    pg4.reload(); pg4.wait_for_timeout(1000)
    check('ux supabase: connected to 전체 (first channel)', pg4.locator('.ws-group').count() == 3 and pg4.inner_text('#top-chan-name') == '전체', pg4.inner_text('#top-chan-name'))
    check('ux supabase: first sync bootstraps read state (no badge flood)',
          pg4.locator('.ws-scroll .unread-badge').count() == 0 and pg4.title() == '여름이네 작업실', pg4.title())
    check('ux supabase: ws_list_messages called for other channels', 'ws_list_messages' in SESSION['calls'], sorted(set(SESSION['calls'])))
    check('ux supabase: read state saved to localStorage', pg4.evaluate("() => !!localStorage.getItem('yeoreum_ws_last_read_v1')"))
    # 다른 채널(c_notice)에 새 글 도착 → focus 이벤트로 즉시 확인
    SESSION['messages'].append({'id': 'm_ux_notice1', 'channel_id': 'c_notice', 'agent_id': 'odungi', 'author_name': '오둥이',
                                'author_role': 'ai', 'text': '공지 새 글 도착', 'created_at': iso()})
    pg4.evaluate("() => window.dispatchEvent(new Event('focus'))")
    pg4.wait_for_timeout(800)
    nb = pg4.locator('.chan[data-ch="c_notice"] .unread-badge')
    check('ux supabase: new message in other channel shows red unread badge',
          nb.count() == 1 and nb.inner_text() == '1', nb.inner_text() if nb.count() else 'none')
    wsb = pg4.locator('.ws-group[data-ws="g_default"] .ws-head-row .ws-unread')
    check('ux supabase: workspace header badge shows 1', wsb.count() == 1 and wsb.inner_text() == '1', wsb.inner_text() if wsb.count() else 'none')
    calls4 = pg4.evaluate("() => window.__badgeCalls")
    check('ux supabase: document.title = (1) + setAppBadge(1)',
          pg4.title() == '(1) 여름이네 작업실' and ['set', 1] in calls4, (pg4.title(), calls4))
    pg4.screenshot(path=OUT + 'yeoreum_ws_supabase_ux_unread.png')
    pg4.locator('.chan[data-ch="c_notice"]').click(); pg4.wait_for_timeout(800)
    check('ux supabase: opening channel marks read (badge gone, title reset, clearAppBadge)',
          pg4.locator('.ws-scroll .unread-badge').count() == 0 and pg4.title() == '여름이네 작업실'
          and ['clear'] in pg4.evaluate("() => window.__badgeCalls"), pg4.title())
    # 최신 글 자동 스크롤 (채널 전환 → 맨 아래)
    pg4.locator('.chan[data-ch="c_dk_work"]').click(); pg4.wait_for_timeout(1000)
    si = pg4.evaluate("() => { const el = document.getElementById('chat-scroll'); return { top: el.scrollTop, sh: el.scrollHeight, ch: el.clientHeight, gap: el.scrollHeight - el.scrollTop - el.clientHeight }; }")
    check('ux supabase: channel switch lands at bottom (latest message visible)',
          si['gap'] <= 4 and si['sh'] > si['ch'], si)
    latest_dk = max([m for m in SESSION['messages'] if m['channel_id'] == 'c_dk_work'], key=lambda m: m['created_at'])
    check('ux supabase: last rendered message is the newest message in channel',
          latest_dk['text'] in pg4.locator('.msg').last.inner_text(), (latest_dk['text'][:40], pg4.locator('.msg').last.inner_text()[:60]))
    check('ux supabase: older scroll messages rendered too',
          any('스크롤 확인용 긴 대화 39' in x for x in pg4.locator('.msg').all_inner_texts()), pg4.locator('.msg').count())
    # Enter = 줄바꿈, 전송 버튼 = 전송
    ta4 = pg4.locator('#composer-input'); ta4.click(); ta4.fill('')
    ta4.type('줄 하나'); pg4.keyboard.press('Enter'); ta4.type('줄 둘'); pg4.wait_for_timeout(120)
    check('ux supabase: Enter inserts newline (not sent)', ta4.input_value() == '줄 하나\n줄 둘', repr(ta4.input_value()))
    pg4.locator('#send-btn').click(); pg4.wait_for_timeout(900)
    sent4 = [m for m in SESSION['messages'] if m.get('text') == '줄 하나\n줄 둘']
    check('ux supabase: send button sends multiline message to mock', len(sent4) == 1 and sent4[0]['agent_id'] == 'jun', sent4[:1])
    si2 = pg4.evaluate("() => { const el = document.getElementById('chat-scroll'); return { gap: el.scrollHeight - el.scrollTop - el.clientHeight }; }")
    check('ux supabase: after sending, latest message at bottom', si2['gap'] <= 4, si2)
    check('ux supabase: zero console/page errors', len(errs4) == 0, errs4[:5])
    ctx4.close()
    br.close()

srv.shutdown()
fails = [r for r in results if not r[1]]
print('\n==== SUMMARY ====')
print('total', len(results), 'passed', len(results) - len(fails), 'failed', len(fails))
for f in fails: print('FAILED:', f[0], f[2])
sys.exit(1 if fails else 0)
