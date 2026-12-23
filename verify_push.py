# -*- coding: utf-8 -*-
"""여름이네 작업실 — 웹 푸시 알림 · 앱 아이콘 배지 검증
1) Cloudflare Worker (/push/notify) 모듈을 Chromium 에서 직접 실행 —
   VAPID ES256 서명 · RFC 8291 aes128gcm 암호화/복호화 · 만료 구독 정리 · 인증 실패 · 기존 라우트 회귀
2) sw.js push / notificationclick / BADGE_SYNC 핸들러 (가짜 서비스워커 전역에서 실행)
3) index.html 종 아이콘 버튼 — Supabase RPC 목으로 구독 등록/해제 · 상태 표시 · ?ch= 딥링크 · 390px 넘침
"""
import functools, http.server, threading, json, os, sys, re, time, base64, hashlib
from datetime import datetime, timezone, timedelta
from playwright.sync_api import sync_playwright

ROOT = '/workspace/yeoreum-workspace'
PORT = 8994
BASE = f'http://127.0.0.1:{PORT}/index.html'
OUT = '/workspace/downloads/'
os.makedirs(OUT, exist_ok=True)

_cfg = open(os.path.join(ROOT, 'js', 'config.js'), encoding='utf-8').read()
VAPID_PUBLIC = re.search(r"PUSH_VAPID_PUBLIC_KEY:\s*'([^']+)'", _cfg).group(1)

class H(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *a): pass

srv = http.server.ThreadingHTTPServer(('127.0.0.1', PORT), functools.partial(H, directory=ROOT))
threading.Thread(target=srv.serve_forever, daemon=True).start()

results = []
def check(name, cond, detail=''):
    results.append((name, bool(cond), detail))
    print(('PASS ' if cond else 'FAIL ') + name + ((' :: ' + str(detail)) if detail != '' else ''))

