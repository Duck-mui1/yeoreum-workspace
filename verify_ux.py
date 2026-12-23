# -*- coding: utf-8 -*-
"""여름이네 작업실 — UX 개선 검증 (로컬 모드)
1) 모든 메시지 작성 시간 항상 표시(연속/그룹 메시지 포함, 390px 포함)
2) 안 읽은 새 글 빨간 숫자 배지 (채널/작업실 헤더/레일/모바일 햄버거 + 탭 제목 + setAppBadge mock)
3) Enter = 줄바꿈 (전송은 버튼 / Ctrl+Enter), 입력창 높이 자동 조절
4) 채널 진입/전환·늦은 이미지 로드 후 최신 글(맨 아래) 자동 스크롤
"""
import functools, http.server, threading, json, os, sys, time, zlib, struct
from playwright.sync_api import sync_playwright

ROOT = '/workspace/yeoreum-workspace'
PORT = 8993
BASE = f'http://127.0.0.1:{PORT}/index.html'
OUT = '/workspace/downloads/'
os.makedirs(OUT, exist_ok=True)


def make_png(w, h, rgb=(90, 120, 200)):
    raw = b''.join(b'\x00' + bytes(rgb) * w for _ in range(h))
    def chunk(t, d):
        c = struct.pack('>I', len(d)) + t + d
        return c + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0)) +
            chunk(b'IDAT', zlib.compress(raw, 9)) + chunk(b'IEND', b''))


SLOW_PNG = make_png(360, 520)


class H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass
    def do_GET(self):
        if self.path.startswith('/slow.png'):
            time.sleep(0.9)
            self.send_response(200)
            self.send_header('Content-Type', 'image/png')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(SLOW_PNG)))
            self.end_headers()
            self.wfile.write(SLOW_PNG)
            return
        return super().do_GET()


srv = http.server.ThreadingHTTPServer(('127.0.0.1', PORT), functools.partial(H, directory=ROOT))
threading.Thread(target=srv.serve_forever, daemon=True).start()

results = []


def check(name, cond, detail=''):
    results.append((name, bool(cond), detail))
    print(('PASS ' if cond else 'FAIL ') + name + ((' :: ' + str(detail)) if detail != '' else ''))


def local_config_route(route):
    return route.fulfill(status=200, headers={'Content-Type': 'application/javascript', 'Cache-Control': 'no-store'},
                         body="window.WS_CONFIG = { SUPABASE_URL: '', SUPABASE_ANON_KEY: '', R2_UPLOAD_URL: '', R2_PUBLIC_BASE: '' };")


BADGE_MOCK = """
(() => {
  window.__badgeCalls = [];
  window.__androidCounts = [];
  try {
    window.AndroidBadge = { setCount: function(n){ window.__androidCounts.push(Number(n)); } };
  } catch(e){}
  try {
    Object.defineProperty(navigator, 'setAppBadge', { configurable: true, value: function(n){ window.__badgeCalls.push(['set', Number(n)]); return Promise.resolve(); } });
    Object.defineProperty(navigator, 'clearAppBadge', { configurable: true, value: function(){ window.__badgeCalls.push(['clear']); return Promise.resolve(); } });
  } catch(e){}
})();
"""


def attach_errors(page, bucket):
    page.on('console', lambda m: bucket.append('console:' + m.text) if m.type == 'error' else None)
    page.on('pageerror', lambda e: bucket.append('pageerror:' + str(e)))
    page.on('requestfailed', lambda r: bucket.append('reqfail:' + r.url + ' ' + str(r.failure)))


def overflow(page):
    return page.evaluate("""() => {
      const de = document.documentElement;
      return { sw: de.scrollWidth, iw: window.innerWidth, bw: document.body.scrollWidth };
    }""")


def scroll_info(page):
    return page.evaluate("""() => {
      const el = document.getElementById('chat-scroll');
      return { top: el.scrollTop, sh: el.scrollHeight, ch: el.clientHeight, gap: el.scrollHeight - el.scrollTop - el.clientHeight };
    }""")


def at_bottom(page, tol=4):
    si = scroll_info(page)
    return si['gap'] <= tol, si


