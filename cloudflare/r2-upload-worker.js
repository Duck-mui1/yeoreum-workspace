/* ================================================================
   여름이네 작업실 — Cloudflare Worker
   (R2 사진·영상·문서 업로드 + Web Push 발송)
   ----------------------------------------------------------------
   · POST /upload      : 여름이네 작업실 토큰(X-WS-Token)을 Supabase ws_auth_check 로
                         확인한 뒤 R2 버킷에 저장하고 공개 URL 을 돌려줍니다.
                         multipart/form-data — file(필수), channel_id, workspace_id
   · GET  /files/<key> : 공개 버킷(r2.dev·커스텀 도메인)을 쓰지 않을 때 Worker 가
                         직접 스트리밍(캐시 헤더 public, max-age=31536000, immutable)
   · POST /push/notify : Supabase Database Webhook(messages INSERT) 을 받아
                         웹 푸시(VAPID ES256 + RFC 8291 aes128gcm) 로 구독자에게 발송.
                         헤더 X-Push-Secret == env.PUSH_WEBHOOK_SECRET 이어야 합니다.
   · GET  /health      : { ok: true, push: boolean }

   환경 변수 / 바인딩 (wrangler.toml — wrangler.toml.example 참고)
     SUPABASE_URL         Supabase 프로젝트 URL
     SUPABASE_ANON_KEY    Supabase publishable(anon) key
     R2_BUCKET            R2 버킷 바인딩 ([[r2_buckets]])
     R2_PUBLIC_BASE       (선택) 공개 버킷 주소 https://pub-xxxx.r2.dev — 비우면 /files/<key>
     ALLOWED_ORIGINS      (선택) 쉼표 구분, 기본 https://duck-mui1.github.io,http://localhost,http://127.0.0.1
     PUSH_WEBHOOK_SECRET  (Secret) Database Webhook 공유 비밀 — DB 에는 SHA-256 해시만 저장
     VAPID_PRIVATE_KEY    (Secret) VAPID P-256 비공개 키 JWK JSON {kty,crv,x,y,d}
     VAPID_SUBJECT        (선택) VAPID 연락처, 기본 mailto:jhlee6033@gmail.com
   ================================================================ */

const DEFAULT_ORIGINS = ['https://duck-mui1.github.io', 'http://localhost', 'http://127.0.0.1'];
const DEFAULT_VAPID_SUBJECT = 'mailto:jhlee6033@gmail.com';
const PUSH_TTL = 86400; /* 24시간 */
const PUSH_MAX_SUBS = 200;

const IMAGE_TYPES = {
  'image/jpeg': 'jpg',
  'image/png': 'png',
  'image/webp': 'webp',
  'image/gif': 'gif'
};
const VIDEO_TYPES = {
  'video/mp4': 'mp4',
  'video/webm': 'webm',
  'video/quicktime': 'mov'
};
const DOC_TYPES = {
  'text/csv': 'csv',
  'application/csv': 'csv',
  'text/comma-separated-values': 'csv',
  'application/vnd.ms-excel': 'csv',
  'text/plain': 'txt',
  'application/json': 'json',
  'application/pdf': 'pdf',
  'application/zip': 'zip',
  'application/x-zip-compressed': 'zip'
};
/* Content-Type 이 비었거나 application/octet-stream 일 때는 이 확장자만 문서로 허용한다 */
const DOC_EXT_TYPES = {
  csv: 'text/csv',
  txt: 'text/plain',
  json: 'application/json',
  pdf: 'application/pdf',
  zip: 'application/zip'
};

const MAX_IMAGE_BYTES = 10 * 1024 * 1024;   /* 10MB */
const MAX_VIDEO_BYTES = 50 * 1024 * 1024;   /* 50MB */
const MAX_DOC_BYTES = 10 * 1024 * 1024;     /* 10MB */
const MAX_KEY_LENGTH = 400;
const CACHE_CONTROL = 'public, max-age=31536000, immutable';

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const origin = request.headers.get('Origin') || '';
    const allowed = allowedOrigins(env);

    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 204, headers: corsHeaders(origin, allowed) });
    }

    try {
      if (request.method === 'GET' && url.pathname === '/health') {
        return json({ ok: true, service: 'yeoreum-ws-r2-upload', push: pushConfigured(env) }, 200, origin, allowed);
      }

      if (request.method === 'POST' && url.pathname === '/upload') {
        return await handleUpload(request, env, url, origin, allowed);
      }

      if (request.method === 'GET' && url.pathname.indexOf('/files/') === 0) {
        return await handleFile(url.pathname.slice('/files/'.length), env, origin, allowed);
      }

      if (request.method === 'POST' && url.pathname === '/push/notify') {
        return await handlePushNotify(request, env, origin, allowed);
      }

      return json({ ok: false, error: 'NOT_FOUND', message: 'POST /upload · GET /files/<key> · POST /push/notify · GET /health' }, 404, origin, allowed);
    } catch (err) {
      return json({ ok: false, error: 'SERVER_ERROR', message: String((err && err.message) || err) }, 500, origin, allowed);
    }
  }
};