# ---------------------------------------------------------------- 1) Worker 모듈
WORKER_TEST_JS = r"""
async () => {
  const mod = await import('/cloudflare/r2-upload-worker.js');
  const worker = mod.default;
  const out = {};
  const b64u = (buf) => { const a = new Uint8Array(buf); let s=''; for (let i=0;i<a.length;i++) s+=String.fromCharCode(a[i]); return btoa(s).replace(/\+/g,'-').replace(/\//g,'_').replace(/=+$/g,''); };
  const b64uDec = (s) => { let x=String(s).replace(/-/g,'+').replace(/_/g,'/'); while(x.length%4)x+='='; const bin=atob(x); const o=new Uint8Array(bin.length); for(let i=0;i<bin.length;i++) o[i]=bin.charCodeAt(i); return o; };
  const concat = (arrs) => { let n=0; arrs.forEach(a=>n+=a.length); const o=new Uint8Array(n); let p=0; arrs.forEach(a=>{o.set(a,p);p+=a.length;}); return o; };
  const utf8 = (s) => new TextEncoder().encode(s);

  /* VAPID 테스트 키 쌍 */
  const vapid = await crypto.subtle.generateKey({name:'ECDSA', namedCurve:'P-256'}, true, ['sign','verify']);
  const jwk = await crypto.subtle.exportKey('jwk', vapid.privateKey);
  const vapidPublic = b64u(concat([new Uint8Array([4]), b64uDec(jwk.x), b64uDec(jwk.y)]));

  async function makeSub(endpoint) {
    const kp = await crypto.subtle.generateKey({name:'ECDH', namedCurve:'P-256'}, true, ['deriveBits']);
    const pub = new Uint8Array(await crypto.subtle.exportKey('raw', kp.publicKey));
    const auth = crypto.getRandomValues(new Uint8Array(16));
    return { endpoint, p256dh: b64u(pub), auth: b64u(auth), _priv: kp.privateKey, _pub: pub, _authRaw: auth };
  }
  const subA = await makeSub('https://push.example.test/a');
  const subB = await makeSub('https://push.example.test/b');

  const log = { rpc: [], pushes: [] };
  const realFetch = window.fetch;
  window.fetch = async (input, init={}) => {
    const url = typeof input === 'string' ? input : input.url;
    if (url.startsWith('https://mock.supabase.co/rest/v1/rpc/')) {
      const fn = url.split('/').pop();
      const body = JSON.parse(init.body || '{}');
      log.rpc.push({ fn, body });
      if (fn === 'ws_push_targets') {
        return new Response(JSON.stringify({ ok:true, message_id:'m_1', channel_id:'c_dk_work', channel_name:'작업방',
          workspace_id:'g_dokkaebi', workspace_name:'도깨비의세계', author_name:'오둥이',
          title:'오둥이 · #작업방', body:'확인했습니다!', created_at:'2026-12-23T01:00:00Z',
          subscriptions:[
            { endpoint: subA.endpoint, p256dh: subA.p256dh, auth: subA.auth, agent_id:'jun' },
            { endpoint: subB.endpoint, p256dh: subB.p256dh, auth: subB.auth, agent_id:'hyemin' }
          ] }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      if (fn === 'ws_push_prune') {
        return new Response(JSON.stringify({ ok:true, removed:(body.p_endpoints||[]).length }), { status: 200, headers: { 'Content-Type': 'application/json' } });
      }
      return new Response(JSON.stringify({ ok:true }), { status: 200, headers: { 'Content-Type': 'application/json' } });
    }
    if (url.startsWith('https://push.example.test/')) {
      const h = {};
      const hs = init.headers || {};
      if (typeof hs.entries === 'function') { for (const [k, v] of hs.entries()) h[k.toLowerCase()] = v; }
      else { Object.keys(hs).forEach(k => { h[k.toLowerCase()] = hs[k]; }); }
      log.pushes.push({ url, headers: h, body: Array.from(new Uint8Array(init.body)) });
      const status = url.endsWith('/b') ? 410 : 201;
      return new Response('', { status });
    }
    return realFetch(input, init);
  };

  const env = { SUPABASE_URL:'https://mock.supabase.co', SUPABASE_ANON_KEY:'sb_publishable_test',
    PUSH_WEBHOOK_SECRET:'test-secret-abcdef123456', VAPID_PRIVATE_KEY: JSON.stringify(jwk) };

  /* --- 정상 발송 --- */
  const res = await worker.fetch(new Request('https://worker.test/push/notify', {
    method:'POST', headers:{'content-type':'application/json','X-Push-Secret':env.PUSH_WEBHOOK_SECRET},
    body: JSON.stringify({ type:'INSERT', table:'messages', record:{ id:'m_1' } })
  }), env);
  out.notifyStatus = res.status;
  out.notifyBody = await res.json();
  out.rpcFns = log.rpc.map(r => r.fn);
  out.targetsSecretOk = (log.rpc.find(r => r.fn === 'ws_push_targets') || {}).body?.p_secret === env.PUSH_WEBHOOK_SECRET;
  out.pruneBody = (log.rpc.find(r => r.fn === 'ws_push_prune') || {}).body || null;
  out.pushCount = log.pushes.length;

  /* --- 푸시 본문 복호화 (RFC 8291) --- */
  const pushA = log.pushes.find(p => p.url === 'https://push.example.test/a');
  out.hasPushA = !!pushA;
  if (pushA) {
    out.pushHeaders = pushA.headers;
    const bytes = new Uint8Array(pushA.body);
    const hdr = bytes.slice(0, 86);
    const salt = hdr.slice(0, 16);
    const rs = new DataView(hdr.buffer).getUint32(16, false);
    const idlen = hdr[20];
    const asPub = hdr.slice(21, 21 + idlen);
    const ct = bytes.slice(86);
    out.rs = rs; out.idlen = idlen; out.totalLen = bytes.length; out.ctLen = ct.length;
    const asKey = await crypto.subtle.importKey('raw', asPub, {name:'ECDH', namedCurve:'P-256'}, false, []);
    const ecdh = new Uint8Array(await crypto.subtle.deriveBits({name:'ECDH', public: asKey}, subA._priv, 256));
    const info = concat([utf8('WebPush: info\0'), subA._pub, asPub]);
    const ecdhKey = await crypto.subtle.importKey('raw', ecdh, 'HKDF', false, ['deriveBits']);
    const ikm = new Uint8Array(await crypto.subtle.deriveBits({name:'HKDF', hash:'SHA-256', salt: subA._authRaw, info}, ecdhKey, 256));
    const ikmKey = await crypto.subtle.importKey('raw', ikm, 'HKDF', false, ['deriveBits']);
    const cek = new Uint8Array(await crypto.subtle.deriveBits({name:'HKDF', hash:'SHA-256', salt, info: utf8('Content-Encoding: aes128gcm\0')}, ikmKey, 128));
    const nonce = new Uint8Array(await crypto.subtle.deriveBits({name:'HKDF', hash:'SHA-256', salt, info: utf8('Content-Encoding: nonce\0')}, ikmKey, 96));
    const aesKey = await crypto.subtle.importKey('raw', cek, {name:'AES-GCM'}, false, ['decrypt']);
    try {
      const pt = new Uint8Array(await crypto.subtle.decrypt({name:'AES-GCM', iv: nonce, additionalData: hdr, tagLength:128}, aesKey, ct));
      out.delimiter = pt[pt.length - 1];
      out.payload = JSON.parse(new TextDecoder().decode(pt.slice(0, pt.length - 1)));
    } catch (e) { out.decryptError = String(e); }
  }

  /* --- VAPID JWT 검증 --- */
  if (pushA) {
    const ah = pushA.headers['authorization'] || '';
    const m = /^vapid t=([^,]+),\s*k=(.+)$/.exec(ah);
    out.vapidShape = !!m;
    if (m) {
      out.vapidKMatches = m[2].trim() === vapidPublic;
      const parts = m[1].split('.');
      out.jwtHeader = JSON.parse(new TextDecoder().decode(b64uDec(parts[0])));
      out.jwtClaims = JSON.parse(new TextDecoder().decode(b64uDec(parts[1])));
      const verKey = await crypto.subtle.importKey('jwk', {kty:'EC', crv:'P-256', x: jwk.x, y: jwk.y, ext: true}, {name:'ECDSA', namedCurve:'P-256'}, false, ['verify']);
      out.vapidSigOk = await crypto.subtle.verify({name:'ECDSA', hash:'SHA-256'}, verKey, b64uDec(parts[2]), utf8(parts[0] + '.' + parts[1]));
    }
  }

  /* --- 잘못된 비밀 --- */
  const rpcBefore = log.rpc.length;
  const bad = await worker.fetch(new Request('https://worker.test/push/notify', {
    method:'POST', headers:{'content-type':'application/json','X-Push-Secret':'wrong'},
    body: JSON.stringify({ type:'INSERT', table:'messages', record:{ id:'m_1' } })
  }), env);
  out.badSecretStatus = bad.status;
  out.badSecretNoRpc = log.rpc.length === rpcBefore;

  /* --- INSERT 아님 → 건너뜀 --- */
  const upd = await worker.fetch(new Request('https://worker.test/push/notify', {
    method:'POST', headers:{'content-type':'application/json','X-Push-Secret':env.PUSH_WEBHOOK_SECRET},
    body: JSON.stringify({ type:'UPDATE', table:'messages', record:{ id:'m_1' } })
  }), env);
  out.skippedStatus = upd.status;
  out.skippedBody = await upd.json();

  /* --- VAPID 키 없음 --- */
  const noV = await worker.fetch(new Request('https://worker.test/push/notify', {
    method:'POST', headers:{'content-type':'application/json','X-Push-Secret':env.PUSH_WEBHOOK_SECRET},
    body: JSON.stringify({ type:'INSERT', table:'messages', record:{ id:'m_1' } })
  }), { SUPABASE_URL: env.SUPABASE_URL, SUPABASE_ANON_KEY: env.SUPABASE_ANON_KEY, PUSH_WEBHOOK_SECRET: env.PUSH_WEBHOOK_SECRET });
  out.noVapidStatus = noV.status;
  out.noVapidBody = await noV.json();

  /* --- 기존 라우트 회귀 --- */
  const health = await worker.fetch(new Request('https://worker.test/health'), env);
  out.health = await health.json();
  const healthNoPush = await worker.fetch(new Request('https://worker.test/health'), {});
  out.healthNoPush = await healthNoPush.json();
  const up401 = await worker.fetch(new Request('https://worker.test/upload', {method:'POST', headers:{'Origin':'https://duck-mui1.github.io','Content-Type':'text/plain'}, body:'x'}), env);
  out.uploadNoTokenStatus = up401.status;
  out.uploadNoTokenBody = await up401.json();
  /* Origin 헤더는 브라우저 Request 생성자에서 금지되어 지워지므로 가벼운 요청 스텁으로 검사 */
  const stubReq = (method, origin) => ({ method, url: 'https://worker.test/upload', headers: { get: (k) => (k.toLowerCase() === 'origin' ? origin : null) } });
  const upOrigin = await worker.fetch(stubReq('POST', 'https://evil.example'), env);
  out.uploadBadOriginStatus = upOrigin.status;
  const optStub = await worker.fetch(stubReq('OPTIONS', 'https://duck-mui1.github.io'), env);
  out.optionsStatus = optStub.status;
  out.optionsCors = optStub.headers.get('access-control-allow-origin');
  const file404 = await worker.fetch(new Request('https://worker.test/files/..%2fetc'), env);
  out.fileTraversalStatus = file404.status;
  const nf = await worker.fetch(new Request('https://worker.test/nope'), env);
  out.notFoundStatus = nf.status;
  const emptySubs = await worker.fetch(new Request('https://worker.test/push/notify', {
    method:'POST', headers:{'content-type':'application/json','X-Push-Secret':env.PUSH_WEBHOOK_SECRET},
    body: JSON.stringify({ type:'INSERT', table:'messages', record:{ } })
  }), env);
  out.noRecordIdStatus = emptySubs.status;

  window.fetch = realFetch;
  return out;
}
"""