def time_coverage(page):
    return page.evaluate("""() => Array.from(document.querySelectorAll('.msg')).map(m => {
      const t = m.querySelector('.msg-time, .gutter-time');
      if(!t) return { ok:false, why:'none' };
      const cs = getComputedStyle(t); const r = t.getBoundingClientRect();
      const txt = (t.textContent || '').trim();
      const main = m.querySelector('.msg-main'); const mr = main ? main.getBoundingClientRect() : null;
      const isGutter = t.classList.contains('gutter-time');
      /* gutter-time 은 왼쪽 여백 안에(메시지 본문과 안 겹치게), msg-time 은 본문 안에 있어야 함 */
      const overlap = mr ? (isGutter ? (r.right > mr.left + 0.5) : (r.left < mr.left - 0.5)) : false;
      return { ok: (cs.display !== 'none' && cs.visibility !== 'hidden' && parseFloat(cs.opacity) > 0.9 &&
                    r.width > 0 && r.height > 0 && txt.length > 0 && !overlap),
               txt, opacity: cs.opacity, fs: cs.fontSize, w: Math.round(r.width), h: Math.round(r.height),
               overlap, grouped: m.classList.contains('grouped') };
    })""")


def read_state(page):
    return page.evaluate("() => JSON.parse(localStorage.getItem('yeoreum-workspace-state-v2'))")


def write_state(page, s):
    page.evaluate("(s) => localStorage.setItem('yeoreum-workspace-state-v2', JSON.stringify(s))", s)