function allowedOrigins(env) {
  const raw = (env && env.ALLOWED_ORIGINS) ? String(env.ALLOWED_ORIGINS) : '';
  const list = raw.split(',').map(function (s) { return s.trim().replace(/\/+$/, ''); }).filter(Boolean);
  return list.length ? list : DEFAULT_ORIGINS;
}

/* 요청 출처가 허용 목록에 있거나 그 하위 경로(/yeoreum-workspace/…)일 때만 CORS 허용 */
function originAllowed(origin, allowed) {
  if (!origin) return false;
  const o = origin.replace(/\/+$/, '');
  return allowed.some(function (a) { return o === a || o.indexOf(a + '/') === 0; });
}

function corsHeaders(origin, allowed) {
  const h = {
    'Access-Control-Allow-Methods': 'GET,POST,OPTIONS',
    'Access-Control-Allow-Headers': 'Content-Type,X-WS-Token,Authorization',
    'Access-Control-Max-Age': '86400',
    'Vary': 'Origin'
  };
  if (origin && originAllowed(origin, allowed)) h['Access-Control-Allow-Origin'] = origin;
  return h;
}

function json(body, status, origin, allowed) {
  const h = Object.assign({ 'Content-Type': 'application/json; charset=utf-8', 'Cache-Control': 'no-store' }, corsHeaders(origin, allowed));
  return new Response(JSON.stringify(body), { status: status, headers: h });
}

function cleanId(v, fallback) {
  const s = String(v || '').toLowerCase().replace(/[^a-z0-9_-]/g, '').slice(0, 40);
  return s || fallback;
}

function bearerToken(request) {
  const direct = request.headers.get('X-WS-Token');
  if (direct) return direct.trim();
  const auth = request.headers.get('Authorization') || '';
  const m = /^Bearer\s+(.+)$/i.exec(auth.trim());
  return m ? m[1].trim() : '';
}

function supabaseHeaders(env) {
  const key = String(env.SUPABASE_ANON_KEY || '').trim();
  const headers = { 'apikey': key, 'Content-Type': 'application/json' };
  if (/^eyJ/.test(key)) headers['Authorization'] = 'Bearer ' + key;
  return headers;
}

async function supabaseRpc(fn, params, env) {
  if (!env.SUPABASE_URL || !env.SUPABASE_ANON_KEY) throw new Error('Worker 환경 변수 SUPABASE_URL · SUPABASE_ANON_KEY 가 없습니다');
  const base = String(env.SUPABASE_URL).trim().replace(/\/+$/, '');
  const res = await fetch(base + '/rest/v1/rpc/' + fn, {
    method: 'POST',
    headers: supabaseHeaders(env),
    body: JSON.stringify(params || {})
  });
  const data = await res.json().catch(function () { return null; });
  if (!res.ok) {
    const msg = (data && (data.message || data.hint)) || ('HTTP ' + res.status);
    throw new Error(String(msg));
  }
  return data;
}

async function verifyWorkspaceToken(token, env) {
  if (!token || token.length < 12) return { ok: false, reason: '토큰이 필요합니다' };
  try {
    const data = await supabaseRpc('ws_auth_check', { p_token: token }, env);
    if (!data || !data.ok) return { ok: false, reason: (data && data.reason) || '미등록 토큰' };
    return { ok: true, agent: data.agent || null };
  } catch (e) {
    return { ok: false, reason: String((e && e.message) || e) };
  }
}

