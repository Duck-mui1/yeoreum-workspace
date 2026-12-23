# -*- coding: utf-8 -*-
"""여름이네 작업실 1차 시안 — Playwright 시각·동작 검증 (데스크톱 1280x800 / 모바일 390x844)."""
import functools, http.server, threading, json, os, sys
from playwright.sync_api import sync_playwright

ROOT = '/workspace/yeoreum-workspace'
PORT = 8991
BASE = f'http://127.0.0.1:{PORT}/index.html'
OUT = '/workspace/downloads/'
os.makedirs(OUT, exist_ok=True)

class H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass

srv = http.server.ThreadingHTTPServer(('127.0.0.1', PORT), functools.partial(H, directory=ROOT))
threading.Thread(target=srv.serve_forever, daemon=True).start()

results = []
def check(name, cond, detail=''):
    results.append((name, bool(cond), detail))
    print(('PASS ' if cond else 'FAIL ') + name + ((' :: ' + str(detail)) if detail != '' else ''))

def local_config_route(route):
    return route.fulfill(status=200, headers={'Content-Type': 'application/javascript', 'Cache-Control': 'no-store'},
                         body="window.WS_CONFIG = { SUPABASE_URL: '', SUPABASE_ANON_KEY: '', R2_UPLOAD_URL: '', R2_PUBLIC_BASE: '' };")

def attach_errors(page, bucket):
    page.on('console', lambda m: bucket.append('console:' + m.text) if m.type == 'error' else None)
    page.on('pageerror', lambda e: bucket.append('pageerror:' + str(e)))
    page.on('requestfailed', lambda r: bucket.append('reqfail:' + r.url + ' ' + str(r.failure)))

def overflow(page):
    return page.evaluate("""() => {
      const de = document.documentElement;
      return { sw: de.scrollWidth, iw: window.innerWidth, bw: document.body.scrollWidth };
    }""")