with sync_playwright() as p:
    br = p.chromium.launch()

    # ============================================================
    # DESKTOP 1280x800 — 시간 · Enter · 배지
    # ============================================================
    ctx = br.new_context(viewport={'width': 1280, 'height': 800}, device_scale_factor=1)
    ctx.route('**/js/config.js', local_config_route)
    ctx.add_init_script(BADGE_MOCK)
    page = ctx.new_page(); errs = []; attach_errors(page, errs)
    page.goto(BASE)
    page.evaluate("() => localStorage.clear()")
    page.reload(); page.wait_for_timeout(500)

    # 1) 첫 방문: 읽음 초기화 (과거 메시지가 배지로 폭주하지 않음)
    rs = page.evaluate("() => JSON.parse(localStorage.getItem('yeoreum_ws_last_read_v1') || 'null')")
    check('read state created on first sync (yeoreum_ws_last_read_v1)',
          isinstance(rs, dict) and isinstance(rs.get('channels'), dict) and rs.get('bootAt', 0) > 0, rs)
    check('bootstrap: all 4 channels initialized as read',
          isinstance(rs, dict) and all(k in rs['channels'] for k in ['c_general', 'c_notice', 'c_dk_work', 'c_nk_work']),
          list(rs['channels'].keys()) if isinstance(rs, dict) else None)
    check('bootstrap: no unread badges flood the sidebar', page.locator('.ws-scroll .unread-badge').count() == 0,
          page.locator('.ws-scroll .unread-badge').count())
    check('bootstrap: document.title = 여름이네 작업실', page.title() == '여름이네 작업실', page.title())
    calls = page.evaluate("() => window.__badgeCalls")
    check('app badge mock: clearAppBadge called when total = 0', ['clear'] in calls, calls)
    ac = page.evaluate("() => window.__androidCounts")
    check('AndroidBadge mock: setCount(0) called when total = 0', 0 in ac and ac[-1] == 0, ac)

    # 2) 시간 표시 (그룹 메시지 포함) — 같은 사람이 연속으로 두 통 보내 grouped 생성
    ta = page.locator('#composer-input')
    ta.click(); ta.type('시간 표시 확인 1'); page.locator('#send-btn').click(); page.wait_for_timeout(120)
    ta.type('시간 표시 확인 2'); page.locator('#send-btn').click(); page.wait_for_timeout(200)
    check('grouped message created (same author < 5min)', page.locator('.msg.grouped').count() >= 1,
          page.locator('.msg.grouped').count())
    tc = time_coverage(page)
    bad = [x for x in tc if not x['ok']]
    check('desktop: every message shows a visible time (grouped included)', len(tc) > 0 and all(x['ok'] for x in tc),
          bad[:3] if bad else len(tc))
    gts = page.locator('.msg.grouped .gutter-time')
    gtxt = gts.last.inner_text() if gts.count() else ''
    check('grouped gutter time visible (opacity 1) with 오전/오후 h:mm',
          gts.count() >= 1 and gts.last.is_visible() and ('오전' in gtxt or '오후' in gtxt) and ':' in gtxt, gtxt)
    fs = page.evaluate("() => parseFloat(getComputedStyle(document.querySelector('.msg-time')).fontSize)")
    check('msg-time font-size >= 11px', fs >= 11, fs)
    ov = overflow(page)
    check('desktop: no horizontal overflow with time columns', ov['sw'] <= ov['iw'] and ov['bw'] <= ov['iw'], ov)
    page.screenshot(path=OUT + 'yeoreum_ws_ux_desktop_time.png')
    check('desktop time screenshot saved', os.path.exists(OUT + 'yeoreum_ws_ux_desktop_time.png'))

    # 3) Enter = 줄바꿈
    before = page.locator('.msg').count()
    h0 = ta.evaluate("el => el.getBoundingClientRect().height")
    ta.click(); ta.fill('')
    ta.type('첫 줄'); page.keyboard.press('Enter'); ta.type('둘째 줄'); page.wait_for_timeout(100)
    val = ta.input_value()
    check('Enter inserts newline (not sent)', '\n' in val and val == '첫 줄\n둘째 줄', repr(val))
    check('Enter did not send message', page.locator('.msg').count() == before, page.locator('.msg').count())
    h1 = ta.evaluate("el => el.getBoundingClientRect().height")
    check('textarea auto-grows on newline', h1 > h0 + 10, (h0, h1))
    page.keyboard.press('Shift+Enter'); ta.type('셋째 줄'); page.wait_for_timeout(80)
    val2 = ta.input_value()
    check('Shift+Enter also inserts newline', val2.count('\n') == 2 and val2.endswith('셋째 줄'), repr(val2))
    hint = page.locator('.composer-hint').inner_text()
    check('hint updated: Enter 줄바꿈 · Ctrl+Enter/버튼 전송 (no "Enter 전송")',
          '줄바꿈' in hint and 'Enter 전송' not in hint and 'Ctrl+Enter' in hint, hint)
    check('send button title updated to Ctrl+Enter', 'Ctrl+Enter' in (page.locator('#send-btn').get_attribute('title') or ''),
          page.locator('#send-btn').get_attribute('title'))
    page.locator('#send-btn').click(); page.wait_for_timeout(200)
    last = page.locator('.msg').last.inner_text()
    check('send button sends multiline message (newlines preserved)',
          page.locator('.msg').count() == before + 1 and '첫 줄' in last and '둘째 줄' in last and '셋째 줄' in last, last[:80])
    h_after = ta.evaluate("el => el.getBoundingClientRect().height")
    check('composer cleared + height reset after send', ta.input_value() == '' and h_after <= h0 + 1, h_after)
    before = page.locator('.msg').count()
    ta.click(); ta.type('컨트롤 엔터 전송'); page.keyboard.press('Control+Enter'); page.wait_for_timeout(200)
    check('Ctrl+Enter sends message', page.locator('.msg').count() == before + 1 and '컨트롤 엔터 전송' in page.locator('.msg').last.inner_text(),
          page.locator('.msg').count())

    # 4) 안 읽은 배지 — 다른 채널에 새 글(내 글 제외)
    s = read_state(page)
    now = int(time.time() * 1000) + 5000
    s['messages']['c_nk_work'] += [
        {'id': 'm_ux1', 'author': 'stark', 'text': '냠콩 새 글 1', 'ts': now + 1},
        {'id': 'm_ux2', 'author': 'stark', 'text': '냠콩 새 글 2', 'ts': now + 2},
        {'id': 'm_ux3', 'author': 'muse', 'text': '냠콩 새 글 3', 'ts': now + 3},
        {'id': 'm_ux4', 'author': 'jun', 'text': '내가 보낸 글 (제외돼야 함)', 'ts': now + 4},
    ]
    s['messages']['c_general'].append({'id': 'm_ux5', 'author': 'odungi', 'text': '전체 새 글', 'ts': now + 5})
    write_state(page, s)
    page.reload(); page.wait_for_timeout(500)
    n_nk = page.locator('.chan[data-ch="c_nk_work"] .unread-badge')
    n_gen = page.locator('.chan[data-ch="c_general"] .unread-badge')
    check('channel badge c_nk_work = 3 (own message excluded)', n_nk.count() == 1 and n_nk.inner_text() == '3',
          n_nk.inner_text() if n_nk.count() else 'none')
    check('channel badge c_general = 1', n_gen.count() == 1 and n_gen.inner_text() == '1',
          n_gen.inner_text() if n_gen.count() else 'none')
    ws_nk = page.locator('.ws-group[data-ws="g_nyamkong"] .ws-head-row .ws-unread')
    ws_gen = page.locator('.ws-group[data-ws="g_default"] .ws-head-row .ws-unread')
    check('workspace header badge 냠콩 = 3', ws_nk.count() == 1 and ws_nk.inner_text() == '3', ws_nk.inner_text() if ws_nk.count() else 'none')
    check('workspace header badge 기본 = 1', ws_gen.count() == 1 and ws_gen.inner_text() == '1', ws_gen.inner_text() if ws_gen.count() else 'none')
    r_nk = page.locator('.rail-tile[data-ws-jump="g_nyamkong"] .unread-badge')
    r_gen = page.locator('.rail-tile[data-ws-jump="g_default"] .unread-badge')
    check('rail tile badge 냠콩 = 3', r_nk.count() == 1 and r_nk.inner_text() == '3', r_nk.inner_text() if r_nk.count() else 'none')
    check('rail tile badge 기본 = 1', r_gen.count() == 1 and r_gen.inner_text() == '1', r_gen.inner_text() if r_gen.count() else 'none')
    db = page.locator('#drawer-unread')
    check('mobile drawer button badge carries total 4 (even while closed)',
          db.count() == 1 and db.inner_text() == '4' and db.get_attribute('data-unread') == '4',
          (db.inner_text() if db.count() else 'none', db.get_attribute('data-unread') if db.count() else ''))
    check('document.title = (4) 여름이네 작업실', page.title() == '(4) 여름이네 작업실', page.title())
    calls = page.evaluate("() => window.__badgeCalls")
    check('navigator.setAppBadge(4) called', ['set', 4] in calls, calls)
    ac = page.evaluate("() => window.__androidCounts")
    check('AndroidBadge mock: setCount(4) called for positive total', 4 in ac and ac[-1] == 4, ac)

    # 접힌 작업실 헤더에도 합계 배지가 남는지
    page.locator('[data-ws-toggle="g_nyamkong"]').click(); page.wait_for_timeout(150)
    cls = page.locator('.ws-group[data-ws="g_nyamkong"]').get_attribute('class')
    ws_nk2 = page.locator('.ws-group[data-ws="g_nyamkong"] .ws-head-row .ws-unread')
    check('collapsed workspace header still shows badge 3', 'collapsed' in cls and ws_nk2.count() == 1 and ws_nk2.inner_text() == '3',
          (cls, ws_nk2.inner_text() if ws_nk2.count() else 'none'))
    page.screenshot(path=OUT + 'yeoreum_ws_ux_desktop_unread.png')
    check('desktop unread screenshot saved', os.path.exists(OUT + 'yeoreum_ws_ux_desktop_unread.png'))

    # 채널을 열면 그 채널은 읽음 처리
    page.locator('[data-ws-toggle="g_nyamkong"]').click(); page.wait_for_timeout(150)
    page.locator('.chan[data-ch="c_nk_work"]').click(); page.wait_for_timeout(400)
    check('opening channel marks it read (its badge gone)',
          page.locator('.chan[data-ch="c_nk_work"] .unread-badge').count() == 0)
    check('workspace g_nyamkong badge gone', page.locator('.ws-group[data-ws="g_nyamkong"] .ws-unread').count() == 0)
    check('title updated to (1) after reading 냠콩', page.title() == '(1) 여름이네 작업실', page.title())
    rs2 = page.evaluate("() => JSON.parse(localStorage.getItem('yeoreum_ws_last_read_v1'))")
    check('last-read timestamp saved for c_nk_work', rs2['channels'].get('c_nk_work', 0) >= now + 3, rs2['channels'].get('c_nk_work'))
    check('active channel is now 냠콩 작업방', page.inner_text('#top-crumb') == '냠콩' and page.inner_text('#top-chan-name') == '작업방',
          page.inner_text('#top-crumb') + ' / ' + page.inner_text('#top-chan-name'))

    page.locator('.chan[data-ch="c_general"]').click(); page.wait_for_timeout(300)
    check('all read: no badges + title default',
          page.locator('.ws-scroll .unread-badge').count() == 0 and page.title() == '여름이네 작업실', page.title())
    calls = page.evaluate("() => window.__badgeCalls")
    check('navigator.clearAppBadge() called when back to 0', ['clear'] in calls, calls)
    ac = page.evaluate("() => window.__androidCounts")
    check('AndroidBadge mock: setCount(0) called again when back to 0', ac.count(0) >= 1 and ac[-1] == 0, ac)

    # 99+ 상한
    s = read_state(page)
    now2 = int(time.time() * 1000) + 9000
    s['messages']['c_notice'] += [{'id': 'm_many%d' % i, 'author': 'odungi', 'text': '알림 %d' % i, 'ts': now2 + i} for i in range(120)]
    write_state(page, s)
    page.reload(); page.wait_for_timeout(500)
    b99 = page.locator('.chan[data-ch="c_notice"] .unread-badge')
    check('99+ cap: channel badge shows 99+ with data-unread=120',
          b99.count() == 1 and b99.inner_text() == '99+' and b99.get_attribute('data-unread') == '120',
          (b99.inner_text() if b99.count() else 'none', b99.get_attribute('data-unread') if b99.count() else ''))
    check('99+ cap: title shows (120)', page.title() == '(120) 여름이네 작업실', page.title())
    calls = page.evaluate("() => window.__badgeCalls")
    check('setAppBadge(120) called', ['set', 120] in calls, calls)
    ac = page.evaluate("() => window.__androidCounts")
    check('AndroidBadge mock: setCount(120) called (no 99+ cap)', 120 in ac and ac[-1] == 120, ac)
    page.locator('.chan[data-ch="c_notice"]').click(); page.wait_for_timeout(300)
    check('99+ cleared after opening channel',
          page.locator('.ws-scroll .unread-badge').count() == 0 and page.title() == '여름이네 작업실', page.title())

    check('desktop: zero console/page errors', len(errs) == 0, errs[:5])
    ctx.close()

    # ============================================================
    # DESKTOP — 자동 스크롤 (최신 글 / 늦은 이미지 로드)
    # ============================================================
    ctxS = br.new_context(viewport={'width': 1280, 'height': 800}, device_scale_factor=1)
    ctxS.route('**/js/config.js', local_config_route)
    ctxS.add_init_script(BADGE_MOCK)
    pg = ctxS.new_page(); errsS = []; attach_errors(pg, errsS)
    pg.goto(BASE); pg.evaluate("() => localStorage.clear()"); pg.reload(); pg.wait_for_timeout(400)
    s = read_state(pg)
    base_ts = int(time.time() * 1000) - 40 * 60000
    msgs = []
    for i in range(45):
        m = {'id': 'm_sc%d' % i, 'author': 'odungi' if i % 2 else 'jun', 'text': '자동 스크롤 확인 메시지 %d' % i,
             'ts': base_ts + i * 1000}
        if i == 44:
            m['attachments'] = [{'url': 'http://127.0.0.1:%d/slow.png?t=1' % PORT, 'type': 'image', 'name': '늦게 로드되는 사진.png'}]
        msgs.append(m)
    s['messages']['c_general'] = msgs
    s['messages']['c_dk_work'] = [{'id': 'm_sd%d' % i, 'author': 'otingi', 'text': '도깨비 작업방 메시지 %d' % i,
                                   'ts': base_ts + i * 1000} for i in range(40)]
    s['activeChannel'] = 'c_general'; s['activeWorkspace'] = 'g_default'
    write_state(pg, s)
    pg.reload(); pg.wait_for_timeout(300)
    ok, si = at_bottom(pg)
    check('autoscroll: reload first render lands at bottom', ok, si)
    pg.wait_for_timeout(1400)  # slow image (~0.9s) loads after render
    ok, si = at_bottom(pg)
    check('autoscroll: still at bottom after late image load', ok, si)
    ih = pg.evaluate("() => { const im = document.querySelector('.msg-img'); return im ? { complete: im.complete, h: Math.round(im.getBoundingClientRect().height) } : null; }")
    check('autoscroll: late image actually loaded and tall (height grew)', ih and ih['complete'] and ih['h'] >= 200, ih)
    pg.screenshot(path=OUT + 'yeoreum_ws_ux_scroll_late_image.png')
    check('autoscroll late-image screenshot saved', os.path.exists(OUT + 'yeoreum_ws_ux_scroll_late_image.png'))

    pg.locator('.chan[data-ch="c_dk_work"]').click(); pg.wait_for_timeout(400)
    ok, si = at_bottom(pg)
    check('autoscroll: channel switch lands at bottom (latest visible)', ok and si['sh'] > si['ch'], si)
    check('autoscroll: active channel switched to 도깨비의세계 작업방',
          pg.inner_text('#top-chan-name') == '작업방' and pg.inner_text('#top-crumb') == '도깨비의세계',
          pg.inner_text('#top-crumb') + ' / ' + pg.inner_text('#top-chan-name'))
    pg.screenshot(path=OUT + 'yeoreum_ws_ux_scroll_channel_switch.png')
    check('autoscroll channel-switch screenshot saved', os.path.exists(OUT + 'yeoreum_ws_ux_scroll_channel_switch.png'))

    # 사용자가 위로 올려 옛 글을 읽는 중에는 높이가 늘어도 강제로 내리지 않음
    pg.evaluate("() => { const el = document.getElementById('chat-scroll'); el.scrollTop = 0; el.dispatchEvent(new Event('scroll')); }")
    pg.wait_for_timeout(260)
    tb = pg.evaluate("() => document.getElementById('chat-scroll').scrollTop")
    pg.evaluate("() => { const d = document.createElement('div'); d.id = 'tall-test'; d.style.height = '700px'; document.getElementById('messages').appendChild(d); }")
    pg.wait_for_timeout(300)
    ta_top = pg.evaluate("() => document.getElementById('chat-scroll').scrollTop")
    check('autoscroll: reading old messages — height growth does not yank to bottom', tb <= 2 and ta_top <= 2, (tb, ta_top))
    # 다시 맨 아래로 내리면 이후 높이 변화에 다시 고정
    pg.evaluate("() => { const d = document.getElementById('tall-test'); if(d) d.remove(); const el = document.getElementById('chat-scroll'); el.scrollTop = el.scrollHeight; el.dispatchEvent(new Event('scroll')); }")
    pg.wait_for_timeout(300)
    pg.evaluate("() => { const d = document.createElement('div'); d.id = 'tall-test'; d.style.height = '700px'; document.getElementById('messages').appendChild(d); }")
    pg.wait_for_timeout(300)
    ok, si = at_bottom(pg)
    check('autoscroll: back at bottom — growth re-pins to bottom', ok and si['sh'] > si['ch'], si)
    pg.evaluate("() => { const d = document.getElementById('tall-test'); if(d) d.remove(); }")
    check('autoscroll local: zero console/page errors', len(errsS) == 0, errsS[:3])
    ctxS.close()

    # ============================================================
    # MOBILE 390x844 — 시간 · 배지(햄버거) · Enter 줄바꿈 · 자동 스크롤
    # ============================================================
    ctxM = br.new_context(viewport={'width': 390, 'height': 844}, device_scale_factor=1, is_mobile=True, has_touch=True)
    ctxM.route('**/js/config.js', local_config_route)
    ctxM.add_init_script(BADGE_MOCK)
    pg = ctxM.new_page(); errsM = []; attach_errors(pg, errsM)
    pg.goto(BASE); pg.evaluate("() => localStorage.clear()"); pg.reload(); pg.wait_for_timeout(400)
    s = read_state(pg)
    now_real = int(time.time() * 1000)
    m = []
    for i in range(20):
        m.append({'id': 'm_md%d' % i, 'author': 'otingi', 'text': '모바일 시간 확인 메시지 %d' % i,
                  'ts': now_real - (25 - i) * 60000})
    for i in range(3):
        m.append({'id': 'm_mg%d' % i, 'author': 'odungi', 'text': '연속 메시지 그룹 %d' % i, 'ts': now_real - 3000 + i * 500})
    s['messages']['c_dk_work'] = m
    # 안 읽음용: 시드 메시지(몇 분 전)보다는 새롭지만, 지금 보낼 메시지보다는 과거 시각으로 둠
    s['messages']['c_nk_work'] += [{'id': 'm_mu%d' % i, 'author': 'stark', 'text': '냠콩 새 글 %d' % i, 'ts': now_real - 2000 + i} for i in range(4)]
    s['activeChannel'] = 'c_dk_work'; s['activeWorkspace'] = 'g_dokkaebi'
    write_state(pg, s)
    pg.reload(); pg.wait_for_timeout(500)

    ov = overflow(pg)
    check('mobile 390: no horizontal overflow', ov['sw'] <= ov['iw'] and ov['bw'] <= ov['iw'], ov)
    tc = time_coverage(pg)
    bad = [x for x in tc if not x['ok']]
    check('mobile 390: every message has visible time (grouped included)', len(tc) >= 20 and all(x['ok'] for x in tc),
          bad[:3] if bad else len(tc))
    check('mobile 390: grouped gutter times visible',
          pg.locator('.msg.grouped').count() >= 2 and pg.locator('.msg.grouped .gutter-time').count() == pg.locator('.msg.grouped').count(),
          (pg.locator('.msg.grouped').count(), pg.locator('.msg.grouped .gutter-time').count()))
    gtxt = pg.locator('.msg.grouped .gutter-time').last.inner_text()
    check('mobile 390: gutter time readable text (오전/오후 h:mm)', ('오전' in gtxt or '오후' in gtxt) and ':' in gtxt, gtxt)
    ok, si = at_bottom(pg)
    check('mobile 390: reload lands at bottom (latest visible)', ok, si)
    check('mobile 390: title = (4) 여름이네 작업실', pg.title() == '(4) 여름이네 작업실', pg.title())
    hb = pg.locator('#open-drawer #drawer-unread')
    check('mobile 390: hamburger button shows total unread badge 4 (drawer closed)',
          hb.is_visible() and hb.inner_text() == '4', hb.inner_text() if hb.count() else 'none')
    calls = pg.evaluate("() => window.__badgeCalls")
    check('mobile 390: setAppBadge(4) called', ['set', 4] in calls, calls)
    acm = pg.evaluate("() => window.__androidCounts")
    check('mobile 390: AndroidBadge.setCount(4) called', 4 in acm and acm[-1] == 4, acm)
    pg.screenshot(path=OUT + 'yeoreum_ws_ux_mobile_time_unread.png')
    check('mobile time/unread screenshot saved', os.path.exists(OUT + 'yeoreum_ws_ux_mobile_time_unread.png'))

    # 드로어: 채널·작업실 배지
    pg.locator('#open-drawer').click(); pg.wait_for_timeout(350)
    nb = pg.locator('.chan[data-ch="c_nk_work"] .unread-badge')
    wb = pg.locator('.ws-group[data-ws="g_nyamkong"] .ws-head-row .ws-unread')
    check('mobile drawer: channel badge 4 + workspace header badge 4',
          nb.count() == 1 and nb.inner_text() == '4' and wb.count() == 1 and wb.inner_text() == '4',
          (nb.inner_text() if nb.count() else 'none', wb.inner_text() if wb.count() else 'none'))
    rail_badges = pg.evaluate("() => Array.from(document.querySelectorAll('#rail .unread-badge')).map(b => ({ ws: b.closest('[data-ws-jump]') ? b.closest('[data-ws-jump]').dataset.wsJump : 'none', text: b.textContent }))")
    check('mobile drawer: rail badge only on 냠콩 tile = 4', rail_badges == [{'ws': 'g_nyamkong', 'text': '4'}], rail_badges)
    ovd = overflow(pg)
    check('mobile drawer: no horizontal overflow', ovd['sw'] <= ovd['iw'], ovd)
    pg.screenshot(path=OUT + 'yeoreum_ws_ux_mobile_drawer_unread.png')
    check('mobile drawer screenshot saved', os.path.exists(OUT + 'yeoreum_ws_ux_mobile_drawer_unread.png'))
    pg.locator('.chan[data-ch="c_nk_work"]').click(); pg.wait_for_timeout(500)
    check('mobile: channel tap switches to 냠콩 작업방 and closes drawer',
          pg.inner_text('#top-crumb') == '냠콩' and pg.inner_text('#top-chan-name') == '작업방' and
          pg.evaluate("() => document.getElementById('drawer-shell').getBoundingClientRect().right <= 0"),
          pg.inner_text('#top-crumb') + ' / ' + pg.inner_text('#top-chan-name'))
    check('mobile: unread cleared after opening channel (title default)',
          pg.title() == '여름이네 작업실' and pg.locator('#open-drawer #drawer-unread').is_hidden(), pg.title())
    ok, si = at_bottom(pg)
    check('mobile: channel switch lands at bottom', ok, si)
    pg.screenshot(path=OUT + 'yeoreum_ws_ux_mobile_after_channel.png')
    check('mobile after-channel screenshot saved', os.path.exists(OUT + 'yeoreum_ws_ux_mobile_after_channel.png'))

    # 모바일 Enter 줄바꿈 + 버튼 전송
    ta = pg.locator('#composer-input')
    h0 = ta.evaluate("el => el.getBoundingClientRect().height")
    ta.click(); ta.type('모바일 첫 줄'); pg.keyboard.press('Enter'); ta.type('모바일 둘째 줄'); pg.wait_for_timeout(120)
    val = ta.input_value()
    check('mobile: Enter inserts newline (not sent)', val == '모바일 첫 줄\n모바일 둘째 줄', repr(val))
    h1 = ta.evaluate("el => el.getBoundingClientRect().height")
    check('mobile: textarea grows on newline', h1 > h0 + 10, (h0, h1))
    pg.screenshot(path=OUT + 'yeoreum_ws_ux_mobile_composer_multiline.png')
    check('mobile multiline composer screenshot saved', os.path.exists(OUT + 'yeoreum_ws_ux_mobile_composer_multiline.png'))
    before = pg.locator('.msg').count()
    pg.locator('#send-btn').click(); pg.wait_for_timeout(300)
    last = pg.locator('.msg').last.inner_text()
    check('mobile: send button sends multiline message',
          pg.locator('.msg').count() == before + 1 and '모바일 첫 줄' in last and '모바일 둘째 줄' in last and ta.input_value() == '',
          last[:60])
    ok, si = at_bottom(pg)
    check('mobile: after sending, latest message at bottom', ok, si)

    # 다른 채널로 다시 전환 → 최신 글
    pg.locator('#open-drawer').click(); pg.wait_for_timeout(300)
    pg.locator('.chan[data-ch="c_dk_work"]').click(); pg.wait_for_timeout(500)
    ok, si = at_bottom(pg)
    check('mobile: switching back to 도깨비의세계 작업방 lands at bottom',
          ok and pg.inner_text('#top-crumb') == '도깨비의세계', (ok, si['gap'], pg.inner_text('#top-crumb')))
    ov2 = overflow(pg)
    check('mobile: no horizontal overflow after interactions', ov2['sw'] <= ov2['iw'] and ov2['bw'] <= ov2['iw'], ov2)
    check('mobile: zero console/page errors', len(errsM) == 0, errsM[:5])
    ctxM.close()

    br.close()

srv.shutdown()
fails = [r for r in results if not r[1]]
print('\n==== SUMMARY ====')
print('total', len(results), 'passed', len(results) - len(fails), 'failed', len(fails))
for f in fails:
    print('FAILED:', f[0], f[2])
sys.exit(1 if fails else 0)