async function handleUpload(request, env, url, origin, allowed) {
  if (!originAllowed(origin, allowed) && origin) {
    return json({ ok: false, error: 'ORIGIN_NOT_ALLOWED', message: '허용되지 않은 출처입니다: ' + origin }, 403, origin, allowed);
  }
  const token = bearerToken(request);
  const auth = await verifyWorkspaceToken(token, env);
  if (!auth.ok) {
    return json({ ok: false, error: 'WS_ACCESS_DENIED', message: auth.reason }, 401, origin, allowed);
  }
  if (!env.R2_BUCKET) {
    return json({ ok: false, error: 'R2_NOT_BOUND', message: 'R2_BUCKET 바인딩이 없습니다 (wrangler.toml [[r2_buckets]])' }, 500, origin, allowed);
  }

  const ct = request.headers.get('Content-Type') || '';
  if (ct.indexOf('multipart/form-data') !== 0) {
    return json({ ok: false, error: 'BAD_REQUEST', message: 'multipart/form-data 로 보내 주세요' }, 400, origin, allowed);
  }
  let form;
  try { form = await request.formData(); } catch (e) {
    return json({ ok: false, error: 'BAD_REQUEST', message: 'form-data 를 읽지 못했습니다' }, 400, origin, allowed);
  }
  const file = form.get('file');
  if (!file || typeof file === 'string' || typeof file.arrayBuffer !== 'function') {
    return json({ ok: false, error: 'BAD_REQUEST', message: 'file 필드가 필요합니다' }, 400, origin, allowed);
  }

  let contentType = String(file.type || '').toLowerCase().split(';')[0].trim();
  let kind = '';
  let ext = '';
  if (Object.prototype.hasOwnProperty.call(IMAGE_TYPES, contentType)) {
    kind = 'image'; ext = IMAGE_TYPES[contentType];
  } else if (Object.prototype.hasOwnProperty.call(VIDEO_TYPES, contentType)) {
    kind = 'video'; ext = VIDEO_TYPES[contentType];
  } else if (Object.prototype.hasOwnProperty.call(DOC_TYPES, contentType)) {
    kind = 'file'; ext = DOC_TYPES[contentType];
  } else if (!contentType || contentType === 'application/octet-stream') {
    /* 브라우저·스크립트가 CSV 등을 octet-stream(또는 빈 타입)으로 보내는 경우 파일 이름 확장자로 판별 */
    const m = /\.([a-z0-9]+)$/.exec(String(file.name || '').trim().toLowerCase());
    const fext = m ? m[1] : '';
    if (fext && Object.prototype.hasOwnProperty.call(DOC_EXT_TYPES, fext)) {
      kind = 'file'; ext = fext; contentType = DOC_EXT_TYPES[fext];
    }
  }
  if (!kind) {
    return json({ ok: false, error: 'UNSUPPORTED_TYPE', message: '허용되지 않은 형식입니다 — 이미지(jpeg·png·webp·gif), 영상(mp4·webm·quicktime), 문서(csv·txt·json·pdf·zip)' }, 415, origin, allowed);
  }
  const size = Number(file.size || 0);
  const max = kind === 'image' ? MAX_IMAGE_BYTES : (kind === 'video' ? MAX_VIDEO_BYTES : MAX_DOC_BYTES);
  if (!size || size > max) {
    return json({ ok: false, error: 'FILE_TOO_LARGE', message: (kind === 'image' ? '이미지는 10MB' : (kind === 'video' ? '영상은 50MB' : '문서는 10MB')) + ' 이하만 올릴 수 있습니다' }, 413, origin, allowed);
  }

  const workspace = cleanId(form.get('workspace_id'), 'default');
  const channel = cleanId(form.get('channel_id'), 'general');
  const now = new Date();
  const ym = now.getUTCFullYear() + '-' + String(now.getUTCMonth() + 1).padStart(2, '0');
  const uuid = (typeof crypto !== 'undefined' && crypto.randomUUID) ? crypto.randomUUID() : (Date.now().toString(36) + '-' + Math.random().toString(36).slice(2, 10));
  const key = workspace + '/' + channel + '/' + ym + '/' + uuid + '.' + ext;

  const bytes = await file.arrayBuffer();
  await env.R2_BUCKET.put(key, bytes, {
    httpMetadata: {
      contentType: contentType,
      cacheControl: CACHE_CONTROL
    },
    customMetadata: {
      agent: auth.agent ? String(auth.agent.id || '') : '',
      original_name: encodeURIComponent(String(file.name || '').slice(0, 180))
    }
  });

  const publicBase = String(env.R2_PUBLIC_BASE || '').trim().replace(/\/+$/, '');
  const fileUrl = publicBase ? (publicBase + '/' + key) : (url.origin + '/files/' + key);
  return json({
    ok: true,
    url: fileUrl,
    type: kind,
    name: String(file.name || ('attachment.' + ext)).slice(0, 200),
    size: size,
    contentType: contentType,
    key: key
  }, 200, origin, allowed);
}

