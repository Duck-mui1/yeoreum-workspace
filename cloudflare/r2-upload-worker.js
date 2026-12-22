/* ================================================================
   여름이네 작업실 — Cloudflare R2 사진·영상 업로드 Worker
   ----------------------------------------------------------------
   · POST /upload     : 여름이네 작업실 토큰(X-WS-Token)을 Supabase ws_auth_check 로
                        확인한 뒤 R2 버킷에 저장하고 공개 URL 을 돌려줍니다.
                        multipart/form-data — file(필수), channel_id, workspace_id
   · GET  /files/<key>: 공개 버킷(r2.dev·커스텀 도메인)을 쓰지 않을 때 Worker 가
                        직접 스트리밍(캐시 헤더 public, max-age=31536000, immutable)
   · GET  /health     : { ok: true }

   환경 변수 / 바인딩 (wrangler.toml — wrangler.toml.example 참고)
     SUPABASE_URL       Supabase 프로젝트 URL
     SUPABASE_ANON_KEY  Supabase publishable(anon) key
     R2_BUCKET          R2 버킷 바인딩 ([[r2_buckets]])
     R2_PUBLIC_BASE     (선택) 공개 버킷 주소 https://pub-xxxx.r2.dev — 비우면 /files/<key>
     ALLOWED_ORIGINS    (선택) 쉼표 구분, 기본 https://duck-mui1.github.io,http://localhost,http://127.0.0.1
   ================================================================ */

const DEFAULT_ORIGINS = ['https://duck-mui1.github.io', 'http://localhost', 'http://127.0.0.1'];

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

const MAX_IMAGE_BYTES = 10 * 1024 * 1024;   /* 10MB */
const MAX_VIDEO_BYTES = 50 * 1024 * 1024;   /* 50MB */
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
        return json({ ok: true, service: 'yeoreum-ws-r2-upload' }, 200, origin, allowed);
      }

      if (request.method === 'POST' && url.pathname === '/upload') {
        return await handleUpload(request, env, url, origin, allowed);
      }

      if (request.method === 'GET' && url.pathname.indexOf('/files/') === 0) {
        return await handleFile(url.pathname.slice('/files/'.length), env, origin, allowed);
      }

      return json({ ok: false, error: 'NOT_FOUND', message: 'POST /upload · GET /files/<key> · GET /health' }, 404, origin, allowed);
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

async function verifyWorkspaceToken(token, env) {
  if (!token || token.length < 12) return { ok: false, reason: '토큰이 필요합니다' };
  if (!env.SUPABASE_URL || !env.SUPABASE_ANON_KEY) return { ok: false, reason: 'Worker 환경 변수 SUPABASE_URL · SUPABASE_ANON_KEY 가 없습니다' };
  const base = String(env.SUPABASE_URL).trim().replace(/\/+$/, '');
  const key = String(env.SUPABASE_ANON_KEY).trim();
  const headers = { 'apikey': key, 'Content-Type': 'application/json' };
  if (/^eyJ/.test(key)) headers['Authorization'] = 'Bearer ' + key;
  const res = await fetch(base + '/rest/v1/rpc/ws_auth_check', {
    method: 'POST',
    headers: headers,
    body: JSON.stringify({ p_token: token })
  });
  const data = await res.json().catch(function () { return null; });
  if (!res.ok) {
    const msg = (data && (data.message || data.hint)) || ('HTTP ' + res.status);
    return { ok: false, reason: String(msg) };
  }
  if (!data || !data.ok) return { ok: false, reason: (data && data.reason) || '미등록 토큰' };
  return { ok: true, agent: data.agent || null };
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

  const contentType = String(file.type || '').toLowerCase().split(';')[0].trim();
  const isImage = Object.prototype.hasOwnProperty.call(IMAGE_TYPES, contentType);
  const isVideo = Object.prototype.hasOwnProperty.call(VIDEO_TYPES, contentType);
  if (!isImage && !isVideo) {
    return json({ ok: false, error: 'UNSUPPORTED_TYPE', message: '허용되지 않은 형식입니다 — 이미지(jpeg·png·webp·gif), 영상(mp4·webm·quicktime)' }, 415, origin, allowed);
  }
  const size = Number(file.size || 0);
  const max = isImage ? MAX_IMAGE_BYTES : MAX_VIDEO_BYTES;
  if (!size || size > max) {
    return json({ ok: false, error: 'FILE_TOO_LARGE', message: (isImage ? '이미지는 10MB' : '영상은 50MB') + ' 이하만 올릴 수 있습니다' }, 413, origin, allowed);
  }

  const ext = isImage ? IMAGE_TYPES[contentType] : VIDEO_TYPES[contentType];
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
    type: isImage ? 'image' : 'video',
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
