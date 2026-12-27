/* 여름이네 작업실 서비스 워커 — 홈 화면 앱(PWA)으로 열고 오프라인에서도 셸이 뜨도록.
   · 정적 앱 셸(HTML·CSS·JS·아이콘·manifest)만 캐시한다.
   · Supabase RPC / REST(다른 출처 요청)는 절대 가로채지도 캐시하지도 않는다 — 항상 실시간 네트워크 통과.
   · 캐시 이름을 올리면(v1 → v2 …) activate 가 'yeoreum-ws-' 접두사의 옛 캐시를 자동 삭제한다. */
'use strict';

var CACHE_PREFIX = 'yeoreum-ws-';
var CACHE_NAME = 'yeoreum-ws-v60';

/* 알림 배지 카운터 저장용 — 'yeoreum-ws-' 접두사가 아니라 캐시 정리(cleanupStaleCaches)에 지워지지 않는다. */
var META_CACHE = 'yeoreum-meta-v1';
var BADGE_KEY = './__ws_badge_count__';
/* 기기별 알림 설정·화면 상태 저장 키 (같은 META_CACHE 안) */
var MUTE_KEY = './__ws_muted_channels__';
var VIEW_KEY = './__ws_view_state__';
var LASTPUSH_KEY = './__ws_last_push_id__';

/* 오프라인에서도 앱 셸이 열리도록 미리 담아 두는 파일들 (모두 같은 출처) */
var CORE_ASSETS = [
  './',
  './index.html',
  './js/config.js',
  './manifest.json',
  './icons/icon-192.png?v=2',
  './icons/sdrpg-192.webp',
  './icons/icon-512.png?v=2',
  './icons/icon-maskable-512.png?v=2',
  './icons/apple-touch-icon.png?v=2'
];

function isActiveWorker() {
  var reg = self.registration;
  if (!reg || !reg.active) { return true; }
  /* self.registration.active 는 ServiceWorker 객체라 self 와 같지 않다(실측: 항상 false).
     이 워커 자신의 상태가 'activated' 일 때만 캐시를 쓴다 — 교체된 옛 워커는 'redundant'. */
  if (self.serviceWorker) { return self.serviceWorker.state === 'activated'; }
  return reg.active.state === 'activated';
}

/* 이 워커의 옛 캐시(yeoreum-ws-…)만 골라 지운다. 같은 주소의 다른 페이지 캐시는 건드리지 않는다. */
function cleanupStaleCaches() {
  if (typeof caches === 'undefined') { return Promise.resolve([]); }
  return caches.keys().then(function (keys) {
    var stale = keys.filter(function (key) {
      return key.indexOf(CACHE_PREFIX) === 0 && key !== CACHE_NAME;
    });
    return Promise.all(stale.map(function (key) { return caches.delete(key); })).then(function () {
      return stale;
    });
  }).catch(function () { return []; });
}

self.addEventListener('install', function (event) {
  event.waitUntil(
    caches.open(CACHE_NAME).then(function (cache) {
      /* 코드·화면 파일은 HTTP 캐시를 건너뛰고 새로 받는다(GitHub Pages 의 max-age 때문에
         배포 직후 새 캐시 이름에 옛 파일이 담기는 것을 막는다). 이미지는 기본 캐시. */
      return Promise.all(CORE_ASSETS.map(function (u) {
        var isMedia = /\.(png|jpe?g|webp|gif|svg|ico|woff2?)(\?|$)/i.test(u);
        return fetch(new Request(u, { cache: isMedia ? 'default' : 'reload' })).then(function (res) {
          if (!res || !res.ok) { throw new Error('install fetch failed: ' + u); }
          return cache.put(u, res);
        });
      }));
    }).then(function () {
      return self.skipWaiting();
    })
  );
});

self.addEventListener('activate', function (event) {
  event.waitUntil(
    cleanupStaleCaches().then(function () {
      return self.clients.claim();
    }).then(function () {
      /* claim 직후 옛 탭이 옛 캐시를 다시 만드는 경우까지 한 번 더 정리 */
      return cleanupStaleCaches();
    })
  );
});

self.addEventListener('message', function (event) {
  if (event.data && event.data.type === 'SKIP_WAITING') { self.skipWaiting(); }
  if (event.data && event.data.type === 'MUTE_SYNC') {
    /* 이 기기에서 알림을 끈 채널 목록 — push 를 받아도 알리지 않는다(앱 배지도 그대로). */
    var chs = Array.isArray(event.data.channels) ? event.data.channels.slice(0, 200).map(String) : [];
    var jm = writeMetaJson(MUTE_KEY, chs);
    if (typeof event.waitUntil === 'function') event.waitUntil(jm);
  }
  if (event.data && event.data.type === 'VIEW_STATE') {
    /* 지금 보고 있는 채널·화면 상태 — 보고 있는 방의 새 글은 알림으로 띄우지 않는다. */
    var vs = {
      channel_id: String(event.data.channel_id || ''),
      visible: !!event.data.visible,
      focused: !!event.data.focused
    };
    var jv = writeMetaJson(VIEW_KEY, vs);
    if (typeof event.waitUntil === 'function') event.waitUntil(jv);
  }
  if (event.data && event.data.type === 'BADGE_SYNC') {
    /* 페이지가 이미 navigator.setAppBadge(실제 안 읽은 수) 를 호출했다 —
       여기서는 꺼진 동안 push 가 이어 쓸 카운터만 맞춰 둔다. */
    var n = Math.max(0, Math.min(999, Number(event.data.total) || 0));
    var job = writeBadgeCount(n);
    if (typeof event.waitUntil === 'function') event.waitUntil(job);
  }
});

