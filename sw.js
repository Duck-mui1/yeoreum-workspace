/* 여름이네 작업실 서비스 워커 — 홈 화면 앱(PWA)으로 열고 오프라인에서도 셸이 뜨도록.
   · 정적 앱 셸(HTML·CSS·JS·아이콘·manifest)만 캐시한다.
   · Supabase RPC / REST(다른 출처 요청)는 절대 가로채지도 캐시하지도 않는다 — 항상 실시간 네트워크 통과.
   · 캐시 이름을 올리면(v1 → v2 …) activate 가 'yeoreum-ws-' 접두사의 옛 캐시를 자동 삭제한다. */
'use strict';

var CACHE_PREFIX = 'yeoreum-ws-';
var CACHE_NAME = 'yeoreum-ws-v6';

/* 오프라인에서도 앱 셸이 열리도록 미리 담아 두는 파일들 (모두 같은 출처) */
var CORE_ASSETS = [
  './',
  './index.html',
  './js/config.js',
  './manifest.json',
  './icons/icon-192.png?v=2',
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