async function handleFile(rawKey, env, origin, allowed) {
  let key;
  try { key = decodeURIComponent(rawKey || ''); } catch (e) { key = rawKey || ''; }
  key = String(key || '').replace(/^\/+/, '');
  if (!key || key.length > MAX_KEY_LENGTH || key.indexOf('..') >= 0 || !/^[a-z0-9_/-]+\.[a-z0-9]+$/i.test(key)) {
    return json({ ok: false, error: 'NOT_FOUND', message: '파일을 찾을 수 없습니다' }, 404, origin, allowed);
  }
  if (!env.R2_BUCKET) {
    return json({ ok: false, error: 'R2_NOT_BOUND', message: 'R2_BUCKET 바인딩이 없습니다' }, 500, origin, allowed);
  }
  const obj = await env.R2_BUCKET.get(key);
  if (!obj) return json({ ok: false, error: 'NOT_FOUND', message: '파일을 찾을 수 없습니다' }, 404, origin, allowed);
  const headers = new Headers();
  obj.writeHttpMetadata(headers);
  headers.set('Cache-Control', CACHE_CONTROL);
  headers.set('ETag', obj.httpEtag);
  const ch = corsHeaders(origin, allowed);
  Object.keys(ch).forEach(function (k) { headers.set(k, ch[k]); });
  return new Response(obj.body, { status: 200, headers: headers });
}

/* ================================================================
   Web Push (RFC 8030 / VAPID RFC 8292 / aes128gcm RFC 8291)
   ================================================================ */

function pushConfigured(env) {
  return !!(env && env.PUSH_WEBHOOK_SECRET && env.VAPID_PRIVATE_KEY && env.SUPABASE_URL && env.SUPABASE_ANON_KEY);
}

function constantTimeEqual(a, b) {
  const x = String(a == null ? '' : a);
  const y = String(b == null ? '' : b);
  let diff = x.length ^ y.length;
  const n = Math.max(x.length, y.length);
  for (let i = 0; i < n; i++) {
    diff |= (x.charCodeAt(i) || 0) ^ (y.charCodeAt(i) || 0);
  }
  return diff === 0;
}

function b64uEncode(bytes) {
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let bin = '';
  for (let i = 0; i < arr.length; i++) bin += String.fromCharCode(arr[i]);
  return btoa(bin).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/g, '');
}