/* ================= WEB PUSH 알림 + 앱 배지 =================
   · push: 알림 표시(서준이 아이콘) 후 앱 배지 숫자를 1 올린다.
     페이지가 열려 있으면 페이지가 실제 안 읽은 수를 BADGE_SYNC 로 다시 맞춘다.
   · notificationclick: 같은 출처 탭을 포커스하고 해당 채널(?ch=)로 보낸다. 없으면 새로 연다.
   · pushsubscriptionchange: 브라우저가 구독을 바꾸면 페이지에 다시 등록하라고 알린다. */
function readBadgeCount() {
  if (typeof caches === 'undefined') { return Promise.resolve(0); }
  return caches.open(META_CACHE).then(function (cache) { return cache.match(BADGE_KEY); }).then(function (res) {
    return res ? res.text() : '0';
  }).then(function (t) {
    var n = parseInt(t, 10);
    return (isFinite(n) && n > 0) ? n : 0;
  }).catch(function () { return 0; });
}
function writeBadgeCount(n) {
  if (typeof caches === 'undefined') { return Promise.resolve(); }
  n = Math.max(0, Math.min(999, Number(n) || 0));
  return caches.open(META_CACHE).then(function (cache) {
    return cache.put(BADGE_KEY, new Response(String(n), { headers: { 'Content-Type': 'text/plain' } }));
  }).catch(function () {});
}
function readMetaJson(key, fallback) {
  if (typeof caches === 'undefined') { return Promise.resolve(fallback); }
  return caches.open(META_CACHE).then(function (cache) { return cache.match(key); }).then(function (res) {
    return res ? res.text() : '';
  }).then(function (t) {
    if (!t) { return fallback; }
    try { var v = JSON.parse(t); return (v === null || v === undefined) ? fallback : v; } catch (e) { return fallback; }
  }).catch(function () { return fallback; });
}
function writeMetaJson(key, value) {
  if (typeof caches === 'undefined') { return Promise.resolve(); }
  return caches.open(META_CACHE).then(function (cache) {
    return cache.put(key, new Response(JSON.stringify(value), { headers: { 'Content-Type': 'application/json' } }));
  }).catch(function () {});
}
function applyAppBadge(n) {
  n = Math.max(0, Number(n) || 0);
  try {
    var reg = self.registration;
    var target = null;
    if (reg && typeof reg.setAppBadge === 'function') target = reg;
    else if (self.navigator && typeof self.navigator.setAppBadge === 'function') target = self.navigator;
    if (!target) return;
    if (n > 0) {
      var p = target.setAppBadge(n);
      if (p && typeof p.catch === 'function') p.catch(function () {});
    } else if (typeof target.clearAppBadge === 'function') {
      var q = target.clearAppBadge();
      if (q && typeof q.catch === 'function') q.catch(function () {});
    } else {
      var r = target.setAppBadge(0);
      if (r && typeof r.catch === 'function') r.catch(function () {});
    }
  } catch (e) {}
}