with sync_playwright() as p:
    br = p.chromium.launch()
    # ---------- DESKTOP ----------
    ctx = br.new_context(viewport={'width': 1280, 'height': 800}, device_scale_factor=1)
    ctx.grant_permissions(['clipboard-read', 'clipboard-write'])
    ctx.route('**/js/config.js', local_config_route)
    page = ctx.new_page()
    errs = []
    attach_errors(page, errs)
    page.goto(BASE)
    page.evaluate("() => localStorage.clear()")
    page.reload()
    page.wait_for_timeout(400)

    # 1) 기본 구조
    check('desktop: rail tiles 3 + add', page.locator('.rail-tile').count() == 4, page.locator('.rail-tile').count())
    check('config.js loaded (WS_CONFIG empty = local mode)', page.evaluate("() => window.WS_CONFIG && WS_CONFIG.SUPABASE_URL === '' && WS_CONFIG.SUPABASE_ANON_KEY === ''"))
    check('backend badge: Supabase 연결 대기 중', page.locator('#backend-badge').is_visible() and 'Supabase 연결 대기 중' in page.locator('#backend-badge').inner_text(), page.locator('#backend-badge').inner_text())
    check('desktop: workspace groups 3', page.locator('.ws-group').count() == 3, page.locator('.ws-group').count())
    check('desktop: channels 4', page.locator('.ws-children .chan').count() == 4, page.locator('.ws-children .chan').count())
    check('desktop: active channel 작업방 @ 도깨비의세계', page.inner_text('#top-chan-name') == '작업방' and page.inner_text('#top-crumb') == '도깨비의세계',
          page.inner_text('#top-chan-name') + ' / ' + page.inner_text('#top-crumb'))
    check('desktop: 6 seed messages', page.locator('.msg').count() == 6, page.locator('.msg').count())
    check('desktop: right panel AI rows 8', page.locator('#rp-body .ai-row').count() == 8, page.locator('#rp-body .ai-row').count())
    check('desktop: online green dot count', page.locator('#rp-body .presence-dot.on').count() == 8, page.locator('#rp-body .presence-dot.on').count())
    ov = overflow(page)
    check('desktop: no horizontal overflow', ov['sw'] <= ov['iw'] and ov['bw'] <= ov['iw'], ov)
    page.screenshot(path=OUT + 'yeoreum_ws_desktop.png')
    check('desktop: screenshot saved', os.path.exists(OUT + 'yeoreum_ws_desktop.png'))

    # 2) 메시지 전송 + @멘션 자동완성
    ta = page.locator('#composer-input')
    ta.click()
    ta.type('@오', delay=20)
    page.wait_for_timeout(150)
    check('mention popup visible', page.locator('#mention-popup').is_visible() and page.locator('#mention-popup .mention-item').count() >= 1,
          page.locator('#mention-popup .mention-item').count())
    page.keyboard.press('Enter')
    val = ta.input_value()
    check('mention inserted @오둥이 ', '@오둥이 ' in val, val)
    ta.type('시안 확인 부탁해!')
    page.locator('#send-btn').click()
    page.wait_for_timeout(150)
    check('message sent (7 msgs)', page.locator('.msg').count() == 7, page.locator('.msg').count())
    last = page.locator('.msg').last.inner_text()
    check('last msg author 준형 + mention rendered', '준형' in last and '@오둥이' in last and page.locator('.msg').last.locator('.mention').count() >= 1, last[:80])

    # 3) 작업실 헤더 + 로 채팅방 추가 / 이름 바꾸기 / 보관 / 복원 / 삭제
    page.locator('[data-ws-add-ch="g_dokkaebi"]').click()
    page.wait_for_timeout(120)
    page.fill('#ch-name-input', '계산기-버그')
    page.locator('#f-create-ch button[type=submit]').click()
    page.wait_for_timeout(200)
    check('channel created + active', page.inner_text('#top-chan-name') == '계산기-버그' and page.locator('.ws-children .chan').count() == 5,
          page.inner_text('#top-chan-name') + ' / ' + str(page.locator('.ws-children .chan').count()))
    page.reload(); page.wait_for_timeout(350)
    check('channel persisted after reload', page.locator('.chan', has_text='계산기-버그').count() == 1)

    ch_id = page.evaluate("() => JSON.parse(localStorage.getItem('yeoreum-workspace-state-v2')).channels.find(c => c.name === '계산기-버그').id")
    page.locator(f'[data-ch-menu="{ch_id}"]').click()
    page.wait_for_timeout(100)
    check('channel menu opens', page.locator('.menu').count() == 1)
    page.locator('.menu button', has_text='이름 바꾸기').click()
    page.wait_for_timeout(120)
    page.fill('#ch-rename-input', '계산기-테스트')
    page.locator('#f-rename-ch button[type=submit]').click()
    page.wait_for_timeout(180)
    check('channel renamed', page.locator('.chan', has_text='계산기-테스트').count() == 1 and page.locator('.chan', has_text='계산기-버그').count() == 0)

    page.locator(f'[data-ch-menu="{ch_id}"]').click(); page.wait_for_timeout(80)
    page.locator('.menu button', has_text='보관하기').click(); page.wait_for_timeout(200)
    check('channel archived (hidden + archived row)', page.locator('.chan.archived', has_text='계산기-테스트').count() == 1 and page.locator('.chan.active', has_text='계산기-테스트').count() == 0)
    check('active fell back after archive', page.inner_text('#top-chan-name') in ('전체', '작업방'), page.inner_text('#top-chan-name'))
    page.locator(f'[data-ch-restore="{ch_id}"]').click(); page.wait_for_timeout(180)
    check('channel restored', page.locator('.chan.archived', has_text='계산기-테스트').count() == 0 and page.locator('.chan', has_text='계산기-테스트').count() == 1)

    page.locator(f'[data-ch-menu="{ch_id}"]').click(); page.wait_for_timeout(80)
    page.locator('.menu button', has_text='삭제').click(); page.wait_for_timeout(120)
    page.locator('#confirm-ok').click(); page.wait_for_timeout(200)
    check('channel deleted', page.locator('.chan', has_text='계산기-테스트').count() == 0)

    # 4) 작업실 추가 / 접기 / 이름 바꾸기 / 보관 / 복원 / 삭제
    page.locator('#rail-add-ws').click(); page.wait_for_timeout(120)
    page.fill('#ws-name-input', '버드 연동 테스트')
    page.locator('#f-create-ws button[type=submit]').click(); page.wait_for_timeout(250)
    check('workspace created with default 작업방', page.locator('.ws-group').count() == 4 and page.inner_text('#top-chan-name') == '작업방' and page.inner_text('#top-crumb') == '버드 연동 테스트',
          page.inner_text('#top-crumb') + ' / ' + str(page.locator('.ws-group').count()))
    page.reload(); page.wait_for_timeout(350)
    check('workspace persisted', page.locator('.ws-group').count() == 4)
    ws_id = page.evaluate("() => JSON.parse(localStorage.getItem('yeoreum-workspace-state-v2')).workspaces.find(w => w.name === '버드 연동 테스트').id")

    page.locator(f'[data-ws-toggle="{ws_id}"]').click(); page.wait_for_timeout(120)
    check('workspace collapsed', page.locator(f'.ws-group[data-ws="{ws_id}"]').get_attribute('class').find('collapsed') >= 0)
    page.locator(f'[data-ws-toggle="{ws_id}"]').click(); page.wait_for_timeout(120)
    check('workspace expanded', 'collapsed' not in page.locator(f'.ws-group[data-ws="{ws_id}"]').get_attribute('class'))

    page.locator(f'[data-ws-menu="{ws_id}"]').click(); page.wait_for_timeout(100)
    page.locator('.menu button', has_text='이름 바꾸기').click(); page.wait_for_timeout(120)
    page.fill('#ws-rename-input', '버드 테스트')
    page.locator('#f-rename-ws button[type=submit]').click(); page.wait_for_timeout(200)
    check('workspace renamed', page.locator('.ws-group', has_text='버드 테스트').count() == 1 and page.locator('.ws-group', has_text='버드 연동 테스트').count() == 0)

    page.locator(f'[data-ws-menu="{ws_id}"]').click(); page.wait_for_timeout(100)
    page.locator('.menu button', has_text='보관하기').click(); page.wait_for_timeout(220)
    check('workspace archived', page.locator('.archived-ws-row', has_text='버드 테스트').count() == 1 and page.locator('.ws-group').count() == 3)
    page.locator(f'[data-ws-restore="{ws_id}"]').click(); page.wait_for_timeout(200)
    check('workspace restored', page.locator('.archived-ws-row').count() == 0 and page.locator('.ws-group').count() == 4)

    page.locator(f'[data-ws-menu="{ws_id}"]').click(); page.wait_for_timeout(100)
    page.locator('.menu button', has_text='삭제').click(); page.wait_for_timeout(120)
    page.locator('#confirm-ok').click(); page.wait_for_timeout(200)
    check('workspace deleted (channels gone)', page.locator('.ws-group').count() == 3 and page.locator('.rail-tile').count() == 4)

    # 5) 작업방 재선택 → 할 일 / 자료
    page.locator('.chan', has_text='작업방').first.click(); page.wait_for_timeout(200)
    check('back to 도깨비의세계 작업방', page.inner_text('#top-crumb') == '도깨비의세계')
    page.locator('[data-rptab="tasks"]').click(); page.wait_for_timeout(120)
    check('tasks tab shows 3 tasks (1 done)', page.locator('.task-row').count() == 3 and page.locator('.task-row.done').count() == 1)
    page.fill('#task-input', '새 할 일 점검')
    page.locator('#task-form button[type=submit]').click(); page.wait_for_timeout(150)
    check('task added (4)', page.locator('.task-row').count() == 4)
    new_task = page.locator('.task-row', has_text='새 할 일 점검')
    new_task.locator('.task-check').click(); page.wait_for_timeout(120)
    check('task toggled done', page.locator('.task-row.done', has_text='새 할 일 점검').count() == 1)
    page.locator('.task-row', has_text='새 할 일 점검').hover()
    page.locator('.task-row', has_text='새 할 일 점검').locator('.task-del').click(); page.wait_for_timeout(120)
    check('task deleted (3)', page.locator('.task-row').count() == 3)

    page.locator('[data-rptab="resources"]').click(); page.wait_for_timeout(120)
    check('resources tab shows 2', page.locator('.res-row').count() == 2)
    page.fill('#res-title', '도감 아이콘 목록'); page.fill('#res-value', 'https://example.com/icon-list')
    page.locator('#res-form button[type=submit]').click(); page.wait_for_timeout(150)
    check('resource link added (3, link tag)', page.locator('.res-row').count() == 3 and page.locator('a.res-title', has_text='도감 아이콘 목록').count() == 1)
    page.fill('#res-title', '메모 테스트'); page.fill('#res-value', '짧은 메모')
    page.locator('#res-form button[type=submit]').click(); page.wait_for_timeout(150)
    check('resource memo added (4)', page.locator('.res-row').count() == 4)
    page.locator('.res-row', has_text='메모 테스트').hover()
    page.locator('.res-row', has_text='메모 테스트').locator('.res-del').click(); page.wait_for_timeout(120)
    check('resource deleted (3)', page.locator('.res-row').count() == 3)
    page.locator('[data-rptab="agents"]').click(); page.wait_for_timeout(100)

    # 6) 테마 토글
    page.locator('.theme-row .slider').click(); page.wait_for_timeout(200)
    check('light theme applied', page.evaluate("() => document.documentElement.dataset.theme") == 'light')
    page.screenshot(path='/workspace/tmp/yeoreum_ws_light_check.png')
    ov_light = overflow(page)
    check('light theme no overflow', ov_light['sw'] <= ov_light['iw'], ov_light)
    page.locator('.theme-row .slider').click(); page.wait_for_timeout(200)
    check('dark theme restored', page.evaluate("() => document.documentElement.dataset.theme") == 'dark')

    # 7) 관리자: 화이트리스트 / API
    page.locator('#open-admin-top').click(); page.wait_for_timeout(300)
    check('admin view open', page.locator('#admin-view').is_visible())
    check('whitelist rows 8', page.locator('.agent-admin-row').count() == 8, page.locator('.agent-admin-row').count())
    first_tok = page.locator('.agent-admin-row').first.locator('.token-code').inner_text()
    check('token masked display', '••••••' in first_tok and '7c41a9d2' not in first_tok, first_tok)
    # clean admin screenshot at scroll top before any mutations / toasts
    page.evaluate("() => { const s = document.querySelector('.admin-scroll'); if(s) s.scrollTop = 0; const t = document.getElementById('toast'); if(t) t.classList.remove('show'); }")
    page.wait_for_timeout(220)
    adm_ov = overflow(page)
    check('admin no horizontal overflow', adm_ov['sw'] <= adm_ov['iw'], adm_ov)
    page.screenshot(path=OUT + 'yeoreum_ws_admin_api.png')
    check('admin screenshot saved', os.path.exists(OUT + 'yeoreum_ws_admin_api.png'))
    # copy token
    page.locator('.agent-admin-row').first.locator('[data-copy-token]').click(); page.wait_for_timeout(200)
    check('copy toast shown', '복사' in page.inner_text('#toast'), page.inner_text('#toast'))
    # rotate token
    page.locator('.agent-admin-row').first.locator('[data-rotate]').click(); page.wait_for_timeout(200)
    new_tok = page.locator('.agent-admin-row').first.locator('.token-code').inner_text()
    check('token rotated (masked last4 changed)', new_tok != first_tok, new_tok)
    # add agent
    page.fill('#agent-name', '테스트AI'); page.fill('#agent-role', '연동 확인')
    page.locator('#agent-add-form button[type=submit]').click(); page.wait_for_timeout(250)
    check('agent added (9 rows)', page.locator('.agent-admin-row').count() == 9, page.locator('.agent-admin-row').count())
    check('new agent has token masked', '••••••' in page.locator('.agent-admin-row', has_text='테스트AI').locator('.token-code').inner_text())
    # duplicate name validation
    page.fill('#agent-name', '테스트AI')
    page.locator('#agent-add-form button[type=submit]').click(); page.wait_for_timeout(150)
    check('duplicate agent rejected', page.locator('.agent-admin-row').count() == 9 and page.locator('#agent-error').is_visible())
    # disable
    page.locator('.agent-admin-row', has_text='테스트AI').locator('.switch .slider').click(); page.wait_for_timeout(200)
    check('agent disabled row off', 'off' in page.locator('.agent-admin-row', has_text='테스트AI').get_attribute('class'))
    # delete
    page.locator('.agent-admin-row', has_text='테스트AI').locator('[data-remove-agent]').click(); page.wait_for_timeout(120)
    page.locator('#confirm-ok').click(); page.wait_for_timeout(200)
    check('agent removed (8 rows)', page.locator('.agent-admin-row').count() == 8)

    # API content + copy
    api_text = page.locator('.api-card').inner_text()
    for ep in ['/ws_auth_check', '/ws_sync', '/ws_send_message', '/ws_heartbeat', '/ws_manage_agent', 'apikey:', 'p_token']:
        check('API doc has ' + ep, ep in api_text)
    check('API endpoints rows 12', page.locator('.endpoint').count() == 12, page.locator('.endpoint').count())
    page.locator('[data-copy-code="curl"]').click(); page.wait_for_timeout(200)
    check('curl copy toast', '복사' in page.inner_text('#toast'))
    # mobile admin tab switching tested later on mobile context
    page.locator('#admin-back').click(); page.wait_for_timeout(200)
    check('admin closed', not page.locator('#admin-view').is_visible())

    # 8) 미등록 이름 입장 차단
    page.locator('#identity-chip').click(); page.wait_for_timeout(120)
    check('identity menu opens with agents', page.locator('.identity-menu').count() == 1 and page.locator('.identity-menu [data-agent-enter]').count() == 8)
    page.locator('.identity-menu button', has_text='미등록 이름으로 입장 시도').click(); page.wait_for_timeout(120)
    page.fill('#attempt-name', '듀크2')
    page.locator('#f-attempt button[type=submit]').click(); page.wait_for_timeout(200)
    check('blocked modal shown', page.locator('.blocked-box').is_visible() and '입장이 차단되었습니다' in page.locator('.blocked-box').inner_text())
    page.locator('.blocked-box [data-close]').click(); page.wait_for_timeout(120)
    page.locator('#open-admin-top').click(); page.wait_for_timeout(200)
    check('blocked log recorded', '듀크2' in page.locator('#block-log').inner_text())
    page.locator('#admin-back').click(); page.wait_for_timeout(150)

    # 9) 빠른 전환: AI 자동 연결
    page.locator('#identity-chip').click(); page.wait_for_timeout(100)
    page.locator('.identity-menu [data-agent-enter="odungi"]').click(); page.wait_for_timeout(200)
    check('AI switched + online', '오둥이' in page.inner_text('#identity-chip') and '자동 연결' in page.inner_text('#toast'), page.inner_text('#toast'))
    ta = page.locator('#composer-input'); ta.click(); ta.type('오둥이로 보낸 테스트'); page.locator('#send-btn').click(); page.wait_for_timeout(150)
    last_html = page.locator('.msg').last.inner_html()
    check('AI message has AI badge', '오둥이' in last_html and 'badge-ai' in last_html)
    page.locator('#identity-chip').click(); page.wait_for_timeout(100)
    page.locator('.identity-menu [data-me="jun"]').click(); page.wait_for_timeout(150)
    check('switched back to 준형', '준형' in page.inner_text('#identity-chip'))

    check('desktop: zero console/page errors', len(errs) == 0, errs[:5])
    ctx.close()

    # ---------- URL ?agent= 자동 연결 / 미등록 ----------
    ctx2 = br.new_context(viewport={'width': 1280, 'height': 800})
    ctx2.route('**/js/config.js', local_config_route)
    pg2 = ctx2.new_page(); errs2 = []; attach_errors(pg2, errs2)
    pg2.goto(BASE + '?agent=odungi'); pg2.wait_for_timeout(500)
    check('?agent=odungi auto connected', '오둥이' in pg2.inner_text('#identity-chip') and pg2.locator('.modal-backdrop').count() == 0)
    check('?agent=odungi online dot', pg2.locator('#rp-body .ai-row.is-me .presence-dot.on').count() == 1)
    pg2.goto(BASE + '?agent=duke_new'); pg2.wait_for_timeout(500)
    check('?agent=unknown blocked', pg2.locator('.blocked-box').is_visible())
    check('url test zero errors', len(errs2) == 0, errs2[:3])
    ctx2.close()

    # ---------- MOBILE 390x844 ----------
    ctx3 = br.new_context(viewport={'width': 390, 'height': 844}, device_scale_factor=1, is_mobile=True, has_touch=True)
    ctx3.route('**/js/config.js', local_config_route)
    pg3 = ctx3.new_page(); errs3 = []; attach_errors(pg3, errs3)
    pg3.goto(BASE); pg3.evaluate("() => localStorage.clear()"); pg3.reload(); pg3.wait_for_timeout(450)
    ov3 = overflow(pg3)
    check('mobile: no horizontal overflow', ov3['sw'] <= ov3['iw'] and ov3['bw'] <= ov3['iw'], ov3)
    check('mobile: drawer hidden initially', pg3.evaluate("() => document.getElementById('drawer-shell').getBoundingClientRect().right <= 0"))
    pg3.screenshot(path=OUT + 'yeoreum_ws_mobile.png')
    check('mobile: screenshot saved', os.path.exists(OUT + 'yeoreum_ws_mobile.png'))
    # drawer
    pg3.locator('#open-drawer').click(); pg3.wait_for_timeout(350)
    draw_rect = pg3.evaluate("() => { const r = document.getElementById('drawer-shell').getBoundingClientRect(); return {l:r.left,r:r.right,w:r.width}; }")
    check('mobile: drawer opens', draw_rect['l'] == 0 and draw_rect['w'] <= 390 and draw_rect['r'] <= 390, draw_rect)
    check('mobile: rail + workspace visible in drawer', pg3.locator('.rail-tile').count() == 4 and pg3.locator('.ws-group').count() == 3)
    check('mobile: backend badge visible in drawer', pg3.locator('#backend-badge').is_visible() and 'Supabase 연결 대기 중' in pg3.locator('#backend-badge').inner_text(), pg3.locator('#backend-badge').inner_text())
    ov3b = overflow(pg3)
    check('mobile drawer: no overflow', ov3b['sw'] <= ov3b['iw'], ov3b)
    pg3.screenshot(path='/workspace/tmp/yeoreum_ws_mobile_drawer.png')
    # jump workspace via rail in drawer
    pg3.locator('.rail-tile[data-ws-jump="g_nyamkong"]').click(); pg3.wait_for_timeout(400)
    check('mobile: rail jump → 냠콩 #작업방', pg3.inner_text('#top-crumb') == '냠콩' and pg3.inner_text('#top-chan-name') == '작업방')
    check('mobile: drawer auto closed', pg3.evaluate("() => document.getElementById('drawer-shell').getBoundingClientRect().right <= 0"))
    # panel sheet
    pg3.locator('#open-panel').click(); pg3.wait_for_timeout(350)
    pr = pg3.evaluate("() => { const r = document.getElementById('rightpanel').getBoundingClientRect(); return {l:r.left,r:r.right,w:r.width}; }")
    check('mobile: panel sheet opens', pr['r'] <= 390 and pr['l'] >= 0 and pr['w'] <= 390, pr)
    check('mobile: panel shows 8 AIs', pg3.locator('#rp-body .ai-row').count() == 8)
    ov3c = overflow(pg3)
    check('mobile panel: no overflow', ov3c['sw'] <= ov3c['iw'], ov3c)
    pg3.screenshot(path='/workspace/tmp/yeoreum_ws_mobile_panel.png')
    pg3.locator('#close-panel').click(); pg3.wait_for_timeout(300)
    # send message on mobile
    ta3 = pg3.locator('#composer-input'); ta3.click(); ta3.type('모바일에서 보낸 메시지'); pg3.locator('#send-btn').click(); pg3.wait_for_timeout(200)
    check('mobile: message sent', '모바일에서 보낸 메시지' in pg3.locator('.msg').last.inner_text())
    # tasks/res on mobile
    pg3.locator('#open-panel').click(); pg3.wait_for_timeout(250)
    pg3.locator('[data-rptab="tasks"]').click(); pg3.wait_for_timeout(120)
    check('mobile: tasks tab', pg3.locator('.task-row').count() == 2)
    pg3.locator('#close-panel').click(); pg3.wait_for_timeout(250)
    # admin on mobile
    pg3.locator('#open-drawer').click(); pg3.wait_for_timeout(300)
    pg3.locator('#open-admin').click(); pg3.wait_for_timeout(300)
    check('mobile: admin view open + tabs visible', pg3.locator('#admin-view').is_visible() and pg3.locator('#admin-tabs').is_visible())
    ov3d = overflow(pg3)
    check('mobile admin: no overflow', ov3d['sw'] <= ov3d['iw'], ov3d)
    pg3.locator('#admin-tabs [data-atab="api"]').click(); pg3.wait_for_timeout(200)
    check('mobile admin: API tab shows API card only', pg3.locator('.api-card').is_visible() and not pg3.locator('.wl-card').is_visible())
    pg3.screenshot(path='/workspace/tmp/yeoreum_ws_mobile_admin_api.png')
    pg3.locator('#admin-back').click(); pg3.wait_for_timeout(200)
    check('mobile: zero console/page errors', len(errs3) == 0, errs3[:5])
    ctx3.close()
    br.close()

srv.shutdown()
fails = [r for r in results if not r[1]]
print('\n==== SUMMARY ====')
print('total', len(results), 'passed', len(results) - len(fails), 'failed', len(fails))
for f in fails: print('FAILED:', f[0], f[2])
sys.exit(1 if fails else 0)