# ---------------------------------------------------------------- 2) sw.js
SW_TEST_JS = r"""
async (code) => {
  const listeners = {};
  const shown = [];
  const store = {};
  const badgeCalls = [];
  let opened = null;
  const posted = [];
  let focusCount = 0;
  let closed = 0;

  const fakeCaches = {
    open: async () => ({
      match: async (k) => { const v = store[String(k)]; return v === undefined ? undefined : new Response(String(v)); },
      put: async (k, res) => { store[String(k)] = await res.text(); }
    }),
    keys: async () => [],
    delete: async () => true
  };
  const fakeReg = {
    scope: 'https://duck-mui1.github.io/yeoreum-workspace/',
    active: { state: 'activated' },
    showNotification: async (title, options) => { shown.push({ title, options }); },
    setAppBadge: (n) => { badgeCalls.push(n); return Promise.resolve(); },
    clearAppBadge: () => { badgeCalls.push(0); return Promise.resolve(); }
  };
  const fakeSelf = {
    location: { href: 'https://duck-mui1.github.io/yeoreum-workspace/sw.js', origin: 'https://duck-mui1.github.io' },
    registration: fakeReg,
    navigator: null,
    clients: {
      matchAll: async () => (window.__noWindow ? [] : [{ url: 'https://duck-mui1.github.io/yeoreum-workspace/?foo=1', focus: async () => { focusCount++; return { postMessage: (m) => posted.push(m) }; } }]),
      openWindow: async (u) => { opened = u; }
    },
    addEventListener: (name, fn) => { (listeners[name] = listeners[name] || []).push(fn); },
    skipWaiting: () => {}
  };
  const fn = new Function('self', 'caches', 'Response', 'Request', 'URL', 'fetch', code);
  fn(fakeSelf, fakeCaches, Response, Request, URL, fetch);

  const fire = async (name, ev) => {
    const waits = [];
    ev.waitUntil = (p) => { waits.push(Promise.resolve(p)); };
    (listeners[name] || []).forEach(f => { const r = f(ev); if (r && r.then) waits.push(r); });
    await Promise.all(waits);
  };

  const out = {};
  // push #1
  await fire('push', { data: { json: () => ({ title: '오둥이 · #작업방', body: '확인했습니다!', channel_id: 'c_dk_work', message_id: 'm_1', tag: 'ws-c_dk_work', ts: '2026-12-23T01:00:00Z' }) } });
  out.shown1 = shown[0];
  out.badge1 = badgeCalls[badgeCalls.length - 1];
  out.stored1 = store['./__ws_badge_count__'];
  // push #2
  await fire('push', { data: { json: () => ({ title: '준형 · #전체', body: '새 글', channel_id: 'c_general', message_id: 'm_2' }) } });
  out.badge2 = badgeCalls[badgeCalls.length - 1];
  out.stored2 = store['./__ws_badge_count__'];
  // push with default data (no title)
  await fire('push', { data: { text: () => 'plain' } });
  out.shown3Title = shown[2] && shown[2].title;
  // BADGE_SYNC 0
  await fire('message', { data: { type: 'BADGE_SYNC', total: 0 } });
  out.badgeSync0 = badgeCalls[badgeCalls.length - 1];
  out.storedSync0 = store['./__ws_badge_count__'];
  await fire('message', { data: { type: 'BADGE_SYNC', total: 7 } });
  out.badgeSync7 = badgeCalls[badgeCalls.length - 1];
  out.storedSync7 = store['./__ws_badge_count__'];
  /* BADGE_SYNC 는 카운터만 맞춘다(페이지가 이미 OS 배지를 직접 설정) */
  await fire('push', { data: { json: () => ({ title: '준형 · #전체', body: '7에서 이어짐', channel_id: 'c_general', message_id: 'm_3' }) } });
  out.badgeAfterSync = badgeCalls[badgeCalls.length - 1];
  // notificationclick — existing window focus + postMessage
  await fire('notificationclick', { notification: { close: () => { closed++; }, data: { channel_id: 'c_dk_work', message_id: 'm_1', url: './?ch=c_dk_work&m=m_1' } } });
  out.focusCount = focusCount;
  out.posted = posted.slice();
  out.closed = closed;
  // notificationclick — no window → openWindow
  window.__noWindow = true;
  await fire('notificationclick', { notification: { close: () => {}, data: { channel_id: 'c_general', message_id: 'm_2', url: './?ch=c_general&m=m_2' } } });
  out.opened = opened;
  // pushsubscriptionchange
  await fire('pushsubscriptionchange', {});
  // message SKIP_WAITING is harmless
  await fire('message', { data: { type: 'SKIP_WAITING' } });
  out.listenerNames = Object.keys(listeners).sort();
  return out;
}
"""