self.addEventListener('push', function (event) {
  var data = {};
  try {
    data = event.data ? event.data.json() : {};
  } catch (e) {
    try { data = { body: event.data ? event.data.text() : '' }; } catch (e2) { data = {}; }
  }
  if (!data || typeof data !== 'object') { data = {}; }
  var chId = String(data.channel_id || '');
  var msgId = String(data.message_id || '');
  var target = String(data.url || ('./?ch=' + encodeURIComponent(chId)));
  var title = String(data.title || '여름이네 작업실');
  var options = {
    body: String(data.body || ''),
    icon: './icons/icon-192.png?v=2',
    badge: './icons/notify-badge.png',
    tag: String(data.tag || ('ws-' + (chId || 'msg'))),
    renotify: true,
    data: { url: target, channel_id: chId, message_id: msgId },
    vibrate: [80, 40, 80]
  };
  event.waitUntil((function () {
    /* ① 이 기기에서 알림을 끈 채널이면 조용히 넘긴다(알림도, 배지 증가도 없음). */
    return readMetaJson(MUTE_KEY, []).then(function (muted) {
      if (chId && Array.isArray(muted) && muted.indexOf(chId) >= 0) { return null; }
      /* ② 같은 메시지가 두 번 배달돼도 두 번 울리지 않는다. */
      return readMetaJson(LASTPUSH_KEY, '').then(function (last) {
        if (msgId && last === msgId) { return null; }
        return writeMetaJson(LASTPUSH_KEY, msgId).then(function () {
          /* ③ 지금 그 방을 화면에서 보고 있으면 알림을 띄우지 않는다(이미 읽고 있다). */
          return readMetaJson(VIEW_KEY, {}).then(function (view) {
            if (chId && view && view.channel_id === chId && view.visible && view.focused) { return null; }
            return self.registration.showNotification(title, options).then(function () {
              /* ④ 앱 배지는 push 횟수가 아니라 '실제 안 읽은 수'로 맞춘다.
                    페이지가 살아 있으면 페이지가 계산해 BADGE_SYNC 로 돌려준다. */
              return self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function (list) {
                if (list && list.length) {
                  list.forEach(function (c) { try { if (c.postMessage) c.postMessage({ type: 'REQUEST_BADGE' }); } catch (e) {} });
                  return null;
                }
                return readBadgeCount().then(function (n) {
                  n = Math.min(999, n + 1);
                  return writeBadgeCount(n).then(function () { applyAppBadge(n); });
                });
              });
            });
          });
        });
      });
    }).catch(function () {});
  })());
});

self.addEventListener('notificationclick', function (event) {
  var data = (event.notification && event.notification.data) || {};
  var chId = String(data.channel_id || '');
  var targetUrl = new URL(data.url || ('./' + (chId ? ('?ch=' + encodeURIComponent(chId)) : '')), self.location.href).href;
  event.notification.close();
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function (list) {
      for (var i = 0; i < list.length; i++) {
        var client = list[i];
        if (client.url && client.url.indexOf(self.registration.scope) === 0) {
          return client.focus().then(function (focused) {
            try {
              if (focused && focused.postMessage) focused.postMessage({ type: 'OPEN_CHANNEL', channel_id: chId, message_id: String(data.message_id || '') });
            } catch (e) {}
            return focused;
          });
        }
      }
      if (self.clients.openWindow) return self.clients.openWindow(targetUrl);
    }).catch(function () {})
  );
});

self.addEventListener('pushsubscriptionchange', function (event) {
  event.waitUntil(
    self.clients.matchAll({ type: 'window', includeUncontrolled: true }).then(function (list) {
      list.forEach(function (client) {
        try { if (client.postMessage) client.postMessage({ type: 'RESUBSCRIBE_PUSH' }); } catch (e) {}
      });
    }).catch(function () {})
  );
});

self.addEventListener('fetch', function (event) {
  var request = event.request;
  if (request.method !== 'GET') { return; }

  var url = new URL(request.url);

  /* 다른 출처 = Supabase REST/RPC·폴링 등 실시간 데이터 → 가로채지 않고 그대로 네트워크로 보낸다.
     (어떤 경우에도 캐시하지 않는다) */
  if (url.origin !== self.location.origin) { return; }
  if (/(^|\.)supabase\.co$/i.test(url.hostname) || url.pathname.indexOf('/rest/v1') === 0) { return; }

  /* 화면을 열 때마다 구버전 캐시가 남아 있지 않은지 확인 */
  if (request.mode === 'navigate' && isActiveWorker()) {
    event.waitUntil(cleanupStaleCaches());
  }

  /* 화면 이동(navigation): 네트워크 우선 → 오프라인이면 캐시한 index.html */
  if (request.mode === 'navigate') {
    event.respondWith(
      /* GitHub Pages 의 max-age(600초) HTTP 캐시를 건너뛰고 새 HTML 을 받는다 —
         새 서비스 워커가 활성화된 뒤 자동 새로고침했을 때 옛 화면이 다시 뜨지 않도록. */
      fetch(request, { cache: 'no-cache' }).then(function (response) {
        if (response && response.status === 200 && response.type === 'basic' && isActiveWorker()) {
          var copy = response.clone();
          caches.open(CACHE_NAME).then(function (cache) {
            cache.put('./index.html', copy);
          });
        }
        return response;
      }).catch(function () {
        return caches.match('./index.html', { cacheName: CACHE_NAME }).then(function (cached) {
          return cached || caches.match('./', { cacheName: CACHE_NAME });
        });
      })
    );
    return;
  }

  /* 정적 파일: 캐시가 있으면 바로 주고(SWR) 뒤에서 새 파일로 갱신, 없으면 네트워크에서 받아 캐시 */
  event.respondWith(
    caches.open(CACHE_NAME).then(function (cache) {
      return cache.match(request, { ignoreSearch: true }).then(function (cached) {
        var network = fetch(request).then(function (response) {
          if (response && response.status === 200 && response.type === 'basic' && isActiveWorker()) {
            cache.put(request, response.clone());
          }
          return response;
        });
        if (cached) {
          event.waitUntil(network.catch(function () { return null; }));
          return cached;
        }
        return network;
      });
    })
  );
});