function b64uDecode(str) {
  let s = String(str == null ? '' : str).trim().replace(/-/g, '+').replace(/_/g, '/').replace(/[^A-Za-z0-9+/=]/g, '');
  while (s.length % 4) s += '=';
  const bin = atob(s);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

function concatBytes(parts) {
  let total = 0;
  for (let i = 0; i < parts.length; i++) total += parts[i].length;
  const out = new Uint8Array(total);
  let offset = 0;
  for (let i = 0; i < parts.length; i++) { out.set(parts[i], offset); offset += parts[i].length; }
  return out;
}

function utf8(str) { return new TextEncoder().encode(String(str)); }

async function vapidAuthHeader(endpoint, env) {
  const raw = String((env && env.VAPID_PRIVATE_KEY) || '').trim();
  if (!raw) throw new Error('VAPID_PRIVATE_KEY 가 없습니다');
  let jwk;
  try { jwk = JSON.parse(raw); } catch (e) { throw new Error('VAPID_PRIVATE_KEY 는 JWK JSON 이어야 합니다'); }
  if (!jwk || jwk.kty !== 'EC' || jwk.crv !== 'P-256' || !jwk.x || !jwk.y || !jwk.d) {
    throw new Error('VAPID_PRIVATE_KEY 형식이 올바르지 않습니다');
  }
  const key = await crypto.subtle.importKey('jwk', {
    kty: 'EC', crv: 'P-256', x: jwk.x, y: jwk.y, d: jwk.d, ext: true
  }, { name: 'ECDSA', namedCurve: 'P-256' }, false, ['sign']);

  const publicKey = b64uEncode(concatBytes([new Uint8Array([4]), b64uDecode(jwk.x), b64uDecode(jwk.y)]));
  const aud = new URL(endpoint).origin;
  const nowSec = Math.floor(Date.now() / 1000);
  const header = b64uEncode(utf8(JSON.stringify({ typ: 'JWT', alg: 'ES256' })));
  const claims = b64uEncode(utf8(JSON.stringify({
    aud: aud,
    exp: nowSec + 12 * 3600,
    sub: String(env.VAPID_SUBJECT || DEFAULT_VAPID_SUBJECT)
  })));
  const signingInput = header + '.' + claims;
  const sig = await crypto.subtle.sign({ name: 'ECDSA', hash: 'SHA-256' }, key, utf8(signingInput));
  const jwt = signingInput + '.' + b64uEncode(new Uint8Array(sig));
  return 'vapid t=' + jwt + ', k=' + publicKey;
}

/* RFC 8291 aes128gcm 단일 레코드 암호화 */
async function encryptPushPayload(payloadString, p256dhB64, authB64) {
  const uaPublic = b64uDecode(p256dhB64);
  const authSecret = b64uDecode(authB64);
  if (uaPublic.length !== 65 || uaPublic[0] !== 4) throw new Error('p256dh 키 형식이 올바르지 않습니다');
  if (authSecret.length < 16) throw new Error('auth 비밀 형식이 올바르지 않습니다');

  const uaKey = await crypto.subtle.importKey('raw', uaPublic, { name: 'ECDH', namedCurve: 'P-256' }, false, []);
  const eph = await crypto.subtle.generateKey({ name: 'ECDH', namedCurve: 'P-256' }, true, ['deriveBits']);
  const asPublic = new Uint8Array(await crypto.subtle.exportKey('raw', eph.publicKey));
  const ecdhSecret = new Uint8Array(await crypto.subtle.deriveBits({ name: 'ECDH', public: uaKey }, eph.privateKey, 256));

  /* IKM = HKDF(auth_secret, ECDH, "WebPush: info\0" || ua_public || as_public, 32) */
  const info = concatBytes([utf8('WebPush: info\0'), uaPublic, asPublic]);
  const ecdhKey = await crypto.subtle.importKey('raw', ecdhSecret, 'HKDF', false, ['deriveBits']);
  const ikm = new Uint8Array(await crypto.subtle.deriveBits({ name: 'HKDF', hash: 'SHA-256', salt: authSecret, info: info }, ecdhKey, 256));

  const salt = crypto.getRandomValues(new Uint8Array(16));
  const ikmKey = await crypto.subtle.importKey('raw', ikm, 'HKDF', false, ['deriveBits']);
  const cek = new Uint8Array(await crypto.subtle.deriveBits({ name: 'HKDF', hash: 'SHA-256', salt: salt, info: utf8('Content-Encoding: aes128gcm\0') }, ikmKey, 128));
  const nonce = new Uint8Array(await crypto.subtle.deriveBits({ name: 'HKDF', hash: 'SHA-256', salt: salt, info: utf8('Content-Encoding: nonce\0') }, ikmKey, 96));

  /* 헤더: salt(16) || rs=4096(4, big-endian) || idlen=65(1) || as_public(65) */
  const header = new Uint8Array(86);
  header.set(salt, 0);
  new DataView(header.buffer).setUint32(16, 4096, false);
  header[20] = 65;
  header.set(asPublic, 21);

  const data = utf8(payloadString);
  const record = new Uint8Array(data.length + 1);
  record.set(data, 0);
  record[data.length] = 2; /* 마지막 레코드 구분자 */

  const aesKey = await crypto.subtle.importKey('raw', cek, { name: 'AES-GCM' }, false, ['encrypt']);
  const ciphertext = new Uint8Array(await crypto.subtle.encrypt({ name: 'AES-GCM', iv: nonce, additionalData: header, tagLength: 128 }, aesKey, record));
  return concatBytes([header, ciphertext]);
}

async function sendWebPush(subscription, payloadString, env) {
  const auth = await vapidAuthHeader(subscription.endpoint, env);
  const body = await encryptPushPayload(payloadString, subscription.p256dh, subscription.auth);
  const res = await fetch(subscription.endpoint, {
    method: 'POST',
    headers: {
      'Authorization': auth,
      'TTL': String(PUSH_TTL),
      'Urgency': 'high',
      'Content-Type': 'application/octet-stream',
      'Content-Encoding': 'aes128gcm'
    },
    body: body
  });
  return res.status;
}

async function handlePushNotify(request, env, origin, allowed) {
  /* Database Webhook 은 서버 간 호출이라 Origin 이 없다 — 비밀 헤더로만 인증 */
  const secret = request.headers.get('X-Push-Secret') || '';
  const expected = String((env && env.PUSH_WEBHOOK_SECRET) || '');
  if (!expected || !constantTimeEqual(secret, expected)) {
    return json({ ok: false, error: 'UNAUTHORIZED', message: 'X-Push-Secret 이 올바르지 않습니다' }, 401, origin, allowed);
  }
  if (!env.VAPID_PRIVATE_KEY) {
    return json({ ok: false, error: 'PUSH_NOT_CONFIGURED', message: 'VAPID_PRIVATE_KEY 가 없습니다' }, 500, origin, allowed);
  }

  let body;
  try { body = await request.json(); } catch (e) {
    return json({ ok: false, error: 'BAD_REQUEST', message: 'JSON 본문이 필요합니다' }, 400, origin, allowed);
  }
  const rec = (body && typeof body === 'object' && body.record && typeof body.record === 'object') ? body.record : (body || {});
  const table = String(body.table || rec.table || 'messages');
  const type = String(body.type || 'INSERT');
  if (table !== 'messages' || type !== 'INSERT') {
    return json({ ok: true, skipped: true, reason: 'messages INSERT 만 발송합니다' }, 200, origin, allowed);
  }
  const messageId = String(rec.id || body.message_id || '').trim();
  if (!messageId || messageId.length > 80) {
    return json({ ok: false, error: 'BAD_REQUEST', message: 'record.id 가 필요합니다' }, 400, origin, allowed);
  }

  let data;
  try {
    data = await supabaseRpc('ws_push_targets', { p_secret: expected, p_message_id: messageId }, env);
  } catch (e) {
    return json({ ok: false, error: 'TARGETS_FAILED', message: String((e && e.message) || e) }, 500, origin, allowed);
  }
  if (!data || !data.ok) {
    return json({ ok: true, message_id: messageId, sent: 0, reason: (data && data.reason) || 'no message' }, 200, origin, allowed);
  }
  const subs = Array.isArray(data.subscriptions) ? data.subscriptions.slice(0, PUSH_MAX_SUBS) : [];
  if (!subs.length) {
    return json({ ok: true, message_id: messageId, sent: 0, failed: 0, expired: 0, message: '구독자 없음' }, 200, origin, allowed);
  }

  const payload = JSON.stringify({
    title: data.title || '여름이네 작업실',
    body: data.body || '',
    channel_id: data.channel_id || '',
    channel_name: data.channel_name || '',
    workspace_id: data.workspace_id || '',
    workspace_name: data.workspace_name || '',
    message_id: data.message_id || messageId,
    author_name: data.author_name || '',
    tag: 'ws-' + (data.channel_id || 'msg'),
    url: './?ch=' + encodeURIComponent(data.channel_id || '') + '&m=' + encodeURIComponent(data.message_id || messageId),
    ts: data.created_at || new Date().toISOString()
  });

  let sent = 0, failed = 0;
  const expired = [];
  await Promise.all(subs.map(async function (sub) {
    if (!sub || !sub.endpoint || !sub.p256dh || !sub.auth) { failed++; return; }
    try {
      const status = await sendWebPush(sub, payload, env);
      if (status >= 200 && status < 300) sent++;
      else {
        failed++;
        if (status === 404 || status === 410) expired.push(sub.endpoint);
      }
    } catch (e) {
      failed++;
    }
  }));

  if (expired.length) {
    try { await supabaseRpc('ws_push_prune', { p_secret: expected, p_endpoints: expired }, env); } catch (e) { /* 정리는 실패해도 발송 결과는 돌려준다 */ }
  }
  return json({ ok: true, message_id: messageId, sent: sent, failed: failed, expired: expired.length, total: subs.length }, 200, origin, allowed);
}