# ---------------------------------------------------------------- 3) UI (Supabase mock)
NOW = datetime.now(timezone.utc)
def iso(dt=None):
    return (dt or NOW).isoformat()

ADMIN_TOKEN = 'yr_ws_jun_testtoken1234567890'
rpc_log = []

def agent_json():
    return {'id': 'jun', 'name': '준형', 'role_note': '관리자', 'badge': '사람', 'is_admin': True, 'active': True,
            'has_token': True, 'token_last4': ADMIN_TOKEN[-4:], 'last_seen_at': iso(), 'online': True,
            'color': ['#4752c4', '#7289da'], 'created_at': iso()}

def sync_payload(ch_id):
    channels = [
        {'id': 'c_general', 'workspace_id': 'g_default', 'name': '전체', 'is_default': True, 'topic': '', 'archived': False, 'sort_order': 0, 'created_at': iso()},
        {'id': 'c_dk_work', 'workspace_id': 'g_dk', 'name': '작업방', 'is_default': False, 'topic': '', 'archived': False, 'sort_order': 0, 'created_at': iso()},
    ]
    cid = ch_id if ch_id in ('c_general', 'c_dk_work') else 'c_general'
    ch = next(c for c in channels if c['id'] == cid)
    return {
        'server_time': iso(), 'agent': agent_json(),
        'workspaces': [
            {'id': 'g_default', 'name': '기본', 'icon': 'home', 'is_default': True, 'archived': False, 'sort_order': 0, 'created_at': iso()},
            {'id': 'g_dk', 'name': '도깨비의세계', 'icon': '', 'is_default': False, 'archived': False, 'sort_order': 10, 'created_at': iso()},
        ],
        'channels': channels,
        'agents': [
            agent_json(),
            {'id': 'odungi', 'name': '오둥이', 'role_note': '준형 총괄 비서', 'badge': 'AI', 'is_admin': False, 'active': True,
             'has_token': True, 'token_last4': 'a1b2', 'last_seen_at': iso(), 'online': True,
             'color': ['#c97a1e', '#f0b45a'], 'created_at': iso()},
        ],
        'blocked_logs': [],
        'channel': {'id': cid, 'workspace_id': ch['workspace_id'], 'messages': [], 'tasks': [], 'resources': []}
    }

def supabase_route(route):
    req = route.request
    url = req.url
    fn = url.split('/rpc/')[-1].split('?')[0]
    try:
        body = req.post_data_json or {}
    except Exception:
        body = {}
    rpc_log.append({'fn': fn, 'body': body})
    if fn == 'ws_auth_check':
        data = {'ok': True, 'agent': agent_json()}
    elif fn == 'ws_sync':
        data = sync_payload(body.get('p_channel_id'))
    elif fn == 'ws_list_messages':
        data = []
    elif fn == 'ws_heartbeat':
        data = {'ok': True}
    elif fn == 'ws_push_subscribe':
        data = {'ok': True, 'agent_id': body.get('p_token', '').split('_')[2] if body.get('p_token') else 'jun'}
    elif fn == 'ws_push_unsubscribe':
        data = {'ok': True, 'removed': 1}
    else:
        data = {'ok': True}
    route.fulfill(status=200, headers={'Content-Type': 'application/json', 'Access-Control-Allow-Origin': '*'}, body=json.dumps(data))

def config_route(route):
    cfg = {"SUPABASE_URL": "https://mock.supabase.co", "SUPABASE_ANON_KEY": "sb_publishable_test",
           "R2_UPLOAD_URL": "https://worker.example.test", "R2_PUBLIC_BASE": "",
           "PUSH_VAPID_PUBLIC_KEY": VAPID_PUBLIC}
    route.fulfill(status=200, headers={'Content-Type': 'application/javascript', 'Cache-Control': 'no-store'},
                  body='window.WS_CONFIG = ' + json.dumps(cfg) + ';')

INIT_JS = r"""
(() => {
  try { localStorage.setItem('yeoreum-workspace-token', 'yr_ws_jun_testtoken1234567890'); } catch(e){}
  window.__badges = [];
  try {
    Object.defineProperty(navigator, 'setAppBadge', { configurable: true, value: (n) => { window.__badges.push(n); return Promise.resolve(); } });
    Object.defineProperty(navigator, 'clearAppBadge', { configurable: true, value: () => { window.__badges.push(0); return Promise.resolve(); } });
  } catch(e){}
  /* 헤드리스 기본 Notification.permission 은 denied 라서 실제 폰처럼 default 로 시작하게 mock */
  window.__perm = 'default';
  const N = function(){};
  Object.defineProperty(N, 'permission', { get() { return window.__perm; } });
  N.requestPermission = async () => { window.__perm = 'granted'; return 'granted'; };
  Object.defineProperty(window, 'Notification', { configurable: true, value: N });
})();
"""

PUSH_MOCK_JS = r"""
() => {
  window.__sub = null;
  window.__subOpts = null;
  window.__pm = {
    getSubscription: async () => window.__sub,
    subscribe: async (opts) => {
      window.__subOpts = { userVisibleOnly: opts.userVisibleOnly, key: Array.from(opts.applicationServerKey || []) };
      window.__sub = {
        endpoint: 'https://push.example.test/ep-1',
        toJSON: () => ({ endpoint: 'https://push.example.test/ep-1', keys: { p256dh: 'BOrTestP256dhKey_0123456789abcdefghijklmnopqrstuvwxyzABCDEFGH', auth: 'auth-1234567890' } }),
        unsubscribe: async () => { window.__unsubCalled = true; window.__sub = null; return true; }
      };
      return window.__sub;
    }
  };
  Object.defineProperty(ServiceWorkerRegistration.prototype, 'pushManager', { configurable: true, get() { return window.__pm; } });
  window.__perm = 'default';
  const N = function(){};
  Object.defineProperty(N, 'permission', { get() { return window.__perm; } });
  N.requestPermission = async () => { window.__perm = 'granted'; return 'granted'; };
  Object.defineProperty(window, 'Notification', { configurable: true, value: N });
}
"""

with sync_playwright() as p:
    br = p.chromium.launch()

    # ---------- 1) Worker module ----------
    ctx = br.new_context()
    page = ctx.new_page()
    page.route(f'http://127.0.0.1:{PORT}/__blank__', lambda route: route.fulfill(status=200, content_type='text/html', body='<!doctype html><meta charset=utf-8><body></body>'))
    page.goto(f'http://127.0.0.1:{PORT}/__blank__')
    w = page.evaluate(WORKER_TEST_JS)
    check('worker: /push/notify 정상 200', w['notifyStatus'] == 200, w.get('notifyBody'))
    check('worker: 발송 1 · 실패 1(410) · 만료 정리 1', w['notifyBody'].get('sent') == 1 and w['notifyBody'].get('failed') == 1 and w['notifyBody'].get('expired') == 1 and w['notifyBody'].get('total') == 2, w.get('notifyBody'))
    check('worker: ws_push_targets 에 비밀 전달', w.get('targetsSecretOk') is True)
    check('worker: 만료 endpoint 만 ws_push_prune', w.get('pruneBody') and w['pruneBody'].get('p_endpoints') == ['https://push.example.test/b'], w.get('pruneBody'))
    check('worker: 구독자 2곳으로 POST', w.get('pushCount') == 2, w.get('pushCount'))
    ph = w.get('pushHeaders') or {}
    check('worker: Content-Encoding aes128gcm · TTL 86400', ph.get('content-encoding') == 'aes128gcm' and ph.get('ttl') == '86400', ph.get('content-encoding'))
    check('worker: 헤더 rs=4096 · idlen=65 · 헤더 86바이트', w.get('rs') == 4096 and w.get('idlen') == 65 and w.get('totalLen', 0) > 86, (w.get('rs'), w.get('idlen'), w.get('totalLen')))
    check('worker: RFC 8291 암호문 복호화 성공', 'payload' in w and 'decryptError' not in w, w.get('decryptError'))
    pl = w.get('payload') or {}
    check('worker: 복호화 본문 제목/내용', pl.get('title') == '오둥이 · #작업방' and pl.get('body') == '확인했습니다!', pl.get('title'))
    check('worker: 복호화 본문 채널/딥링크/tag', pl.get('channel_id') == 'c_dk_work' and pl.get('url') == './?ch=c_dk_work&m=m_1' and pl.get('tag') == 'ws-c_dk_work', pl.get('url'))
    check('worker: 마지막 레코드 구분자 0x02', w.get('delimiter') == 2, w.get('delimiter'))
    check('worker: VAPID Authorization 형식', w.get('vapidShape') is True, ph.get('authorization', '')[:24])
    check('worker: VAPID k = 공개 키', w.get('vapidKMatches') is True)
    check('worker: VAPID JWT 헤더 alg ES256/typ JWT', w.get('jwtHeader') == {'typ': 'JWT', 'alg': 'ES256'}, w.get('jwtHeader'))
    jc = w.get('jwtClaims') or {}
    check('worker: VAPID aud = 푸시 서비스 origin', jc.get('aud') == 'https://push.example.test', jc.get('aud'))
    check('worker: VAPID sub mailto · exp 미래', jc.get('sub') == 'mailto:jhlee6033@gmail.com' and jc.get('exp', 0) > int(time.time()), (jc.get('sub'), jc.get('exp')))
    check('worker: VAPID ES256 서명 검증', w.get('vapidSigOk') is True)
    check('worker: 잘못된 비밀 → 401 · RPC 안 부름', w.get('badSecretStatus') == 401 and w.get('badSecretNoRpc') is True)
    check('worker: INSERT 아님 → skipped', w.get('skippedStatus') == 200 and w.get('skippedBody', {}).get('skipped') is True, w.get('skippedBody'))
    check('worker: VAPID 키 없음 → 500 PUSH_NOT_CONFIGURED', w.get('noVapidStatus') == 500 and w.get('noVapidBody', {}).get('error') == 'PUSH_NOT_CONFIGURED', w.get('noVapidBody'))
    check('worker: /health ok · push true', w.get('health', {}).get('ok') is True and w.get('health', {}).get('push') is True, w.get('health'))
    check('worker: /health push 설정 없으면 false', w.get('healthNoPush', {}).get('push') is False, w.get('healthNoPush'))
    check('worker: 회귀 /upload 토큰 없음 → 401', w.get('uploadNoTokenStatus') == 401 and w.get('uploadNoTokenBody', {}).get('error') == 'WS_ACCESS_DENIED', w.get('uploadNoTokenBody'))
    check('worker: 회귀 /upload 다른 출처 → 403', w.get('uploadBadOriginStatus') == 403)
    check('worker: 회귀 /files 경로 탈출 → 404', w.get('fileTraversalStatus') == 404)
    check('worker: 회귀 모르는 경로 → 404', w.get('notFoundStatus') == 404)
    check('worker: 회귀 OPTIONS 204 · CORS', w.get('optionsStatus') == 204 and w.get('optionsCors') == 'https://duck-mui1.github.io', (w.get('optionsStatus'), w.get('optionsCors')))
    check('worker: record.id 없음 → 400', w.get('noRecordIdStatus') == 400, w.get('noRecordIdStatus'))

    # ---------- 2) sw.js ----------
    sw_code = open(os.path.join(ROOT, 'sw.js'), encoding='utf-8').read()
    check('sw: CACHE_NAME yeoreum-ws-v7', "var CACHE_NAME = 'yeoreum-ws-v7';" in sw_code)
    swt = page.evaluate(SW_TEST_JS, sw_code)
    s1 = swt.get('shown1') or {}
    check('sw: push → showNotification(제목)', s1.get('title') == '오둥이 · #작업방', s1.get('title'))
    o1 = s1.get('options') or {}
    check('sw: 알림 아이콘 = 서준이 아이콘', o1.get('icon') == './icons/icon-192.png?v=2', o1.get('icon'))
    check('sw: 알림 badge 아이콘', o1.get('badge') == './icons/notify-badge.png')
    check('sw: 알림 data 채널/URL', (o1.get('data') or {}).get('channel_id') == 'c_dk_work' and (o1.get('data') or {}).get('url') == './?ch=c_dk_work', o1.get('data'))
    check('sw: 알림 tag/renotify', o1.get('tag') == 'ws-c_dk_work' and o1.get('renotify') is True, o1.get('tag'))
    check('sw: push 1회 → setAppBadge(1)', swt.get('badge1') == 1, swt.get('badge1'))
    check('sw: push 2회 → setAppBadge(2)', swt.get('badge2') == 2, swt.get('badge2'))
    check('sw: 기본 제목 여름이네 작업실', swt.get('shown3Title') == '여름이네 작업실', swt.get('shown3Title'))
    check('sw: BADGE_SYNC 0 → 카운터 0 저장', swt.get('storedSync0') == '0' and swt.get('badgeSync0') == 3, (swt.get('storedSync0'), swt.get('badgeSync0')))
    check('sw: BADGE_SYNC 7 → 카운터 7 저장', swt.get('storedSync7') == '7', swt.get('storedSync7'))
    check('sw: 동기화된 7에서 push → 배지 8', swt.get('badgeAfterSync') == 8, swt.get('badgeAfterSync'))
    check('sw: notificationclick → 기존 창 포커스 + OPEN_CHANNEL', swt.get('focusCount') == 1 and any(m.get('type') == 'OPEN_CHANNEL' and m.get('channel_id') == 'c_dk_work' for m in swt.get('posted', [])), swt.get('posted'))
    check('sw: notificationclick → 알림 닫음', swt.get('closed') == 1)
    check('sw: 창 없으면 openWindow(?ch=…)', swt.get('opened') == 'https://duck-mui1.github.io/yeoreum-workspace/?ch=c_general&m=m_2', swt.get('opened'))
    check('sw: push/subscriptionchange/message 핸들러 존재', set(['push', 'notificationclick', 'pushsubscriptionchange', 'message']).issubset(set(swt.get('listenerNames', []))), swt.get('listenerNames'))
    ctx.close()

    # ---------- 3) UI (Supabase mock) ----------
    rpc_log.clear()
    ctx = br.new_context(viewport={'width': 390, 'height': 844})
    ctx.add_init_script(INIT_JS)
    page = ctx.new_page()
    errors = []
    page.on('pageerror', lambda e: errors.append(str(e)))
    page.route('**/js/config.js', config_route)
    page.route('https://mock.supabase.co/**', supabase_route)
    page.goto(BASE)
    page.wait_for_selector('#notify-toggle:not([hidden])', timeout=8000)
    check('ui: 로그인 후 종 버튼 표시', page.is_visible('#notify-toggle'))
    check('ui: 초기 상태 알림 켜기(aria-label)', page.get_attribute('#notify-toggle', 'aria-label') == '알림 켜기', page.get_attribute('#notify-toggle', 'aria-label'))
    page.screenshot(path=OUT + 'yeoreum_ws_push_bell_off_390.png')

    page.evaluate(PUSH_MOCK_JS)
    page.click('#notify-toggle')
    page.wait_for_function("() => document.querySelector('#notify-toggle').getAttribute('aria-label') === '알림 끄기'", timeout=6000)
    subs_calls = [r for r in rpc_log if r['fn'] == 'ws_push_subscribe']
    check('ui: 클릭 → 권한 요청 + subscribe', len(subs_calls) == 1, len(subs_calls))
    sc = subs_calls[0]['body'] if subs_calls else {}
    check('ui: ws_push_subscribe 인자 endpoint/p256dh/auth', sc.get('p_endpoint') == 'https://push.example.test/ep-1' and sc.get('p_p256dh', '').startswith('BOrTest') and sc.get('p_auth') == 'auth-1234567890', {k: (str(v)[:32]) for k, v in sc.items() if k != 'p_token'})
    check('ui: ws_push_subscribe p_token 포함 · UA', str(sc.get('p_token', '')).startswith('yr_ws_jun_') and len(str(sc.get('p_user_agent', ''))) > 10)
    opts = page.evaluate('() => window.__subOpts')
    check('ui: subscribe userVisibleOnly + VAPID 공개 키 65바이트', opts and opts.get('userVisibleOnly') is True and len(opts.get('key', [])) == 65 and opts['key'][0] == 4, (opts or {}).get('userVisibleOnly'))
    pub_expect = list(base64.urlsafe_b64decode(VAPID_PUBLIC + '=' * (-len(VAPID_PUBLIC) % 4)))
    check('ui: applicationServerKey = config 공개 키', opts and opts.get('key') == pub_expect)
    check('ui: 켜짐 상태 class on · aria-pressed true', 'on' in (page.get_attribute('#notify-toggle', 'class') or '') and page.get_attribute('#notify-toggle', 'aria-pressed') == 'true')
    check('ui: localStorage want=1', page.evaluate("() => localStorage.getItem('yeoreum_ws_push_want_v1')") == '1')
    page.screenshot(path=OUT + 'yeoreum_ws_push_bell_on_390.png')

    page.click('#notify-toggle')
    page.wait_for_function("() => document.querySelector('#notify-toggle').getAttribute('aria-label') === '알림 켜기'", timeout=6000)
    unsubs = [r for r in rpc_log if r['fn'] == 'ws_push_unsubscribe']
    check('ui: 다시 클릭 → ws_push_unsubscribe(endpoint)', len(unsubs) == 1 and unsubs[0]['body'].get('p_endpoint') == 'https://push.example.test/ep-1', [u['body'] for u in unsubs])
    check('ui: PushManager unsubscribe 호출 · want=0', page.evaluate('() => window.__unsubCalled === true && window.__sub === null') and page.evaluate("() => localStorage.getItem('yeoreum_ws_push_want_v1')") == '0')

    # 390px 레이아웃 넘침 없음
    ov = page.evaluate("() => ({ sw: document.documentElement.scrollWidth, iw: window.innerWidth })")
    check('ui: 390px 가로 넘침 없음 (종 버튼 포함)', ov['sw'] <= ov['iw'] + 1, ov)

    check('ui: 페이지 오류 없음', len(errors) == 0, errors[:3])
    ctx.close()

    # ?ch= 딥링크 (알림 클릭으로 새 창이 열릴 때) — 새 컨텍스트
    ctx2 = br.new_context(viewport={'width': 390, 'height': 844})
    ctx2.add_init_script(INIT_JS)
    page2 = ctx2.new_page()
    errors2 = []
    page2.on('pageerror', lambda e: errors2.append(str(e)))
    page2.route('**/js/config.js', config_route)
    page2.route('https://mock.supabase.co/**', supabase_route)
    page2.goto(BASE + '?ch=c_dk_work&m=m_1')
    page2.wait_for_function("() => document.querySelector('#top-chan-name') && document.querySelector('#top-chan-name').textContent === '작업방'", timeout=8000)
    check('ui: ?ch=c_dk_work → 해당 채널로 진입', page2.text_content('#top-chan-name') == '작업방', page2.text_content('#top-chan-name'))
    check('ui: 진입 후 주소에서 ch/m 제거', 'ch=' not in page2.url and 'm=' not in page2.url, page2.url)
    check('ui: 딥링크 페이지 오류 없음', len(errors2) == 0, errors2[:3])
    ctx2.close()
    br.close()

# ---------------------------------------------------------------- summary
passed = sum(1 for _, ok, _ in results if ok)
print(f'\n=== {passed}/{len(results)} PASS ===')
if passed != len(results):
    print('FAILED:')
    for n, ok, d in results:
        if not ok:
            print(' -', n, '::', d)
    sys.exit(1)
